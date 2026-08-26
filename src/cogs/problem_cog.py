import os
import sys
import asyncio
import json
import logging
import random
import time
import tempfile
import zipfile
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import List, Dict, Any, Optional, Set

import discord
from discord.ext import commands
from discord import app_commands

from services.problem_service import ProblemService
from services.test_service import TestService
from services.pdf_service import PDFService
from ui.paginated_select import PaginatedSelectView


class ThrottledLogger:
    def __init__(self, message: discord.WebhookMessage, interval: float = 1.5):
        self.message = message
        self.interval = interval
        self.logs: List[str] = []
        self.last_update: float = 0.0

    async def log(self, text: str, force: bool = False):
        self.logs.append(text)
        now = time.time()

        if force or (now - self.last_update >= self.interval):
            self.last_update = now
            await self.flush()

    async def flush(self):
        if not self.logs:
            return
        display_text = "```\n" + "\n".join(self.logs[-10:]) + "\n```"
        try:
            await self.message.edit(content=display_text)
        except Exception:
            pass


class PaginatedTestView(discord.ui.View):
    def __init__(self, test_results: List[Dict[str, Any]], problem_name: str):
        super().__init__(timeout=300)
        self.test_results = test_results
        self.problem_name = problem_name
        self.current_page = 0
        self.total_pages = len(test_results)
        self.message: Optional[discord.Message] = None
        self.update_buttons()

    def create_zip(self) -> Optional[str]:
        valid_results = [result for result in self.test_results if not result.get("error")]
        if not valid_results:
            return None

        temp_file = tempfile.NamedTemporaryFile(
            prefix=f"{self.problem_name}_tests_",
            suffix=".zip",
            delete=False,
        )
        zip_path = Path(temp_file.name)
        temp_file.close()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, result in enumerate(valid_results, start=1):
                archive.writestr(f"test_{index:02d}.in", result.get("input", ""))
                archive.writestr(f"test_{index:02d}.out", result.get("output", ""))
        return str(zip_path)

    def update_buttons(self):
        self.prev_button.disabled = (self.current_page == 0)
        self.next_button.disabled = (self.current_page == self.total_pages - 1)

    def get_embed(self) -> discord.Embed:
        data = self.test_results[self.current_page]
        embed = discord.Embed(
            title=f"Test {self.current_page + 1}/{self.total_pages} - {self.problem_name}",
            color=discord.Color.blue()
        )

        if "error" in data and data["error"]:
            embed.add_field(name="Error", value=f"```\n{data['error'][:1000]}\n```", inline=False)
            return embed

        inp = data.get("input", "")
        out = data.get("output", "")

        if len(inp) > 1000:
            inp = inp[:1000] + "\n... (truncated)"
        if len(out) > 1000:
            out = out[:1000] + "\n... (truncated)"

        embed.add_field(name="Input", value=f"```\n{inp}\n```" if inp else "*(empty)*", inline=False)
        embed.add_field(name="Output", value=f"```\n{out}\n```" if out else "*(empty)*", inline=False)
        return embed

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

        if self.message:
            embed = self.get_embed()
            embed.color = discord.Color.dark_grey()
            embed.set_footer(text="Session expired.")
            try:
                await self.message.edit(embed=embed, view=self)
            except Exception:
                pass

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 0:
            self.current_page -= 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="Seed", style=discord.ButtonStyle.primary)
    async def seed_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = self.test_results[self.current_page]
        seed_val = data.get("seed", "N/A")
        cmd_str = data.get("cmd", "N/A")
        msg = f"**Seed:** `{seed_val}`\n**Command:** `{cmd_str}`"
        await interaction.response.send_message(msg, ephemeral=True)

