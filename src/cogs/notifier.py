import discord
import logging
from discord.ext import commands

logger = logging.getLogger("psa_helper_bot")

class Notifier(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="announce", help="Send a system announcement embed")
    @commands.is_owner()
    async def send_notice(self, ctx: commands.Context, *, content: str):
        logger.info("Announcement command invoked by %s: %s", ctx.author, content)
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        embed = discord.Embed(
            title=":mega: SYSTEM ANNOUNCEMENT",
            description=content,
            color=discord.Color.blue()
        )
        embed.set_footer(
            text=f"Sent by {ctx.author.display_name}", 
            icon_url=ctx.author.display_avatar.url
        )
        embed.timestamp = discord.utils.utcnow()

        await ctx.send(embed=embed)

    @send_notice.error
    async def send_notice_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.NotOwner):
            pass

async def setup(bot):
    await bot.add_cog(Notifier(bot))