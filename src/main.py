import asyncio
from pathlib import Path
import discord
from discord.ext import commands

import config
from logging_config import configure_logging
from services.variables_service import VariablesService

logger = configure_logging()

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix={config.PREFIX, "."}, intents=intents)


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if VariablesService.is_debug_enabled():
        content = message.content.strip()
        prefixes = {config.PREFIX, "."}
        can_disable_debug = any(
            content.lower().startswith(f"{prefix}admin set ")
            and content[len(prefix):].strip().lower() == "admin set debug=0"
            for prefix in prefixes
        )
        if not (can_disable_debug and await bot.is_owner(message.author)):
            return

    await bot.process_commands(message)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    logger.info("Logged in as %s (ID: %s)", bot.user, bot.user.id)

async def load_extensions():
    cogs_dir = Path(__file__).parent / "cogs"
    
    for file in cogs_dir.glob("*.py"):
        if not file.name.startswith("__"):
            module_name = f"cogs.{file.stem}"
            await bot.load_extension(module_name)
            print(f"Loaded extensions {module_name}")
            logger.info("Loaded extension: %s", module_name)

@bot.command()
@commands.is_owner()
async def sync(ctx: commands.Context):
    logger.info("Sync command invoked by %s for guild %s", ctx.author, ctx.guild)
    bot.tree.copy_global_to(guild=ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    logger.info("Synced %s slash commands for guild %s", len(synced), ctx.guild)
    await ctx.send(f"Synced {len(synced)} slash commands for this server.")

async def main():
    logger.info("Starting bot")
    async with bot:
        await load_extensions()
        await bot.start(config.TOKEN)

if __name__ == "__main__":
    asyncio.run(main())