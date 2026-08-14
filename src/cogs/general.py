import discord
from discord.ext import commands

class General(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print("General cog loaded successfully.")

    @commands.command(name="ping", help="Check the bot latency")
    async def ping(self, ctx: commands.Context):
        latency = round(self.bot.latency * 1000)
        await ctx.send(f"Pong! Latency: {latency}ms")

    @commands.command(name="say", help="Make the bot say something (Owner only)", hidden=True)
    @commands.is_owner()
    async def say(self, ctx: commands.Context, *, message: str):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass
        await ctx.send(message)

    @say.error
    async def say_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.NotOwner):
            owner_id = self.bot.owner_id or (await self.bot.application_info()).owner.id
            owner = self.bot.get_user(owner_id) or (await self.bot.fetch_user(owner_id))
            
            await ctx.send(
                f"Only my papa {owner.mention} can use this command :3", 
                allowed_mentions=discord.AllowedMentions(users=False),
                delete_after=5
            )

async def setup(bot):
    await bot.add_cog(General(bot))
