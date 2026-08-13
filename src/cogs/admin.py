import os
import sys
import asyncio
import logging
import subprocess
from discord.ext import commands

logger = logging.getLogger(__name__)


class AdminCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _run_git_cmd(self, cwd: str, *args: str):
        if not cwd or not os.path.exists(cwd):
            return -1, f"Path invalid or does not exist: {cwd}"
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                *args,
                cwd=cwd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            output = stdout.decode('utf-8', errors='ignore').strip() or stderr.decode('utf-8', errors='ignore').strip()
            return proc.returncode, output
        except Exception as e:
            return -1, str(e)

    @commands.group(name="admin", hidden=True, invoke_without_command=True)
    @commands.is_owner()
    async def admin_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.send(":warning: Invalid admin subcommand. Available options: shutdown, restart, hardwarerestart, update, clean.")

    @admin_group.command(name="shutdown", hidden=True)
    @commands.is_owner()
    async def shutdown(self, ctx: commands.Context):
        await ctx.send(":wave: Shutting down the bot...")
        logger.info("Bot shutdown initiated by owner.")
        await self.bot.close()

    @admin_group.command(name="update", hidden=True)
    @commands.is_owner()
    async def update(self, ctx: commands.Context):
        archive_path = os.getenv("ARCHIVE_PATH")
        code, out = await self._run_git_cmd(archive_path, "pull")
        msg = out[:1900] if out else "No output"
        await ctx.send(f":arrows_counterclockwise: **Pull ARCHIVE_PATH:**\n```\n{msg}\n```")

    @admin_group.command(name="clean", hidden=True)
    @commands.is_owner()
    async def clean(self, ctx: commands.Context):
        archive_path = os.getenv("ARCHIVE_PATH")
        code, out = await self._run_git_cmd(archive_path, "clean", "-dfX")
        msg = out[:1900] if out else "No output / already clean"
        await ctx.send(f":broom: **Clean ARCHIVE_PATH:**\n```\n{msg}\n```")

    @admin_group.command(name="restart", hidden=True)
    @commands.is_owner()
    async def restart(self, ctx: commands.Context):
        await ctx.send(":arrows_counterclockwise: Pulling updates, then restarting...")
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
        await ctx.send(":desktop: Initiating system reboot on host machine...")
        logger.info("Hardware reboot initiated by owner.")
        await self.bot.close()
        try:
            subprocess.run(["shutdown", "/r", "/f", "/t", "0"], check=True)
        except Exception as e:
            logger.error(f"Failed to restart hardware: {e}")


async def setup(bot):
    await bot.add_cog(AdminCog(bot))