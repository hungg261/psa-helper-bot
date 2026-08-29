import os
import sys
import json
import asyncio
import logging
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import List, Dict, Any
import discord
from discord.ext import commands
from services.command_runner import run_command
from services.variables_service import VariablesService

logger = logging.getLogger(__name__)


class AdminCog(commands.Cog):
    MAX_LOG_ZIP_SIZE = 25 * 1024 * 1024

    def __init__(self, bot):
        self.bot = bot

    def _get_logs_dir(self) -> Path:
        return Path(__file__).resolve().parents[2] / "data" / "logs"

    def _build_logs_zip(self, logs_dir: Path) -> str | None:
        if not logs_dir.exists():
            return None

        log_files = sorted(logs_dir.glob("*.log"))
        if not log_files:
            return None

        total_size = sum(path.stat().st_size for path in log_files)
        if total_size > self.MAX_LOG_ZIP_SIZE:
            return None

        temp_file = tempfile.NamedTemporaryFile(prefix="psa_logs_", suffix=".zip", delete=False)
        zip_path = Path(temp_file.name)
        temp_file.close()

        try:
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for log_file in log_files:
                    archive.write(log_file, arcname=log_file.name)
        except Exception:
            try:
                zip_path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        if zip_path.stat().st_size > self.MAX_LOG_ZIP_SIZE:
            try:
                zip_path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        return str(zip_path)

    async def _run_git_cmd(self, cwd: str, *args: str):
        if not cwd or not os.path.exists(cwd):
            logger.error("Cannot run git %s: invalid cwd=%s", " ".join(args), cwd)
            return -1, f"Path invalid or does not exist: {cwd}"
        try:
            code, stdout, stderr = await run_command(["git", *args], cwd=Path(cwd))
            return code, stdout.strip() or stderr.strip()
        except Exception as e:
            logger.exception("Git command failed in %s", cwd)
            return -1, str(e)

    def _find_generator_problems(self, base_path: str) -> List[Dict[str, Any]]:
        valid_problems = []
        base_dir = Path(base_path)
        if not base_dir.exists():
            return valid_problems

        for root, dirs, files in os.walk(base_dir):
            if "problem.json" in files:
                json_path = Path(root) / "problem.json"
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and data.get("generator_args"):
                            valid_problems.append({
                                "path": Path(root),
                                "name": data.get("problem_name", Path(root).name),
                                "generator_args": data["generator_args"],
                                "solution_file": data.get("solution_file")
                            })
                except Exception:
                    pass
        return valid_problems

    async def _compile_file(self, src_path: Path, target_exe: Path) -> bool:
        command = ["g++", "-O2", str(src_path), "-o", str(target_exe)]
        try:
            code, _, _ = await run_command(command, cwd=src_path.parent)
            return code == 0
        except Exception:
            logger.exception("C++ compilation command failed for %s", src_path)
            return False

    @commands.group(name="admin", hidden=True, invoke_without_command=True)
    @commands.is_owner()
    async def admin_group(self, ctx: commands.Context):
        logger.info("Admin group invoked by %s", ctx.author)
        if ctx.invoked_subcommand is None:
            await ctx.send(":warning: Invalid admin subcommand.")

    @admin_group.command(name="shutdown", hidden=True)
    @commands.is_owner()
    async def shutdown(self, ctx: commands.Context):
        await ctx.send("Shutting down the bot...")
        logger.info("Bot shutdown initiated by owner.")
        self.bot.shutdown_requested = True
        await self.bot.close()

    @admin_group.command(name="update", hidden=True)
    @commands.is_owner()
    async def update(self, ctx: commands.Context):
        logger.info("Admin update invoked by %s", ctx.author)
        archive_path = os.getenv("ARCHIVE_PATH")
        code, out = await self._run_git_cmd(archive_path, "pull")
        msg = out[:1900] if out else "No output"
        await ctx.send(f"Git pull `ARCHIVE_PATH`:\n```\n{msg}\n```")

    @admin_group.command(name="clean", hidden=True)
    @commands.is_owner()
    async def clean(self, ctx: commands.Context):
        logger.info("Admin clean invoked by %s", ctx.author)
        archive_path = os.getenv("ARCHIVE_PATH")
        code, out = await self._run_git_cmd(archive_path, "clean", "-dfX")
        msg = out[:1900] if out else "No output / already clean"
        await ctx.send(f"Git clean `ARCHIVE_PATH`:\n```\n{msg}\n```")

    @admin_group.command(name="set", hidden=True)
    @commands.is_owner()
    async def set_variable(self, ctx: commands.Context, *, assignment: str = ""):
        if "=" not in assignment:
            await ctx.send("Usage: `.admin set name=value`")
            return

        name, value = assignment.split("=", 1)
        name = name.strip()
        if not name:
            await ctx.send("Variable name cannot be empty.")
            return
        if name.lower() == "debug":
            name = "debug"

        try:
            VariablesService.set(name, value.strip())
        except OSError:
            logger.exception("Failed to save variable %s", name)
            await ctx.send(":x: Failed to save variable.")
            return

        if name.lower() != "debug" or value.strip().lower() not in {"1", "true", "on", "yes"}:
            await ctx.send(f"Variable `{name}` saved.")

    @admin_group.command(name="compile", hidden=True)
    @commands.is_owner()
    async def compile_all(self, ctx: commands.Context):
        logger.info("Admin compile invoked by %s", ctx.author)
        archive_path = os.getenv("ARCHIVE_PATH")
        if not archive_path or not os.path.exists(archive_path):
            await ctx.send(":x: `ARCHIVE_PATH` environment variable is not configured or path invalid.")
            return

        status_msg = await ctx.send("Scanning problems and initializing compilation batch...")

        problems = self._find_generator_problems(archive_path)
        if not problems:
            await status_msg.edit(content=":warning: No valid problem directories with `generator_args` found.")
            return

        total_problems = len(problems)
        gen_success = 0
        gen_failed = 0
        gen_skipped = 0
        val_success = 0
        val_failed = 0
        val_skipped = 0
        sol_success = 0
        sol_failed = 0
        sol_skipped = 0

        for idx, prob in enumerate(problems, 1):
            if idx % 3 == 0 or idx == total_problems:
                try:
                    await status_msg.edit(content=f"Compiling... [{idx}/{total_problems}] problems processed.")
                except Exception:
                    pass

            prob_path = prob["path"]

            gen_cpp_path = prob_path / "gen.cpp"
            if gen_cpp_path.exists():
                gen_exe_target = prob_path / "gen.exe"
                if gen_exe_target.exists():
                    gen_skipped += 1
                else:
                    if await self._compile_file(gen_cpp_path, gen_exe_target):
                        gen_success += 1
                    else:
                        gen_failed += 1
            else:
                gen_skipped += 1

            val_cpp_path = prob_path / "validator.cpp"
            if val_cpp_path.exists():
                val_exe_target = prob_path / "validator.exe"
                if val_exe_target.exists():
                    val_skipped += 1
                else:
                    if await self._compile_file(val_cpp_path, val_exe_target):
                        val_success += 1
                    else:
                        val_failed += 1
            else:
                val_skipped += 1

            sol_file_rel = prob.get("solution_file")
            if sol_file_rel:
                sol_src = prob_path / sol_file_rel
                if sol_src.exists() and sol_src.suffix.lower() in [".cpp", ".cc", ".cxx", ".c++"]:
                    sol_exe_target = prob_path / "solution.exe"
                    if sol_exe_target.exists():
                        sol_skipped += 1
                    else:
                        if await self._compile_file(sol_src, sol_exe_target):
                            sol_success += 1
                        else:
                            sol_failed += 1
                else:
                    sol_skipped += 1
            else:
                sol_skipped += 1

        summary = (
            f":white_check_mark: **Batch Compilation Completed**\n"
            f"```\n"
            f"Total problems scanned : {total_problems}\n"
            f"Generators compiled    : {gen_success} success, {gen_failed} failed, {gen_skipped} skipped\n"
            f"Validators compiled    : {val_success} success, {val_failed} failed, {val_skipped} skipped\n"
            f"Solutions compiled     : {sol_success} success, {sol_failed} failed, {sol_skipped} skipped\n"
            f"```"
        )
        await status_msg.edit(content=summary)

    @admin_group.command(name="get", hidden=True)
    @commands.is_owner()
    async def get_logs(self, ctx: commands.Context, target: str = ""):
        target = (target or "").strip()
        normalized = target.lower()

        if normalized in {"log", "logs"}:
            logs_dir = self._get_logs_dir()
            logs_dir.mkdir(parents=True, exist_ok=True)
            zip_path = self._build_logs_zip(logs_dir)
            if not zip_path:
                await ctx.send(":x: No log files available or the combined log archive is too large to upload to Discord.")
                return

            try:
                await ctx.send(content="Log archive:", file=discord.File(zip_path, filename=Path(zip_path).name))
            finally:
                try:
                    os.remove(zip_path)
                except OSError:
                    pass
            return

        if normalized.startswith("var:"):
            var_name = normalized.split(":", 1)[1].strip()
            if not var_name:
                await ctx.send("Invalid variable lookup. Usage: `.admin get var:<variable_name>`")
                return

            variable_data = VariablesService._load()
            if var_name not in variable_data:
                await ctx.send(f":x: Variable `{var_name}` does not exist in `./data/variables.json`.")
                return

            await ctx.send(f"Variable `{var_name}` = `{variable_data[var_name]}`")
            return

        await ctx.send("Invalid target. Usage: `.admin get <args>`")

    @admin_group.command(name="restart", hidden=True)
    @commands.is_owner()
    async def restart(self, ctx: commands.Context):
        logger.info("Admin restart invoked by %s", ctx.author)
        await ctx.send("Pulling updates, then restarting...")
        archive_path = os.getenv("ARCHIVE_PATH")
        if archive_path:
            _, out_archive = await self._run_git_cmd(archive_path, "pull")
            logger.info(f"ARCHIVE_PATH git pull output: {out_archive}")

        bot_dir = os.getcwd()
        _, out_bot = await self._run_git_cmd(bot_dir, "pull")
        logger.info(f"Bot directory git pull output: {out_bot}")

        logger.info("Bot restart initiated by owner.")
        await self.bot.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    @admin_group.command(name="hardwarerestart", aliases=["hwrestart"], hidden=True)
    @commands.is_owner()
    async def hardware_restart(self, ctx: commands.Context):
        logger.info("Admin hardware restart invoked by %s", ctx.author)
        await ctx.send("Initiating system reboot on host machine...")
        logger.info("Hardware reboot initiated by owner.")
        await self.bot.close()
        try:
            subprocess.run(["shutdown", "/r", "/f", "/t", "0"], check=True)
            logger.info("Hardware reboot command completed")
        except Exception as e:
            logger.error(f"Failed to restart hardware: {e}")


async def setup(bot):
    await bot.add_cog(AdminCog(bot))