import os
import json
import asyncio
import shlex
import random
from pathlib import Path
from typing import List, Dict, Any, Optional, Set

import discord
from discord.ext import commands
from discord import app_commands

ARCHIVE_PATH = os.getenv("ARCHIVE_PATH")
GENERATOR_TIMEOUT = 5.0
SOLUTION_TIMEOUT = 5.0
CONCURRENCY_LIMITER = asyncio.Semaphore(3)


def find_generator_problems(base_path: str) -> List[Dict[str, Any]]:
    valid_problems = []
    if not base_path:
        return valid_problems

    base_dir = Path(base_path)
    if not base_dir.exists():
        return valid_problems

    for root, dirs, files in os.walk(base_dir):
        if "problem.json" in files:
            json_path = Path(root) / "problem.json"
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and "generator_args" in data and data["generator_args"]:
                        valid_problems.append({
                            "path": Path(root),
                            "name": data.get("problem_name", Path(root).name),
                            "generator_args": data["generator_args"],
                            "solution_file": data.get("solution_file")
                        })
            except Exception:
                pass

    valid_problems.sort(key=lambda x: str(x["path"]))
    return valid_problems


class PaginatedTestView(discord.ui.View):
    def __init__(self, test_results: List[Dict[str, Any]], problem_name: str):
        super().__init__(timeout=300)
        self.test_results = test_results
        self.problem_name = problem_name
        self.current_page = 0
        self.total_pages = len(test_results)
        self.message: Optional[discord.Message] = None
        self.update_buttons()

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