class TestCountSelect(discord.ui.Select):
    def __init__(self, default_count: int = 1):
        options = [
            discord.SelectOption(
                label=f"{i} test case{'s' if i != 1 else ''}",
                value=str(i),
                default=(i == default_count)
            )
            for i in range(1, 11)
        ]

        super().__init__(
            placeholder="Select test count (1-10)...",
            min_values=1,
            max_values=1,
            options=options,
            row=2
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.test_count = int(self.values[0])
        await interaction.response.defer()


class TestGeneratorView(PaginatedSelectView):
    def __init__(self, problem_list: List[Dict[str, Any]], initial_test_count: int, user_id: int, cog: "ProblemCog"):
        problem_items = []
        for item in problem_list:
            path_obj = item["path"]
            rel_parts = path_obj.parts[-3:] if len(path_obj.parts) >= 3 else path_obj.parts
            problem_items.append({
                "label": item["name"],
                "description": "/".join(rel_parts),
                "value": str(path_obj),
            })

        if len(problem_list) == 1:
            self.selected_problem_path: Optional[str] = str(problem_list[0]["path"])
        else:
            self.selected_problem_path: Optional[str] = None

        self.problem_list = problem_list
        self.test_count = max(1, min(10, initial_test_count))
        self.user_id = user_id
        self.cog = cog
        self.message: Optional[discord.Message] = None
        self._released = False

        super().__init__(
            problem_items,
            user_id,
            placeholder="Select a problem...",
            timeout=300,
            on_select_callback=self._handle_problem_select,
        )
        if problem_items:
            self.add_item(TestCountSelect(default_count=self.test_count))

    async def _handle_problem_select(self, value: str, interaction: discord.Interaction):
        self.selected_problem_path = value

    def release_user(self):
        if not self._released:
            self._released = True
            self.cog.active_users.discard(self.user_id)

    async def on_timeout(self):
        self.release_user()
        for item in self.children:
            item.disabled = True

        if self.message:
            try:
                embed = self.message.embeds[0] if self.message.embeds else None
                if embed:
                    embed.color = discord.Color.dark_grey()
                    embed.set_footer(text="Selection timed out.")
                    await self.message.edit(embed=embed, view=self)
                else:
                    await self.message.edit(content=":alarm_clock: Selection timed out.", view=self)
            except Exception:
                pass

    async def _generate_tests(self, interaction: discord.Interaction, export_zip: bool):
        if not self.selected_problem_path:
            await interaction.response.send_message("Please select a problem first.", ephemeral=True)
            return

        try:
            for item in self.children:
                item.disabled = True
            await interaction.response.edit_message(view=self)

            status_msg = await interaction.followup.send(
                "```\nRequest queued. Waiting for execution slot...\n```",
                wait=True
            )

            logger = ThrottledLogger(status_msg, interval=1.5)
            results = await TestService.generate_tests(
                self.selected_problem_path,
                self.test_count,
                logger.log
            )

            if not results:
                await logger.log("Failed to generate test cases.", force=True)
                return

            problem_name = Path(self.selected_problem_path).name
            result_view = PaginatedTestView(results, problem_name)
            if export_zip:
                zip_path = result_view.create_zip()
                if not zip_path:
                    await logger.log("No successful test cases are available to export.", force=True)
                    return
                try:
                    await status_msg.edit(
                        content=f"Test files for **{problem_name}**.",
                        attachments=[discord.File(zip_path, filename=Path(zip_path).name)],
                    )
                finally:
                    try:
                        os.remove(zip_path)
                    except OSError:
                        pass
                return

            await logger.log("Finished! Rendering results...", force=True)
            await asyncio.sleep(0.3)
            result_message = await status_msg.edit(
                content=None,
                embed=result_view.get_embed(),
                view=result_view,
            )
            result_view.message = result_message
        finally:
            self.release_user()

    @discord.ui.button(label="Generate Test", style=discord.ButtonStyle.primary, row=3)
    async def generate_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._generate_tests(interaction, export_zip=False)

    @discord.ui.button(label="ZIP", style=discord.ButtonStyle.success, row=3)
    async def zip_generate_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._generate_tests(interaction, export_zip=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=3)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.release_user()
        for item in self.children:
            item.disabled = True

        embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if embed:
            embed.color = discord.Color.red()
            embed.description = ":x: Generation canceled by user."
            await interaction.response.edit_message(embed=embed, view=self)
        else:
            await interaction.response.edit_message(content=":x: Generation canceled by user.", view=self)

        self.stop()


class PDFProblemSelect(discord.ui.Select):
    def __init__(self, problem_paths: List[Path], selected_paths: Optional[List[str]] = None):
        options = []
        is_single = (len(problem_paths) == 1)
        selected = set(selected_paths or [])
        for path in problem_paths[:25]:
            rel_parts = path.parts[-3:] if len(path.parts) >= 3 else path.parts
            options.append(
                discord.SelectOption(
                    label=path.name[:100],
                    description="/".join(rel_parts)[-100:],
                    value=str(path),
                    default=is_single or str(path) in selected
                )
            )

        super().__init__(
            placeholder="Select problem directories to compile (Max 10)...",
            min_values=1,
            max_values=min(10, len(options)),
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_paths = self.values
        self.view.update_random_button()
        await interaction.response.send_message(
            f"Selected {len(self.values)} problem(s). Click 'Generate PDF' to proceed.",
            ephemeral=True
        )


class PDFGeneratorView(discord.ui.View):
    def __init__(self, problem_paths: List[Path], user_id: int, cog: "ProblemCog"):
        super().__init__(timeout=180)
        if len(problem_paths) == 1:
            self.selected_paths: List[str] = [str(problem_paths[0])]
        else:
            self.selected_paths: List[str] = []

        self.problem_paths = problem_paths
        self.user_id = user_id
        self.cog = cog
        self._released = False

        if problem_paths:
            self.add_item(PDFProblemSelect(problem_paths, self.selected_paths))
        self.update_random_button()

    def release_user(self):
        if not self._released:
            self._released = True
            self.cog.active_users.discard(self.user_id)

    def update_random_button(self):
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.label == "Random":
                item.disabled = len(self.selected_paths) >= 10 or len(self.selected_paths) >= len(self.problem_paths)
                break

    def refresh_problem_select(self):
        for item in self.children:
            if isinstance(item, PDFProblemSelect):
                self.remove_item(item)
                break
        self.add_item(PDFProblemSelect(self.problem_paths, self.selected_paths))

    async def on_timeout(self):
        self.release_user()

    @discord.ui.button(label="Generate PDF", style=discord.ButtonStyle.primary, row=2)
    async def generate_pdf_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_paths:
            await interaction.response.send_message("No problems selected from list.", ephemeral=True)
            return

        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        status_msg = await interaction.followup.send(
            f":gear: Compiling PDF for {len(self.selected_paths)} problem(s)...", 
            wait=True
        )

        try:
            selected_objs = [Path(p) for p in self.selected_paths]
            logger = ThrottledLogger(status_msg, interval=1.5)
            success, pdf_file_path, msg = await PDFService.generate_pdf(selected_objs, logger.log)

            if success and pdf_file_path:
                d_file = discord.File(fp=pdf_file_path, filename=Path(pdf_file_path).name)
                await logger.log("Finished! Uploading PDF to Discord...", force=True)
                await status_msg.edit(content=f":white_check_mark: {msg}", attachments=[d_file])
                try:
                    os.remove(pdf_file_path)
                except Exception:
                    pass
            else:
                await logger.log("Finished with errors.", force=True)
                await status_msg.edit(content=f":x: {msg}")
        finally:
            self.release_user()

    @discord.ui.button(label="Random", style=discord.ButtonStyle.secondary, row=2)
    async def random_button_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        available_paths = [
            str(path) for path in self.problem_paths
            if str(path) not in self.selected_paths
        ]
        if not available_paths or len(self.selected_paths) >= 10:
            self.update_random_button()
            await interaction.response.edit_message(view=self)
            return

        self.selected_paths.append(random.choice(available_paths))
        self.refresh_problem_select()
        self.update_random_button()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=2)
    async def cancel_pdf_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.release_user()
        for item in self.children:
            item.disabled = True

        embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if embed:
            embed.color = discord.Color.red()
            embed.description = ":x: PDF generation canceled by user."
            await interaction.response.edit_message(embed=embed, view=self)
        else:
            await interaction.response.edit_message(content=":x: PDF generation canceled by user.", view=self)

        self.stop()


class ProblemDashboardView(discord.ui.View):
    def __init__(self, cog: "ProblemCog", user_id: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.user_id = user_id

    @discord.ui.button(label="Generate Test", style=discord.ButtonStyle.success, emoji="🧪", row=0)
    async def test_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(":x: This dashboard is not for you.", ephemeral=True)
            return
        await self.cog._execute_gentest_flow(interaction, initial_count=1, query=None)

    @discord.ui.button(label="Generate PDF", style=discord.ButtonStyle.primary, emoji="📄", row=0)
    async def pdf_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(":x: This dashboard is not for you.", ephemeral=True)
            return
        await self.cog._execute_genpdf_flow(interaction, query=None)

    @discord.ui.button(label="Help & Commands", style=discord.ButtonStyle.secondary, emoji="💡", row=0)
    async def help_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        help_embed = discord.Embed(
            title="📖 Problem Control Center - Quick Guide",
            description=(
                "**Command Usage:**\n"
                "* `.p` or `/p` : Open this Dashboard Control Center.\n"
                "* `.p test [count] [query]` : Jump directly to Test Generator.\n"
                "* `.p pdf [query]` : Jump directly to PDF Compiler.\n\n"
                "**Features:**\n"
                "* Auto-Retry Generator up to 3 times on Validator failure.\n"
                "* Preserves raw bytes/EOLN for strict Testlib Validators."
            ),
            color=discord.Color.gold()
        )
        await interaction.response.send_message(embed=help_embed, ephemeral=True)


class ProblemCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active_users: Set[int] = set()

        self.data_dir = Path.cwd() / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.log_dir = self.data_dir / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)

        self.logger = logging.getLogger("psa_helper_bot")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        if not self.logger.handlers:
            file_handler = RotatingFileHandler(
                self.log_dir / "bot.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.setLevel(logging.INFO)
            self.logger.addHandler(file_handler)

        discord_logger = logging.getLogger("discord")
        discord_logger.setLevel(logging.INFO)
        discord_logger.propagate = False
        if not discord_logger.handlers:
            discord_handler = RotatingFileHandler(
                self.log_dir / "bot.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            discord_handler.setFormatter(formatter)
            discord_handler.setLevel(logging.INFO)
            discord_logger.addHandler(discord_handler)

        def _handle_exception(exc_type, exc_value, exc_traceback):
            if issubclass(exc_type, KeyboardInterrupt):
                sys.__excepthook__(exc_type, exc_value, exc_traceback)
                return
            self.logger.error("Unhandled exception", exc_info=(exc_type, exc_value, exc_traceback))
            discord_logger.error("Unhandled exception", exc_info=(exc_type, exc_value, exc_traceback))

        sys.excepthook = _handle_exception

    async def run_external_command(self, command: str, *args: str, cwd: Optional[Path] = None, timeout: Optional[float] = None):
        command_display = " ".join((command, *args))
        self.logger.info("Running external command: %s", command_display)
        process = await asyncio.create_subprocess_exec(
            command,
            *args,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_data, stderr_data = await asyncio.wait_for(
                asyncio.gather(
                    process.stdout.read() if process.stdout else asyncio.sleep(0, result=b""),
                    process.stderr.read() if process.stderr else asyncio.sleep(0, result=b""),
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            process.kill()
            self.logger.error("External command timed out: %s", command_display)
            raise

        stdout_text = stdout_data.decode("utf-8", errors="replace") if stdout_data else ""
        stderr_text = stderr_data.decode("utf-8", errors="replace") if stderr_data else ""

        if stdout_text:
            self.logger.info("External command stdout: %s", stdout_text.rstrip())
        if stderr_text:
            self.logger.warning("External command stderr: %s", stderr_text.rstrip())

        return process.returncode

    def check_user_active(self, user_id: int) -> bool:
        return user_id in self.active_users

    def _get_dashboard_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🎯 Problem Control Center",
            description="Welcome! Select an action below to manage problem statements or generate test cases.",
            color=discord.Color.blurple()
        )
        embed.add_field(
            name="🧪 Test Case Generator",
            value="Build input/output tests with automatic compilation & validator verification.",
            inline=False
        )
        embed.add_field(
            name="📄 Statement PDF Compiler",
            value="Search & compile LaTeX problem statements into PDF format.",
            inline=False
        )
        embed.set_footer(text="Tip: You can also use direct subcommands like '.p test' or '.p pdf'")
        return embed

    @commands.group(name="p", aliases=["prob"], invoke_without_command=True)
    async def problem_group(self, ctx: commands.Context):
        self.logger.info("Problem group invoked by %s", ctx.author)
        if ctx.invoked_subcommand is None:
            view = ProblemDashboardView(self, ctx.author.id)
            embed = self._get_dashboard_embed()
            await ctx.send(embed=embed, view=view)

    @problem_group.command(name="test", aliases=["gentest"])
    async def test_subcommand(self, ctx: commands.Context, *, args: Optional[str] = None):
        self.logger.info("Test command invoked by %s: %s", ctx.author, args)
        count = 1
        query = None
        if args:
            parts = args.split(maxsplit=1)
            if parts[0].isdigit():
                count = int(parts[0])
                if len(parts) > 1:
                    query = parts[1]
            else:
                query = args

        try:
            await self._execute_gentest_flow(ctx, count, query)
        except Exception:
            self.logger.exception("Test command failed for %s", ctx.author)
            raise

    @problem_group.command(name="pdf", aliases=["genpdf"])
    async def pdf_subcommand(self, ctx: commands.Context, *, query: Optional[str] = None):
        self.logger.info("PDF command invoked by %s: %s", ctx.author, query)
        try:
            await self._execute_genpdf_flow(ctx, query)
        except Exception:
            self.logger.exception("PDF command failed for %s", ctx.author)
            raise

    @commands.command(name="gentest")
    async def gentest_legacy(self, ctx: commands.Context, *, args: Optional[str] = None):
        self.logger.info("Legacy gentest invoked by %s: %s", ctx.author, args)
        await self.test_subcommand(ctx, args=args)

    @commands.command(name="genpdf")
    async def genpdf_legacy(self, ctx: commands.Context, *, query: Optional[str] = None):
        self.logger.info("Legacy genpdf invoked by %s: %s", ctx.author, query)
        await self.pdf_subcommand(ctx, query=query)

    p_slash = app_commands.Group(name="p", description="Problem archive management commands")

    @p_slash.command(name="dashboard", description="Open the Problem Control Center Dashboard")
    async def dashboard_slash(self, interaction: discord.Interaction):
        self.logger.info("Slash dashboard invoked by %s", interaction.user)
        view = ProblemDashboardView(self, interaction.user.id)
        embed = self._get_dashboard_embed()
        await interaction.response.send_message(embed=embed, view=view)

    @p_slash.command(name="test", description="Generate test cases for a problem")
    async def test_slash(self, interaction: discord.Interaction, count: Optional[int] = 1, query: Optional[str] = None):
        self.logger.info("Slash test invoked by %s: count=%s query=%s", interaction.user, count, query)
        try:
            await self._execute_gentest_flow(interaction, count if count else 1, query)
        except Exception:
            self.logger.exception("Slash test failed for %s", interaction.user)
            raise

    @p_slash.command(name="pdf", description="Generate statement PDF for problem(s)")
    async def pdf_slash(self, interaction: discord.Interaction, query: Optional[str] = None):
        self.logger.info("Slash PDF invoked by %s: %s", interaction.user, query)
        try:
            await self._execute_genpdf_flow(interaction, query)
        except Exception:
            self.logger.exception("Slash PDF failed for %s", interaction.user)
            raise

    async def _execute_gentest_flow(self, ctx_or_interaction, initial_count: int, query: Optional[str]):
        user_id = ctx_or_interaction.user.id if isinstance(ctx_or_interaction, discord.Interaction) else ctx_or_interaction.author.id
        self.logger.info("Generating test flow for user %s initial_count=%s query=%s", user_id, initial_count, query)

        if isinstance(ctx_or_interaction, discord.Interaction):
            if ctx_or_interaction.response.is_done():
                send_func = ctx_or_interaction.followup.send
            else:
                send_func = ctx_or_interaction.followup.send
                await ctx_or_interaction.response.defer(ephemeral=False)
        else:
            send_func = ctx_or_interaction.send

        if self.check_user_active(user_id):
            self.logger.warning("User %s already has an active process", user_id)
            await send_func(":x: You already have an active process running. Please finish or cancel it first.")
            return

        archive_path = ProblemService.get_archive_path()
        if not archive_path:
            self.logger.error("ARCHIVE_PATH is not configured for user %s", user_id)
            await send_func(":x: Error: ARCHIVE_PATH environment variable is not configured.")
            return

        all_problems = ProblemService.find_generator_problems(archive_path)
        if not all_problems:
            self.logger.warning("No generator problems found in archive path %s", archive_path)
            await send_func(":warning: No problem directories with valid 'generator_args' found.")
            return

        filtered = [
            p for p in all_problems 
            if not query or query.lower() in p["name"].lower() or query.lower() in str(p["path"]).lower()
        ]

        if not filtered:
            self.logger.warning("No problems matched query '%s' for user %s", query, user_id)
            await send_func(f":warning: No problems matching query: '{query}'")
            return

        self.active_users.add(user_id)
        view = TestGeneratorView(filtered, initial_count, user_id, self)

        embed = discord.Embed(
            title="Test Case Generator",
            description=f"Found **{len(filtered)}** problem(s).\nSelect a problem, adjust test count, then click **Generate Test**.",
            color=discord.Color.green()
        )

        sent_msg = await send_func(embed=embed, view=view)
        view.message = sent_msg

    async def _execute_genpdf_flow(self, ctx_or_interaction, query: Optional[str]):
        user_id = ctx_or_interaction.user.id if isinstance(ctx_or_interaction, discord.Interaction) else ctx_or_interaction.author.id
        self.logger.info("Generating PDF flow for user %s query=%s", user_id, query)

        if isinstance(ctx_or_interaction, discord.Interaction):
            if ctx_or_interaction.response.is_done():
                send_func = ctx_or_interaction.followup.send
            else:
                send_func = ctx_or_interaction.followup.send
                await ctx_or_interaction.response.defer(ephemeral=False)
        else:
            send_func = ctx_or_interaction.send

        if self.check_user_active(user_id):
            self.logger.warning("User %s already has an active process", user_id)
            await send_func(":x: You already have an active process running. Please finish or cancel it first.")
            return

        archive_path = ProblemService.get_archive_path()
        if not archive_path:
            self.logger.error("ARCHIVE_PATH is not configured for user %s", user_id)
            await send_func(":x: Error: ARCHIVE_PATH environment variable is not configured.")
            return

        all_dirs = ProblemService.find_statement_directories(archive_path)
        if not all_dirs:
            self.logger.warning("No statement directories found in archive path %s", archive_path)
            await send_func(":warning: No directories containing 'statement.tex' found.")
            return

        filtered = [p for p in all_dirs if not query or query.lower() in str(p).lower()]
        if not filtered:
            self.logger.warning("No statement directories matched query '%s' for user %s", query, user_id)
            await send_func(f":warning: No statement directories matching query: '{query}'")
            return

        self.active_users.add(user_id)
        view = PDFGeneratorView(filtered[:25], user_id, self)

        embed = discord.Embed(
            title="Problem PDF Generator",
            description=f"Found **{len(filtered)}** {'directory' if len(filtered) == 1 else 'directories'} with statement support.\nSelect up to 10 problems and click **Generate PDF**.",
            color=discord.Color.blue()
        )

        await send_func(embed=embed, view=view)


async def setup(bot):
    cog = ProblemCog(bot)
    await bot.add_cog(cog)