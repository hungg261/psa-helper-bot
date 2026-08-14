import asyncio
from pathlib import Path
import discord
from discord.ext import commands

import config

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix=config.PREFIX, intents=intents)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("-" * 50)

async def load_extensions():
    cogs_dir = Path(__file__).parent / "cogs"
    
    for file in cogs_dir.glob("*.py"):
        if not file.name.startswith("__"):
            module_name = f"cogs.{file.stem}"
            await bot.load_extension(module_name)
            print(f"Loaded extension: {module_name}")

@bot.command()
@commands.is_owner()
async def sync(ctx: commands.Context):
    bot.tree.copy_global_to(guild=ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    
    await ctx.send(f"Synced {len(synced)} slash commands for this server.")

async def main():
    async with bot:
        await load_extensions()
        await bot.start(config.TOKEN)

if __name__ == "__main__":
    asyncio.run(main())