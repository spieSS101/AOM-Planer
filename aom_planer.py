import os

import discord
from discord.ext import commands


class AOMStartView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Veranstaltung erstellen",
        emoji="📅",
        style=discord.ButtonStyle.primary,
        custom_id="aom:create_event"
    )
    async def create_event(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):
        await interaction.response.send_message(
            "Die Veranstaltungserstellung folgt in Kürze.",
            ephemeral=True
        )


class AOMPlaner(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

        self.channel_ids = {
            int(channel_id.strip())
            for channel_id in os.getenv(
                "AOM_CHANNEL_IDS", ""
            ).split(",")
            if channel_id.strip()
        }

        self.bot.add_view(AOMStartView())

    def create_start_embed(self):
        return discord.Embed(
            title="AOM Planer",
            description="Nächste Promillekonferenz terminieren.",
            color=discord.Color.dark_teal()
        )


async def setup(bot):
    await bot.add_cog(AOMPlaner(bot))