class SingleProblemSelect(discord.ui.Select):
    def __init__(self, problem_list: List[Dict[str, Any]]):
        options = []
        for item in problem_list[:25]:
            path_obj = item["path"]
            rel_parts = path_obj.parts[-3:] if len(path_obj.parts) >= 3 else path_obj.parts
            desc = "/".join(rel_parts)

            options.append(
                discord.SelectOption(
                    label=item["name"][:100],
                    description=desc[-100:],
                    value=str(path_obj)
                )
            )

        super().__init__(
            placeholder="Select a problem...",
            min_values=1,
            max_values=1,
            options=options,
            row=0
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_problem_path = self.values[0]
        await interaction.response.defer()


class TestCountSelect(discord.ui.Select):
    def __init__(self, default_count: int = 1):
        options = [
            discord.SelectOption(
                label=f"{i} test case{'s' if i > 1 else ''}",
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
            row=1
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.test_count = int(self.values[0])
        await interaction.response.defer()


class TestGeneratorView(discord.ui.View):
    def __init__(self, problem_list: List[Dict[str, Any]], initial_test_count: int, user_id: int, cog: "TestGeneratorCog"):
        super().__init__(timeout=300)
        self.selected_problem_path: Optional[str] = None
        self.problem_list = problem_list
        self.test_count = max(1, min(10, initial_test_count))
        self.user_id = user_id
        self.cog = cog
        self.message: Optional[discord.Message] = None
        self._released = False

        if problem_list:
            self.add_item(SingleProblemSelect(problem_list))
            self.add_item(TestCountSelect(default_count=self.test_count))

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

    @discord.ui.button(label="Generate Test", style=discord.ButtonStyle.primary, row=2)
    async def generate_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_problem_path:
            await interaction.response.send_message("Please select a problem first.", ephemeral=True)
            return

        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        status_msg = await interaction.followup.send(
            "```\nRequest queued. Waiting for an execution slot...\n```",
            wait=True
        )

        try:
            async with CONCURRENCY_LIMITER:
                await self.process_test_generation(status_msg)
        finally:
            self.release_user()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=2)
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

    async def process_test_generation(self, status_msg: discord.WebhookMessage):
        logs: List[str] = []

        async def log_status(text: str):
            logs.append(text)
            display_text = "```\n" + "\n".join(logs[-10:]) + "\n```"
            try:
                await status_msg.edit(content=display_text)
            except Exception:
                pass

        await log_status("Initializing...")

        prob_path = Path(self.selected_problem_path)
        json_path = prob_path / "problem.json"

        if not json_path.exists():
            await log_status("Error: 'problem.json' no longer exists in target path.")
            return

        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                generator_args_str = data.get("generator_args", "")
                solution_file_rel = data.get("solution_file")
                problem_name = data.get("problem_name", prob_path.name)
        except Exception as e:
            await log_status(f"Error reading 'problem.json': {str(e)}")
            return

        gen_exe_path = None
        possible_gen_exes = [
            prob_path / "gen.exe",
            prob_path / "generators" / "gen.exe",
            prob_path / "gen",
            prob_path / "generators" / "gen"
        ]

        for p_exe in possible_gen_exes:
            if p_exe.exists():
                gen_exe_path = p_exe
                break

        if not gen_exe_path:
            cpp_path = None
            possible_cpps = [
                prob_path / "generators" / "gen.cpp",
                prob_path / "gen.cpp"
            ]
            for p_cpp in possible_cpps:
                if p_cpp.exists():
                    cpp_path = p_cpp
                    break

            if not cpp_path:
                await log_status("Error: No 'gen.exe' found and no 'gen.cpp' available to compile.")
                return

            gen_exe_target = cpp_path.with_suffix(".exe" if os.name == "nt" else "")
            await log_status("Compiling generator...")

            compile_cmd = f"g++ -O2 \"{str(cpp_path)}\" -o \"{str(gen_exe_target)}\""

            try:
                proc = await asyncio.create_subprocess_shell(
                    compile_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                _, stderr = await proc.communicate()
                if proc.returncode != 0:
                    err_msg = stderr.decode('utf-8', errors='ignore')
                    await log_status(f"Generator Compilation Error:\n{err_msg[-500:]}")
                    return
                gen_exe_path = gen_exe_target
                await log_status("Generator compiled successfully.")
            except Exception as e:
                await log_status(f"System error during generator compilation: {str(e)}")
                return

        sol_exe_path = None
        if solution_file_rel:
            target_sol_exe = prob_path / ("solution.exe" if os.name == "nt" else "solution")
            if target_sol_exe.exists():
                sol_exe_path = target_sol_exe
            else:
                full_sol_src = prob_path / solution_file_rel
                if full_sol_src.exists():
                    await log_status("Compiling solution...")
                    compile_sol_cmd = f"g++ -O2 \"{str(full_sol_src)}\" -o \"{str(target_sol_exe)}\""
                    try:
                        proc = await asyncio.create_subprocess_shell(
                            compile_sol_cmd,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE
                        )
                        _, stderr = await proc.communicate()
                        if proc.returncode == 0:
                            sol_exe_path = target_sol_exe
                            await log_status("Solution compiled successfully.")
                        else:
                            await log_status("Solution compilation failed. Proceeding without solution output.")
                    except Exception:
                        await log_status("Error compiling solution. Proceeding without solution output.")

        parsed_args = shlex.split(generator_args_str)
        gen_name = gen_exe_path.name

        results = []
        for i in range(1, self.test_count + 1):
            await log_status(f"Generating test case {i}/{self.test_count}...")
            seed = random.randint(1, 2147483647)
            exec_cmd = [str(gen_exe_path)] + parsed_args + [str(seed)]
            args_joined = " ".join(parsed_args)
            cli_display = f"{gen_name} {args_joined} {seed}".strip()

            try:
                proc_gen = await asyncio.create_subprocess_exec(
                    *exec_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(prob_path)
                )

                try:
                    stdout_gen, stderr_gen = await asyncio.wait_for(proc_gen.communicate(), timeout=GENERATOR_TIMEOUT)
                    if proc_gen.returncode != 0:
                        err_text = stderr_gen.decode('utf-8', errors='ignore').strip()
                        results.append({
                            "seed": seed,
                            "cmd": cli_display,
                            "error": f"Generator Exit Code {proc_gen.returncode}\n{err_text}"
                        })
                        continue

                    input_data = stdout_gen.decode('utf-8', errors='ignore').strip()

                    output_data = ""
                    if sol_exe_path:
                        proc_sol = await asyncio.create_subprocess_exec(
                            str(sol_exe_path),
                            stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                            cwd=str(prob_path)
                        )

                        try:
                            stdout_sol, _ = await asyncio.wait_for(
                                proc_sol.communicate(input=input_data.encode('utf-8')),
                                timeout=SOLUTION_TIMEOUT
                            )
                            if proc_sol.returncode == 0:
                                output_data = stdout_sol.decode('utf-8', errors='ignore').strip()
                            else:
                                output_data = f"Solution Exit Code: {proc_sol.returncode}"
                        except asyncio.TimeoutError:
                            proc_sol.kill()
                            output_data = f"Solution Timed Out (> {SOLUTION_TIMEOUT}s)"
                    else:
                        output_data = "No valid solution file or compiled executable available."

                    results.append({
                        "seed": seed,
                        "cmd": cli_display,
                        "input": input_data,
                        "output": output_data
                    })

                except asyncio.TimeoutError:
                    proc_gen.kill()
                    results.append({
                        "seed": seed,
                        "cmd": cli_display,
                        "error": f"Generator Timed Out (> {GENERATOR_TIMEOUT}s)"
                    })

            except Exception as e:
                results.append({
                    "seed": seed,
                    "cmd": cli_display,
                    "error": str(e)
                })

        if not results:
            await log_status("Failed to generate any test cases.")
            return

        await log_status("Finished! Rendering results...")
        await asyncio.sleep(0.5)

        paginated_view = PaginatedTestView(results, problem_name)
        res_msg = await status_msg.edit(content=None, embed=paginated_view.get_embed(), view=paginated_view)
        paginated_view.message = res_msg


class TestGeneratorCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active_users: Set[int] = set()

    async def execute_gentest_flow(self, ctx_or_interaction, initial_count: int = 1, query: Optional[str] = None):
        user_id = ctx_or_interaction.user.id if isinstance(ctx_or_interaction, discord.Interaction) else ctx_or_interaction.author.id

        if isinstance(ctx_or_interaction, discord.Interaction):
            send_func = ctx_or_interaction.followup.send
            await ctx_or_interaction.response.defer(ephemeral=False)
        else:
            send_func = ctx_or_interaction.send

        if user_id in self.active_users:
            await send_func(":x: You already have an active generation process or selection session. Please finish or cancel it first.")
            return

        if initial_count < 1:
            initial_count = 1
        elif initial_count > 10:
            initial_count = 10

        if not ARCHIVE_PATH:
            await send_func(":x: Error: ARCHIVE_PATH environment variable is not configured.")
            return

        all_problems = find_generator_problems(ARCHIVE_PATH)

        if not all_problems:
            await send_func("No problem directories with valid 'generator_args' found in ARCHIVE_PATH.")
            return

        if query:
            filtered_problems = [
                p for p in all_problems 
                if query.lower() in p["name"].lower() or query.lower() in str(p["path"]).lower()
            ]
        else:
            filtered_problems = all_problems

        if not filtered_problems:
            await send_func(f"No generator-supported problems found matching query: '{query}'")
            return

        self.active_users.add(user_id)

        view = TestGeneratorView(filtered_problems[:25], initial_count, user_id, self)
        
        embed = discord.Embed(
            title="Test Case Generator",
            description=f"Found **{len(filtered_problems)}** problem(s).\nSelect a problem, adjust test count if needed, then click **Generate Test**.",
            color=discord.Color.green()
        )

        sent_msg = await send_func(embed=embed, view=view)
        view.message = sent_msg

    @commands.command(name="gentest", aliases=["test"], help="Generate test cases for a problem")
    async def gentest_prefix(self, ctx: commands.Context, *, args: Optional[str] = None):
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

        await self.execute_gentest_flow(ctx, count, query)

    @gentest_prefix.error
    async def gentest_prefix_error(self, ctx: commands.Context, error: Exception):
        await ctx.send(f"Command execution error: `{str(error)}`")

    @app_commands.command(name="gentest", description="Generate test cases for a problem supporting generator_args")
    async def gentest_slash(self, interaction: discord.Interaction, count: Optional[int] = 1, query: Optional[str] = None):
        await self.execute_gentest_flow(interaction, count if count else 1, query)


async def setup(bot):
    await bot.add_cog(TestGeneratorCog(bot))