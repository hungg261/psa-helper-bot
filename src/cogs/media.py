import discord
from discord.ext import commands

class Media(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="youtube", help="Share a YouTube solution video link")
    @commands.is_owner()
    async def share_youtube(self, ctx: commands.Context, url: str, *, title_description: str):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        content = f":video_camera: **{title_description}**\n{url}"
        await ctx.send(content)

    @share_youtube.error
    async def share_youtube_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.NotOwner):
            pass

async def setup(bot):
    await bot.add_cog(Media(bot))