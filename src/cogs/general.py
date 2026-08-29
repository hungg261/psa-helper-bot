import re
import subprocess
import logging

import discord
from discord.ext import commands

from services.general_service import get_server_info, get_python_info, get_gcc_info, get_latex_info

logger = logging.getLogger("psa_helper_bot")

class General(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print("General cog loaded successfully.")
        logger.info("General cog loaded successfully")

    @commands.command(name="ping", help="Check the bot latency")
    async def ping(self, ctx: commands.Context):
        logger.info("Ping command invoked by %s", ctx.author)
        latency = round(self.bot.latency * 1000)
        await ctx.send(f"Pong! Latency: {latency}ms")

    @commands.command(name="info", help="Show system interaction menu")
    async def info(self, ctx: commands.Context):
        logger.info("Info command invoked by %s", ctx.author)
        btn_py = discord.ui.Button(
            label="Python Version",
            style=discord.ButtonStyle.primary,
            custom_id="btn_py_version"
        )
        
        btn_gcc = discord.ui.Button(
            label="GCC Version",
            style=discord.ButtonStyle.primary,
            custom_id="btn_gcc_version"
        )

        btn_latex = discord.ui.Button(
            label="LaTeX Version",
            style=discord.ButtonStyle.primary,
            custom_id="btn_latex_info"
        )
        
        btn_host = discord.ui.Button(
            label="Host Info",
            style=discord.ButtonStyle.secondary,
            custom_id="btn_host_info"
        )

        btn_net = discord.ui.Button(
            label="Network Info",
            style=discord.ButtonStyle.success,
            custom_id="btn_net_info"
        )

        async def button_callback(interaction: discord.Interaction):
            custom_id = interaction.data["custom_id"]
            logger.info("Info button %s invoked by %s", custom_id, interaction.user)
            if custom_id == "btn_py_version":
                info_text = get_python_info()
                await interaction.response.send_message(info_text, ephemeral=True)

            elif custom_id == "btn_gcc_version":
                info_text = get_gcc_info()
                await interaction.response.send_message(info_text, ephemeral=True)

            elif custom_id == "btn_latex_info":
                latex_text = get_latex_info()
                await interaction.response.send_message(latex_text, ephemeral=True)
                    
            elif custom_id == "btn_host_info":
                info_text = get_server_info()
                await interaction.response.send_message(info_text, ephemeral=True)

            elif custom_id == "btn_net_info":
                try:
                    command = ["ping", "8.8.8.8", "-n", "1"]
                    logger.info("Running network diagnostic: %s", " ".join(command))
                    ping_output = subprocess.check_output(command, text=True, stderr=subprocess.STDOUT)
                    logger.info("Network diagnostic output:\n%s", ping_output.strip())
                    ping_match = re.search(r"Average = (\d+)ms", ping_output)
                    net_ping = f"{ping_match.group(1)}ms" if ping_match else "Unknown"
                    
                    api_latency = round(self.bot.latency * 1000)
                    
                    net_text = (
                        f"**NETWORK INFO**\n"
                        f"* Discord API Latency: {api_latency}ms\n"
                        f"* WAN Target Latency (8.8.8.8): {net_ping}"
                    )
                    await interaction.response.send_message(net_text, ephemeral=True)
                except Exception:
                    logger.exception("Network diagnostic failed")
                    await interaction.response.send_message("Failed to retrieve network statistics.", ephemeral=True)

        btn_py.callback = button_callback
        btn_gcc.callback = button_callback
        btn_latex.callback = button_callback
        btn_host.callback = button_callback
        btn_net.callback = button_callback

        view = discord.ui.View(timeout=60)
        view.add_item(btn_py)
        view.add_item(btn_gcc)
        view.add_item(btn_latex)
        view.add_item(btn_host)
        view.add_item(btn_net)

        await ctx.send("Made by `hungg261` :heart:\nSelect an option below to view system details:", view=view)

    
    @commands.command(name="say", help="Make the bot say something (Owner only)", hidden=True)
    @commands.is_owner()
    async def say(self, ctx: commands.Context, *, message: str):
        logger.info("Say command invoked by %s", ctx.author)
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
