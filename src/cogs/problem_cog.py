import asyncio
import difflib
import json
import logging
import os
import random
import shlex
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import discord
from discord import app_commands
from discord.ext import commands

from services.pdf_service import PDFService
from services.problem_service import ProblemService
from services.test_service import TestService
from ui.paginated_select import PaginatedSelectView


class ThrottledLogger:
    def __init__(self, message: discord.WebhookMessage, interval: float = 1.5):
        self.message = message
        self.interval = interval
        self.logs: List[str] = []
        self.last_update = 0.0

    async def log(self, text: str, force: bool = False):
        self.logs.append(text)
        now = time.time()
        if force or now - self.last_update >= self.interval:
            self.last_update = now
            await self.flush()

    async def flush(self):
        if not self.logs:
            return
        try:
            await self.message.edit(content="```\n" + "\n".join(self.logs[-10:]) + "\n```")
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
        temp_file = tempfile.NamedTemporaryFile(prefix=f"{self.problem_name}_tests_", suffix=".zip", delete=False)
        zip_path = Path(temp_file.name)
        temp_file.close()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, result in enumerate(valid_results, start=1):
                archive.writestr(f"test_{index:02d}.in", result.get("input", ""))
                archive.writestr(f"test_{index:02d}.out", result.get("output", ""))
        return str(zip_path)

    @staticmethod
    def create_multi_zip(problem_results: List[tuple[str, List[Dict[str, Any]]]]) -> Optional[str]:
        valid_groups = [
            (problem_name, results)
            for problem_name, results in problem_results
            if any(not result.get("error") for result in results)
        ]
        if not valid_groups:
            return None

        temp_file = tempfile.NamedTemporaryFile(prefix="psa_tests_", suffix=".zip", delete=False)
        zip_path = Path(temp_file.name)
        temp_file.close()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for problem_name, results in valid_groups:
                folder_name = Path(problem_name).name
                valid_results = [result for result in results if not result.get("error")]
                for index, result in enumerate(valid_results, start=1):
                    archive.writestr(f"{folder_name}/test_{index:02d}.in", result.get("input", ""))
                    archive.writestr(f"{folder_name}/test_{index:02d}.out", result.get("output", ""))
        return str(zip_path)

    def update_buttons(self):
        self.prev_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page == self.total_pages - 1

    def get_embed(self) -> discord.Embed:
        data = self.test_results[self.current_page]
        embed = discord.Embed(title=f"Test {self.current_page + 1}/{self.total_pages} - {self.problem_name}", color=discord.Color.blue())
        if data.get("error"):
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
        await interaction.response.send_message(f"**Seed:** `{data.get('seed', 'N/A')}`\n**Command:** ```{data.get('cmd', 'N/A')}```", ephemeral=True)


class TestCountSelect(discord.ui.Select):
    COUNTS = (1, 3, 5, 10, 15, 20, 30, 40)

    def __init__(self, default_count: int = 1, row: int = 2, counts: Optional[tuple[int, ...]] = None):
        available_counts = counts or self.COUNTS
        if default_count not in available_counts:
            default_count = 1
        options = [
            discord.SelectOption(label=f"{count} test case{'s' if count != 1 else ''}", value=str(count), default=count == default_count)
            for count in available_counts
        ]
        super().__init__(placeholder="Select test count...", min_values=1, max_values=1, options=options, row=row)

    async def callback(self, interaction: discord.Interaction):
        selected_count = int(self.values[0])
        self.view.test_count = selected_count
        self.view.cog.logger.info(
            "Test count selected by user %s: count=%s",
            interaction.user,
            selected_count,
        )
        for option in self.options:
            option.default = option.value == str(selected_count)
        self.view._update_action_buttons()
        if selected_count > 10:
            await interaction.response.send_message(
                "More than 10 test cases can only be exported as ZIP.",
                ephemeral=True,
            )
            await interaction.message.edit(view=self.view)
        else:
            await interaction.response.edit_message(view=self.view)


