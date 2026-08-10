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

    @commands.group(name="admin", hidden=True, invoke_without_command=True)
    @commands.is_owner()
    async def admin_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.send("Invalid admin subcommand. Available options: shutdown, restart, hardwarerestart.")

    @admin_group.command(name="shutdown", hidden=True)
    @commands.is_owner()
    async def shutdown(self, ctx: commands.Context):
        await ctx.send("Shutting down the bot...")
        logger.info("Bot shutdown initiated by owner.")
        await self.bot.close()

    @admin_group.command(name="restart", hidden=True)
    @commands.is_owner()
    async def restart(self, ctx: commands.Context):
        await ctx.send("Restarting the bot...")
        logger.info("Bot restart initiated by owner.")
        await self.bot.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    @admin_group.command(name="hardwarerestart", aliases=["hwrestart"], hidden=True)
    @commands.is_owner()
    async def hardware_restart(self, ctx: commands.Context):
        await ctx.send("Initiating system reboot on host machine...")
        logger.info("Hardware reboot initiated by owner.")
        await self.bot.close()
        try:
            subprocess.run(["shutdown", "/r", "/f", "/t", "0"], check=True)
        except Exception as e:
            logger.error(f"Failed to restart hardware: {e}")


async def setup(bot):
    await bot.add_cog(AdminCog(bot))