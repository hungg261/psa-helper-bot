import json
import math
from pathlib import Path
import discord
from discord.ext import commands

class ProgressBar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.data_dir = Path(__file__).resolve().parent.parent / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "progress_bars.json"
        self.bars = self._load_data()

    def _load_data(self):
        if not self.db_path.exists():
            return {}
        try:
            with open(self.db_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            return {}

    def _save_data(self):
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(self.bars, f, indent=4)

    def _get_dynamic_color(self, percentage: int) -> discord.Color:
        if percentage == 0:
            return discord.Color.from_rgb(128, 128, 128)
        elif percentage < 35:
            return discord.Color.from_rgb(231, 76, 60)
        elif percentage < 70:
            return discord.Color.from_rgb(241, 196, 15)
        elif percentage < 100:
            return discord.Color.from_rgb(52, 152, 219)
        else:
            return discord.Color.from_rgb(46, 204, 113)

    def _render_bar(self, percentage: int, length: int = 12) -> str:
        filled_length = math.floor(length * percentage / 100)
        empty_length = length - filled_length
        fill_char = "█"
        empty_char = "░"
        
        status_symbol = ":white_check_mark:" if percentage == 100 else ":gear:"
        bar_string = fill_char * filled_length + empty_char * empty_length
        return f"`[{bar_string}]` **{percentage}%** {status_symbol}"

    def _create_embed(self, name: str, percentage: int, log_message: str = None) -> discord.Embed:
        embed = discord.Embed(
            title=f"Project Tracker: {name}",
            color=self._get_dynamic_color(percentage)
        )
        embed.add_field(
            name="Progress Status",
            value=self._render_bar(percentage),
            inline=False
        )
        if log_message:
            embed.add_field(
                name="Latest Activity Log",
                value=f"```text\n> {log_message}\n```",
                inline=False
            )
        embed.set_footer(text=f"Tracker ID: {name.lower()}")
        embed.timestamp = discord.utils.utcnow()
        return embed

    @commands.command(name="pcreate")
    @commands.is_owner()
    async def create_bar(self, ctx: commands.Context, name: str, percentage: int = 0, *, log: str = "Project initialized."):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        name_key = name.lower()
        if name_key in self.bars:
            return

        percentage = max(0, min(100, percentage))
        embed = self._create_embed(name, percentage, log)
        msg = await ctx.send(embed=embed)

        self.bars[name_key] = {
            "display_name": name,
            "channel_id": ctx.channel.id,
            "message_id": msg.id,
            "percentage": percentage,
            "last_log": log
        }
        self._save_data()

    @commands.command(name="pedit")
    @commands.is_owner()
    async def edit_bar(self, ctx: commands.Context, name: str, percentage: int, *, log: str = None):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        name_key = name.lower()
        if name_key not in self.bars:
            return

        percentage = max(0, min(100, percentage))
        bar_data = self.bars[name_key]
        
        if log is None:
            log = bar_data.get("last_log", "Progress updated.")

        channel = self.bot.get_channel(bar_data["channel_id"])
        if not channel:
            return

        try:
            msg = await channel.fetch_message(bar_data["message_id"])
        except discord.NotFound:
            return

        embed = self._create_embed(bar_data["display_name"], percentage, log)
        await msg.edit(embed=embed)

        self.bars[name_key]["percentage"] = percentage
        self.bars[name_key]["last_log"] = log
        self._save_data()

    @commands.command(name="pdelete")
    @commands.is_owner()
    async def delete_bar(self, ctx: commands.Context, name: str):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        name_key = name.lower()
        if name_key not in self.bars:
            return

        bar_data = self.bars.pop(name_key)
        self._save_data()

        channel = self.bot.get_channel(bar_data["channel_id"])
        if channel:
            try:
                msg = await channel.fetch_message(bar_data["message_id"])
                await msg.delete()
            except discord.NotFound:
                pass

    async def cog_command_error(self, ctx: commands.Context, error: Exception):
        if isinstance(error, commands.NotOwner):
            pass

async def setup(bot):
    await bot.add_cog(ProgressBar(bot))