class ProblemNameModal(discord.ui.Modal, title="Search problem name"):
    name_input = discord.ui.TextInput(
        label="Problem name",
        placeholder="Enter a problem name...",
        required=False,
        max_length=100,
    )

    def __init__(self, search_view: "ProblemSearchView"):
        super().__init__()
        self.search_view = search_view
        self.name_input.default = search_view.name_query

    async def on_submit(self, interaction: discord.Interaction):
        self.search_view.name_query = str(self.name_input.value or "").strip()
        self.search_view.cog.logger.info(
            "Problem name search entered by user %s: query=%r",
            interaction.user,
            self.search_view.name_query,
        )
        await interaction.response.edit_message(
            content=self.search_view.get_status_text(),
            view=self.search_view,
        )


class ProblemTagSelect(discord.ui.Select):
    def __init__(self, tags: List[str], selected_tags: Optional[List[str]] = None):
        selected = {tag.casefold() for tag in selected_tags or []}
        options = [
            discord.SelectOption(label=tag[:100], value=tag[:100], default=tag.casefold() in selected)
            for tag in tags[:25]
        ]
        super().__init__(
            placeholder="Select tags (optional)...",
            min_values=0,
            max_values=min(len(options), 10),
            options=options or [discord.SelectOption(label="No tags available", value="__none__")],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_tags = [tag for tag in self.values if tag != "__none__"]
        for option in self.options:
            option.default = option.value in self.view.selected_tags
        self.view.cog.logger.info(
            "Problem tags selected by user %s: tags=%s",
            interaction.user,
            self.view.selected_tags,
        )
        await interaction.response.edit_message(
            content=self.view.get_status_text(),
            view=self.view,
        )


class ActiveProcessActionView(discord.ui.View):
    def __init__(
        self,
        cog: "ProblemCog",
        user_id: int,
        source,
        initial_count: int,
        query: Optional[str] = None,
        action_filter: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ):
        super().__init__(timeout=60)
        self.cog = cog
        self.user_id = user_id
        self.source = source
        self.initial_count = initial_count
        self.query = query
        self.action_filter = action_filter
        self.tags = tags or []

    @discord.ui.button(label="Cancel & Rerun", style=discord.ButtonStyle.primary)
    async def rerun_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot manage this active process.", ephemeral=True)
            return

        self.cog.cancel_active_process(self.user_id)
        await interaction.response.edit_message(
            content="Current process canceled. Reopening the problem selector...",
            view=None,
        )
        await self.cog._send_picker(self.source, self.initial_count, self.query, self.action_filter, self.tags)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot manage this active process.", ephemeral=True)
            return

        self.cog.cancel_active_process(self.user_id)
        await interaction.response.edit_message(content="Current process canceled.", view=None)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


class ProblemSearchView(discord.ui.View):
    def __init__(self, picker: "ProblemPickerView", tags: List[str]):
        super().__init__(timeout=180)
        self.picker = picker
        self.cog = picker.cog
        self.user_id = picker.user_id
        self.selected_tags: List[str] = list(picker.applied_tags)
        self.name_query = picker.applied_name_query
        self.add_item(ProblemTagSelect(tags, self.selected_tags))

    def get_status_text(self) -> str:
        name_text = self.name_query or "Any name"
        tags_text = ", ".join(self.selected_tags) if self.selected_tags else "Any tags"
        return f"Search filters ready\nName: **`{name_text}`**\nTags: **`{tags_text}`**"

    @discord.ui.button(label="Enter Name", style=discord.ButtonStyle.secondary, row=1)
    async def name_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot use this search.", ephemeral=True)
            return
        await interaction.response.send_modal(ProblemNameModal(self))

    @discord.ui.button(label="Search", style=discord.ButtonStyle.primary, row=1)
    async def search_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot use this search.", ephemeral=True)
            return
        filtered = self.picker.filter_problems(self.name_query, self.selected_tags)
        self.cog.logger.info(
            "Problem search applied by user %s: name=%r tags=%s matched=%s",
            interaction.user,
            self.name_query,
            self.selected_tags,
            len(filtered),
        )
        if not filtered:
            await interaction.response.send_message("No problems matched your search.", ephemeral=True)
            return
        self.picker.applied_name_query = self.name_query
        self.picker.applied_tags = list(self.selected_tags)
        self.picker.set_problems(filtered)
        self.picker._update_action_buttons()
        await interaction.response.edit_message(content="Search applied to the problem list.", view=None)
        if self.picker.message:
            await self.picker.message.edit(embed=self.picker.get_picker_embed(), view=self.picker)
        self.stop()

    @discord.ui.button(label="Clear selection", style=discord.ButtonStyle.danger, row=1)
    async def clear_all_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot use this search.", ephemeral=True)
            return

        self.picker.selected_problem_paths = []
        self.picker.selected_values = []
        self.picker.selected_value = None
        self.picker._build_components()
        self.picker._update_action_buttons()
        self.cog.logger.info("Problem selection cleared by user %s", interaction.user)

        if self.picker.message:
            await self.picker.message.edit(embed=self.picker.get_picker_embed(), view=self.picker)
        await interaction.response.edit_message(content="Selected problems cleared. Filters remain unchanged.", view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


class ProblemPickerView(PaginatedSelectView):
    def __init__(self, problems: List[Dict[str, Any]], initial_count: int, user_id: int, cog: "ProblemCog", action_filter: Optional[str] = None):
        self.all_problems = list(problems)
        items = self._build_items(problems)
        self.problems = {str(problem["path"]): problem for problem in problems}
        self.selected_problem_paths: List[str] = [str(problems[0]["path"])] if len(problems) == 1 else []
        self.test_count = max(1, min(40, initial_count))
        self.user_id = user_id
        self.cog = cog
        self.action_filter = action_filter
        self.applied_name_query = ""
        self.applied_tags: List[str] = []
        self.test_setup_open = False
        self.multi_test_setup = False
        self.message: Optional[discord.Message] = None
        self._released = False
        super().__init__(items, user_id, placeholder="Select up to 10 problems...", timeout=300, max_values=10, on_select_callback=self._handle_problem_select)
        self.cog.active_picker_by_user[self.user_id] = self
        self.remove_item(self.zip_button)
        action_buttons = (
            self.generate_test_button,
            self.generate_pdf_button,
            self.random_button,
            self.search_button,
            self.cancel_button,
        )
        for action_button in action_buttons:
            self.remove_item(action_button)
            action_button.row = 3
        for action_button in action_buttons:
            self.add_item(action_button)
        self._update_action_buttons()

    @staticmethod
    def _build_items(problems: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        items = []
        for problem in problems:
            path = problem["path"]
            parts = path.parts[-3:] if len(path.parts) >= 3 else path.parts
            available = []
            if problem.get("test_path"):
                available.append("test")
            if problem.get("pdf_path"):
                available.append("PDF")
            items.append({"label": problem["name"], "description": f"{' / '.join(parts)} | {' + '.join(available)}", "value": str(path)})
        return items

    def set_problems(self, problems: List[Dict[str, Any]]):
        self.items = self._build_items(problems)
        self.problems = {str(problem["path"]): problem for problem in problems}
        if len(problems) == 1:
            selected_path = str(problems[0]["path"])
            self.selected_problem_paths = [selected_path]
            self.selected_values = [selected_path]
            self.selected_value = selected_path
        else:
            self.selected_problem_paths = []
            self.selected_values = []
            self.selected_value = None
        self.current_page = 0
        self.total_pages = max(1, (len(self.items) + self.page_size - 1) // self.page_size)
        self._build_components()
        self._update_action_buttons()

    def get_selected_problem_summary(self, limit: int = 8) -> str:
        selected = [self.problems[path]["name"] for path in self.selected_problem_paths if path in self.problems]
        if not selected:
            return "No problems selected"
        if len(selected) <= limit:
            return ", ".join(selected)
        return ", ".join(selected[:limit]) + ", ..."

    def get_picker_embed(self) -> discord.Embed:
        filtered = bool(self.applied_name_query or self.applied_tags)
        selected_summary = self.get_selected_problem_summary()
        embed = discord.Embed(
            title="Select a Problem",
            description=f"Selected: {selected_summary}\n\nChoose a problem first, then select **Generate Test** or **Generate PDF**.",
            color=discord.Color.blurple(),
        )
        suffix = " (Filtered)" if filtered else ""
        embed.set_footer(text=f"Found {len(self.problems)} problem(s){suffix}.")
        return embed

    def filter_problems(self, name_query: str, tags: List[str]) -> List[Dict[str, Any]]:
        required_tags = {tag.casefold() for tag in tags}
        candidates = [
            problem for problem in self.all_problems
            if required_tags.issubset({str(tag).casefold() for tag in problem.get("tags", [])})
        ]
        if not name_query:
            return candidates
        query = name_query.casefold()
        direct_matches = [
            problem for problem in candidates
            if query in str(problem["name"]).casefold()
            or query in str(problem["path"]).casefold()
        ]
        if direct_matches:
            return direct_matches
        names = {str(problem["name"]).casefold(): problem for problem in candidates}
        close_names = difflib.get_close_matches(query, list(names), n=10, cutoff=0.45)
        return [names[name] for name in close_names]

    def get_search_tags(self) -> List[str]:
        return sorted({str(tag).strip() for problem in self.all_problems for tag in problem.get("tags", []) if str(tag).strip()}, key=str.casefold)

    async def _ensure_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("You cannot interact with this selection.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Filter", style=discord.ButtonStyle.success, row=3)
    async def search_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        self.cog.logger.info("Problem search opened by user %s", interaction.user)
        search_view = ProblemSearchView(self, self.get_search_tags())
        await interaction.response.send_message(
            "Filter the problem list by name and/or tags, then click **Search**.",
            view=search_view,
            ephemeral=True,
        )

    def _update_random_button(self):
        available_count = len(self.problems) - len(self.selected_problem_paths)
        self.random_button.disabled = (
            self.test_setup_open
            or len(self.selected_problem_paths) >= 10
            or available_count <= 0
        )

    def _update_action_buttons(self):
        selected = [self.problems[path] for path in self.selected_problem_paths if path in self.problems]
        test_problem = selected[0] if len(selected) == 1 else None
        self.generate_test_button.disabled = (
            not selected
            or any(not item.get("test_path") for item in selected)
            or self.action_filter == "pdf"
            or (self.test_setup_open and self.test_count > 10)
        )
        self.generate_pdf_button.disabled = not selected or any(not problem.get("pdf_path") for problem in selected) or self.action_filter == "test"
        if self.test_setup_open:
            self.generate_test_button.disabled = self.generate_test_button.disabled or not test_problem
            self.zip_button.disabled = self.zip_button.disabled or not selected or any(not item.get("test_path") for item in selected)
        self._update_random_button()

    async def _handle_problem_select(self, values: List[str], interaction: discord.Interaction):
        self.selected_problem_paths = values
        self.cog.logger.info(
            "Problems selected by user %s: count=%s paths=%s",
            interaction.user,
            len(values),
            values,
        )
        self._update_action_buttons()
        try:
            await interaction.message.edit(embed=self.get_picker_embed(), view=self)
        except Exception:
            pass

    def release_user(self):
        if not self._released:
            self._released = True
            self.cog.active_users.discard(self.user_id)
            self.cog.active_picker_by_user.pop(self.user_id, None)

    async def on_timeout(self):
        self.cog.logger.info("Problem picker timed out for user %s", self.user_id)
        self.release_user()
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(content=":alarm_clock: Selection timed out.", view=self)
            except Exception:
                pass

    async def _generate_tests(self, interaction: discord.Interaction, export_zip: bool):
        if not await self._ensure_owner(interaction):
            return
        selected = [self.problems[path] for path in self.selected_problem_paths if path in self.problems]
        problem = selected[0] if len(selected) == 1 else None
        if not selected or any(not item.get("test_path") for item in selected):
            self.cog.logger.warning(
                "Test generation rejected: user=%s selected_count=%s",
                interaction.user,
                len(self.selected_problem_paths),
            )
            await interaction.response.send_message("Please select a problem that supports test generation.", ephemeral=True)
            return
        if not export_zip and (self.test_count > 10 or len(selected) > 1):
            self.cog.logger.warning(
                "On-screen test generation rejected: user=%s problem=%s count=%s",
                interaction.user,
                problem["name"] if problem else "multiple problems",
                self.test_count,
            )
            await interaction.response.send_message("More than 10 test cases can only be exported as ZIP.", ephemeral=True)
            return
        try:
            self.cog.logger.info(
                "Test generation started: user=%s problems=%s count=%s export_zip=%s",
                interaction.user,
                [item["name"] for item in selected],
                self.test_count,
                export_zip,
            )
            for item in self.children:
                item.disabled = True
            await interaction.response.edit_message(view=self)
            status_msg = await interaction.followup.send("```\nRequest queued. Waiting for execution slot...\n```", wait=True)
            logger = ThrottledLogger(status_msg)
            problem_results = []
            for index, selected_problem in enumerate(selected, start=1):
                await logger.log(f"Generating tests for problem {index}/{len(selected)}: {selected_problem['name']}...")
                results = await TestService.generate_tests(selected_problem["test_path"], self.test_count, logger.log)
                problem_results.append((selected_problem["name"], results))
            results = problem_results[0][1] if problem else []
            if len(selected) > 1:
                zip_path = PaginatedTestView.create_multi_zip(problem_results)
                if not zip_path:
                    self.cog.logger.error("Multi-problem ZIP has no successful results: problems=%s", [item["name"] for item in selected])
                    await logger.log("No successful test cases are available to export.", force=True)
                    return
                try:
                    await logger.log("Finished! Uploading ZIP to Discord...", force=True)
                    await status_msg.edit(content=f"Test files for {len(selected)} problems.", attachments=[discord.File(zip_path, filename=Path(zip_path).name)])
                finally:
                    try:
                        os.remove(zip_path)
                    except OSError:
                        pass
                self.cog.logger.info("Multi-problem test generation completed: problems=%s count=%s", len(selected), self.test_count)
                return
            if not results:
                self.cog.logger.error("Test generation returned no results: problem=%s", problem["name"])
                await logger.log("Failed to generate test cases.", force=True)
                return
            result_view = PaginatedTestView(results, problem["name"])
            if export_zip:
                zip_path = result_view.create_zip()
                if not zip_path:
                    self.cog.logger.error("ZIP export has no successful results: problem=%s", problem["name"])
                    await logger.log("No successful test cases are available to export.", force=True)
                    return
                try:
                    await status_msg.edit(content=f"Test files for **{problem['name']}**.", attachments=[discord.File(zip_path, filename=Path(zip_path).name)])
                finally:
                    try:
                        os.remove(zip_path)
                    except OSError:
                        pass
                return
            self.cog.logger.info("Test generation completed: problem=%s count=%s", problem["name"], len(results))
            await logger.log("Finished! Rendering results...", force=True)
            await asyncio.sleep(0.3)
            result_message = await status_msg.edit(content=None, embed=result_view.get_embed(), view=result_view)
            result_view.message = result_message
        except Exception:
            self.cog.logger.exception(
                "Test generation failed: problems=%s user=%s",
                [item["name"] for item in selected],
                interaction.user,
            )
            raise
        finally:
            self.release_user()

    async def _open_test_setup(self, interaction: discord.Interaction):
        if not await self._ensure_owner(interaction):
            return
        selected = [self.problems[path] for path in self.selected_problem_paths if path in self.problems]
        problem = selected[0] if len(selected) == 1 else None
        if not selected or any(not item.get("test_path") for item in selected):
            self.cog.logger.warning("Test setup rejected: user=%s", interaction.user)
            await interaction.response.send_message("Please select a problem that supports test generation.", ephemeral=True)
            return

        self.test_setup_open = True
        self.multi_test_setup = len(selected) > 1
        self.cog.logger.info(
            "Test setup opened: user=%s problems=%s multi=%s",
            interaction.user,
            [item["name"] for item in selected],
            self.multi_test_setup,
        )
        self.remove_item(self.generate_pdf_button)
        self.remove_item(self.random_button)
        self.remove_item(self.search_button)
        self.remove_item(self.generate_test_button)
        self.remove_item(self.cancel_button)
        self.add_item(TestCountSelect(
            default_count=self.test_count,
            row=2,
            counts=(1, 3, 5, 10) if self.multi_test_setup else None,
        ))
        self.generate_test_button.row = 3
        self.zip_button.row = 3
        self.cancel_button.row = 3
        self.add_item(self.generate_test_button)
        self.add_item(self.zip_button)
        self.add_item(self.cancel_button)
        self._update_action_buttons()
        embed = discord.Embed(
            title=f"Generate Tests - {problem['name'] if problem else f'{len(selected)} problems'}",
            description=(
                "Select the number of test cases per problem, then choose **Generate Test** or **ZIP**."
                if self.multi_test_setup
                else "Select the number of test cases, then choose **Generate Test** or **ZIP**."
            ),
            color=discord.Color.green(),
        )
        if self.multi_test_setup and not interaction.response.is_done():
            await interaction.response.send_message(
                "Multiple problems selected. The same number of tests will be generated per problem and exported as a single ZIP. No direct preview.",
                ephemeral=True,
            )
        if interaction.response.is_done():
            await interaction.message.edit(embed=embed, view=self)
        else:
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Generate Test", style=discord.ButtonStyle.primary, row=3)
    async def generate_test_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        if not self.test_setup_open:
            await self._open_test_setup(interaction)
        else:
            await self._generate_tests(interaction, export_zip=False)

    @discord.ui.button(label="Generate PDF", style=discord.ButtonStyle.primary, row=3)
    async def generate_pdf_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        selected = [self.problems[path] for path in self.selected_problem_paths if path in self.problems]
        if not selected or any(not problem.get("pdf_path") for problem in selected):
            self.cog.logger.warning("PDF generation rejected: user=%s selected_count=%s", interaction.user, len(selected))
            await interaction.response.send_message("Please select one or more problems that support PDF generation.", ephemeral=True)
            return
        try:
            self.cog.logger.info(
                "PDF generation started: user=%s count=%s problems=%s",
                interaction.user,
                len(selected),
                [problem["name"] for problem in selected],
            )
            for item in self.children:
                item.disabled = True
            await interaction.response.edit_message(view=self)
            status_msg = await interaction.followup.send(f":gear: Compiling PDF for **{len(selected)}** problem(s)...", wait=True)
            logger = ThrottledLogger(status_msg)
            success, pdf_path, message = await PDFService.generate_pdf([Path(problem["pdf_path"]) for problem in selected], logger.log)
            if success and pdf_path:
                self.cog.logger.info("PDF generation completed: user=%s count=%s", interaction.user, len(selected))
                try:
                    await status_msg.edit(content=f":white_check_mark: {message}", attachments=[discord.File(pdf_path, filename=Path(pdf_path).name)])
                finally:
                    try:
                        os.remove(pdf_path)
                    except OSError:
                        pass
            else:
                self.cog.logger.error("PDF generation failed: user=%s message=%s", interaction.user, message)
                await status_msg.edit(content=f":x: {message}")
        except Exception:
            self.cog.logger.exception("PDF generation raised an exception: user=%s", interaction.user)
            raise
        finally:
            self.release_user()

    @discord.ui.button(label="Random", style=discord.ButtonStyle.secondary, row=3)
    async def random_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        available_paths = [
            path for path in self.problems
            if path not in self.selected_problem_paths
        ]
        if not available_paths or len(self.selected_problem_paths) >= 10:
            self._update_random_button()
            await interaction.response.edit_message(view=self)
            return

        selected_path = random.choice(available_paths)
        self.selected_problem_paths.append(selected_path)
        self.cog.logger.info(
            "Random problem appended by user %s: path=%s selected_count=%s",
            interaction.user,
            selected_path,
            len(self.selected_problem_paths),
        )
        self.selected_values = list(self.selected_problem_paths)
        self.selected_value = selected_path
        self._build_components()
        self._update_action_buttons()
        await interaction.response.edit_message(embed=self.get_picker_embed(), view=self)

    @discord.ui.button(label="ZIP", style=discord.ButtonStyle.secondary, row=4)
    async def zip_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        await self._generate_tests(interaction, export_zip=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=3)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._ensure_owner(interaction):
            return
        self.cog.logger.info("Problem operation canceled: user=%s", interaction.user)
        self.release_user()
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content=":x: Operation canceled by user.", view=self)
        self.stop()


class ProblemCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active_users: Set[int] = set()
        self.active_picker_by_user: Dict[int, "ProblemPickerView"] = {}
        self.logger = logging.getLogger("psa_helper_bot")
        self.logger.info("Problem cog initialized")

    def check_user_active(self, user_id: int) -> bool:
        return user_id in self.active_users

    def cancel_active_process(self, user_id: int) -> Optional["ProblemPickerView"]:
        active_view = self.active_picker_by_user.pop(user_id, None)
        self.active_users.discard(user_id)
        if active_view is not None:
            active_view.stop()
            active_view.release_user()
        return active_view

    def _merge_problems(self, archive_path: str, query: Optional[str], tags: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        merged: Dict[str, Dict[str, Any]] = {}
        for problem in ProblemService.find_generator_problems(archive_path):
            path = str(problem["path"])
            merged[path] = {
                "path": problem["path"],
                "name": problem["name"],
                "tags": problem.get("tags", []),
                "test_path": path,
                "pdf_path": None,
            }
        for path_obj in ProblemService.find_statement_directories(archive_path):
            path = str(path_obj)
            entry = merged.setdefault(
                path,
                {
                    "path": path_obj,
                    "name": path_obj.name,
                    "tags": self._read_problem_tags(path_obj),
                    "test_path": None,
                    "pdf_path": None,
                },
            )
            entry["pdf_path"] = path
        query_lower = query.lower() if query else None
        required_tags = {tag.casefold() for tag in tags or []}
        values = list(merged.values())
        if query_lower:
            values = [item for item in values if query_lower in item["name"].lower() or query_lower in str(item["path"]).lower()]
        if required_tags:
            values = [
                item for item in values
                if required_tags.issubset({str(tag).strip().casefold() for tag in item.get("tags", [])})
            ]
        values = sorted(values, key=lambda item: str(item["path"]))
        self.logger.info(
            "Problem archive scanned: total=%s query=%r tags=%s matched=%s",
            len(merged),
            query,
            tags or [],
            len(values),
        )
        return values

    @staticmethod
    def _read_problem_tags(path: Path) -> List[str]:
        json_path = path / "problem.json"
        try:
            with json_path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            tags = data.get("tags", []) if isinstance(data, dict) else []
            if not isinstance(tags, list):
                tags = [tags]
            return [str(tag).strip() for tag in tags if str(tag).strip()]
        except (OSError, json.JSONDecodeError):
            return []

    async def _send_picker(
        self,
        source,
        initial_count: int,
        query: Optional[str],
        action_filter: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ):
        user_id = source.user.id if isinstance(source, discord.Interaction) else source.author.id
        self.logger.info(
            "Problem picker requested: user=%s count=%s query=%r tags=%s filter=%s",
            user_id,
            initial_count,
            query,
            tags or [],
            action_filter,
        )
        if isinstance(source, discord.Interaction):
            if not source.response.is_done():
                await source.response.defer()
            send_func = source.followup.send
        else:
            send_func = source.send
        if self.check_user_active(user_id):
            self.logger.warning("Problem picker rejected for active user: user=%s", user_id)
            action_view = ActiveProcessActionView(self, user_id, source, initial_count, query, action_filter, tags)
            message = ":x: You already have an active process running. Please finish or cancel it first."
            if isinstance(source, discord.Interaction):
                await send_func(message, view=action_view, ephemeral=True)
            else:
                await send_func(message, view=action_view)
            return
        archive_path = ProblemService.get_archive_path()
        if not archive_path:
            self.logger.error("Problem picker failed: ARCHIVE_PATH is not configured")
            await send_func(":x: Error: ARCHIVE_PATH environment variable is not configured.")
            return
        problems = self._merge_problems(archive_path, query, tags)
        if action_filter == "test":
            problems = [problem for problem in problems if problem.get("test_path")]
        elif action_filter == "pdf":
            problems = [problem for problem in problems if problem.get("pdf_path")]
        if not problems:
            self.logger.warning("Problem picker found no usable problems: user=%s filter=%s", user_id, action_filter)
            suffix = f" matching query: {query!r}" if query else ""
            await send_func(f":warning: No problems found{suffix}.")
            return
        self.active_users.add(user_id)
        view = ProblemPickerView(problems, initial_count, user_id, self, action_filter)
        embed = view.get_picker_embed()
        view.message = await send_func(embed=embed, view=view)
        self.logger.info("Problem picker opened: user=%s problems=%s filter=%s", user_id, len(problems), action_filter)

    @commands.group(name="p", aliases=["prob"], invoke_without_command=True)
    async def problem_group(self, ctx: commands.Context, *, args: Optional[str] = None):
        self.logger.info("Problem group invoked by %s", ctx.author)
        if ctx.invoked_subcommand is None:
            count, query, tags = self._parse_picker_args(args)
            await self._send_picker(ctx, count, query, None, tags)

    @problem_group.command(name="test", aliases=["gentest"])
    async def test_subcommand(self, ctx: commands.Context, *, args: Optional[str] = None):
        count, query, tags = self._parse_picker_args(args)
        self.logger.info("Test command invoked by %s: count=%s query=%r tags=%s", ctx.author, count, query, tags)
        await self._send_picker(ctx, count, query, "test", tags)

    @problem_group.command(name="pdf", aliases=["genpdf"])
    async def pdf_subcommand(self, ctx: commands.Context, *, query: Optional[str] = None):
        _, parsed_query, tags = self._parse_picker_args(query)
        self.logger.info("PDF command invoked by %s: query=%r tags=%s", ctx.author, parsed_query, tags)
        await self._send_picker(ctx, 1, parsed_query, "pdf", tags)

    @commands.command(name="gentest")
    async def gentest_legacy(self, ctx: commands.Context, *, args: Optional[str] = None):
        await self.test_subcommand(ctx, args=args)

    @commands.command(name="genpdf")
    async def genpdf_legacy(self, ctx: commands.Context, *, query: Optional[str] = None):
        await self.pdf_subcommand(ctx, query=query)

    p_slash = app_commands.Group(name="p", description="Problem archive management commands")

    @p_slash.command(name="dashboard", description="Select a problem and generate tests or PDF")
    async def dashboard_slash(self, interaction: discord.Interaction):
        self.logger.info("Slash dashboard invoked by %s", interaction.user)
        await self._send_picker(interaction, 1, None)

    @p_slash.command(name="test", description="Select a problem and generate test cases")
    async def test_slash(
        self,
        interaction: discord.Interaction,
        count: Optional[int] = 1,
        name: Optional[str] = None,
        tags: Optional[str] = None,
    ):
        parsed_tags = self._parse_tags(tags)
        self.logger.info("Slash test invoked by %s: count=%s name=%r tags=%s", interaction.user, count, name, parsed_tags)
        await self._send_picker(interaction, count or 1, name, "test", parsed_tags)

    @p_slash.command(name="pdf", description="Select a problem and generate its statement PDF")
    async def pdf_slash(self, interaction: discord.Interaction, name: Optional[str] = None, tags: Optional[str] = None):
        parsed_tags = self._parse_tags(tags)
        self.logger.info("Slash PDF invoked by %s: name=%r tags=%s", interaction.user, name, parsed_tags)
        await self._send_picker(interaction, 1, name, "pdf", parsed_tags)

    @staticmethod
    def _parse_tags(raw_tags: Optional[str]) -> List[str]:
        if not raw_tags:
            return []
        return [tag.strip() for tag in raw_tags.replace("|", ",").split(",") if tag.strip()]

    @classmethod
    def _parse_picker_args(cls, args: Optional[str]) -> tuple[int, Optional[str], List[str]]:
        if not args:
            return 1, None, []
        try:
            tokens = shlex.split(args)
        except ValueError:
            return 1, args, []

        count = 1
        named_query: Optional[str] = None
        query_parts = []
        tags = []
        for token in tokens:
            lower_token = token.lower()
            if lower_token.startswith(("count:", "c:")):
                raw_count = token.split(":", 1)[1]
                if raw_count.isdigit():
                    count = int(raw_count)
                continue
            if lower_token.startswith(("name:", "n:")):
                named_query = token.split(":", 1)[1]
                continue
            if lower_token.startswith(("tag:", "tags:")):
                raw_tag = token.split(":", 1)[1]
                tags.extend(cls._parse_tags(raw_tag))
            elif not query_parts and count == 1 and token.isdigit():
                count = int(token)
            else:
                query_parts.append(token)
        query = named_query or " ".join(query_parts) or None
        return count, query, tags


async def setup(bot):
    await bot.add_cog(ProblemCog(bot))
