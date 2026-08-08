import os
import asyncio
import logging
import tempfile
import shutil
from pathlib import Path
from typing import List, Optional

import discord
from discord.ext import commands
from discord import app_commands

ARCHIVE_PATH = os.getenv("ARCHIVE_PATH")
MAX_FILE_SIZE = 10 * 1024 * 1024

logger = logging.getLogger(__name__)

def find_statement_directories(base_path: str) -> List[Path]:
    valid_dirs = []
    if not base_path:
        return valid_dirs
    base_dir = Path(base_path)
    if not base_dir.exists():
        return valid_dirs

    for root, dirs, files in os.walk(base_dir):
        if "statement.tex" in files:
            valid_dirs.append(Path(root))
    
    valid_dirs.sort(key=lambda p: str(p))
    return valid_dirs


class ProblemSelect(discord.ui.Select):
    def __init__(self, problem_paths: List[Path]):
        options = []
        for path in problem_paths[:25]:
            rel_parts = path.parts[-3:] if len(path.parts) >= 3 else path.parts
            label_text = "/".join(rel_parts)
            options.append(
                discord.SelectOption(
                    label=path.name,
                    description=label_text,
                    value=str(path)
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
        await interaction.response.send_message(
            f"Selected {len(self.values)} problem(s). Click 'Generate PDF' to proceed.",
            ephemeral=True
        )


class PDFGeneratorView(discord.ui.View):
    def __init__(self, problem_paths: List[Path]):
        super().__init__(timeout=180)
        self.selected_paths: List[str] = []
        self.problem_paths = problem_paths

        if problem_paths:
            self.add_item(ProblemSelect(problem_paths))

    @discord.ui.button(label="Generate PDF", style=discord.ButtonStyle.primary, row=2)
    async def generate_pdf_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_paths:
            await interaction.response.send_message("No problems selected from the list.", ephemeral=True)
            return

        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        status_msg = await interaction.followup.send(
            f"Compiling PDF for {len(self.selected_paths)} problem(s)...", 
            wait=True
        )

        await self.process_pdf_generation(interaction, status_msg)

    async def process_pdf_generation(self, interaction: discord.Interaction, status_msg: discord.WebhookMessage):
        selected_paths_objs = [Path(p) for p in self.selected_paths]
        
        with tempfile.TemporaryDirectory() as temp_dir:
            formatted_args = ' '.join([f'"{str(p)}"' for p in selected_paths_objs])
            cmd = f'son pdf {formatted_args}'

            try:
                process = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=temp_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )

                stdout, stderr = await process.communicate()
                output_log = stdout.decode('utf-8', errors='ignore') + "\n" + stderr.decode('utf-8', errors='ignore')

                if len(selected_paths_objs) == 1:
                    expected_pdf_name = f"{selected_paths_objs[0].name}.pdf"
                else:
                    expected_pdf_name = "contest.pdf"

                expected_pdf_path = Path(temp_dir) / expected_pdf_name

                if expected_pdf_path.exists():
                    file_size = expected_pdf_path.stat().st_size

                    if file_size > MAX_FILE_SIZE:
                        await status_msg.edit(
                            content=f"Error: Generated file ({expected_pdf_name}) size is {file_size / (1024*1024):.2f} MB, exceeding the 10 MB limit."
                        )
                        return

                    discord_file = discord.File(fp=str(expected_pdf_path), filename=expected_pdf_name)
                    await status_msg.edit(
                        content=f"PDF generation completed successfully ({len(selected_paths_objs)} problem(s)).",
                        attachments=[discord_file]
                    )
                else:
                    error_summary = f"```\n{output_log[-1000:]}\n```" if output_log.strip() else "No log output."
                    await status_msg.edit(
                        content=f"Compilation failed: Could not find expected output file '{expected_pdf_name}'.\nLog:\n{error_summary}"
                    )

            except Exception as e:
                await status_msg.edit(content=f"System error executing compilation command: {str(e)}")


class PDFCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def execute_genpdf_flow(self, ctx_or_interaction, query: Optional[str] = None):
        if isinstance(ctx_or_interaction, discord.Interaction):
            send_func = ctx_or_interaction.followup.send
            await ctx_or_interaction.response.defer(ephemeral=False)
        else:
            send_func = ctx_or_interaction.send

        if not ARCHIVE_PATH:
            await send_func("Error: ARCHIVE_PATH environment variable is not configured.")
            return

        all_dirs = find_statement_directories(ARCHIVE_PATH)

        if not all_dirs:
            await send_func("No directories containing 'statement.tex' found in configured archive path.")
            return

        if query:
            filtered_dirs = [p for p in all_dirs if query.lower() in str(p).lower()]
        else:
            filtered_dirs = all_dirs

        if not filtered_dirs:
            await send_func(f"No problem directories found matching query: '{query}'")
            return

        view = PDFGeneratorView(filtered_dirs[:25])
        
        embed = discord.Embed(
            title="Problem PDF Generator",
            description=f"Found {len(filtered_dirs)} directory(ies) containing statement.tex.\n\nSelect up to 10 problems from the dropdown below and click 'Generate PDF'.",
            color=discord.Color.blue()
        )

        await send_func(embed=embed, view=view)

    @commands.command(name="genpdf", aliases=["pdf"], help="Search and generate PDF for problem statements")
    async def gen_pdf_prefix(self, ctx: commands.Context, *, query: Optional[str] = None):
        await self.execute_genpdf_flow(ctx, query)

    @app_commands.command(name="genpdf", description="Search and select problem directories containing statement.tex to compile PDF")
    async def gen_pdf_slash(self, interaction: discord.Interaction, query: Optional[str] = None):
        await self.execute_genpdf_flow(interaction, query)


async def setup(bot):
    await bot.add_cog(PDFCog(bot))