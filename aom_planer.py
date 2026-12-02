import os
import asyncio
import logging

import discord
from discord.ext import commands

from aom_forms import AOMEventModal


logger = logging.getLogger(__name__)


class AOMStartView(discord.ui.View):

    def __init__(self, planer):
        super().__init__(timeout=None)
        self.planer = planer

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
        if interaction.channel_id not in self.planer.channel_ids:
            await interaction.response.send_message(
                "Dieser Kanal ist nicht für den AOM Planer freigegeben.",
                ephemeral=True
            )
            return

        await interaction.response.send_modal(
            AOMEventModal(self.planer.create_event)
        )


class AOMPlaner(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.start_lock = asyncio.Lock()

        self.channel_ids = {
            int(channel_id.strip())
            for channel_id in os.getenv(
                "AOM_CHANNEL_IDS", ""
            ).split(",")
            if channel_id.strip()
        }

        self.bot.add_view(AOMStartView(self))

    def create_start_embed(self):
        return discord.Embed(
            title="AOM Planer",
            description="Nächste Promillekonferenz terminieren.",
            color=discord.Color.dark_teal()
        )

    def is_start_message(self, message):
        if message.author.id != self.bot.user.id:
            return False

        return any(
            getattr(component, "custom_id", None)
            == "aom:create_event"
            for row in message.components
            for component in getattr(row, "children", [])
        )

    async def ensure_start_message(self, channel_id):
        channel = self.bot.get_channel(channel_id)

        if channel is None:
            channel = await self.bot.fetch_channel(channel_id)

        if not isinstance(channel, discord.TextChannel):
            logger.warning(
                "Kanal %s ist kein Textkanal.", channel_id
            )
            return

        async for message in channel.history(limit=None):
            if self.is_start_message(message):
                await message.edit(
                    embed=self.create_start_embed(),
                    view=AOMStartView(self)
                )

                logger.info(
                    "Startnachricht aktualisiert: %s",
                    channel.name
                )
                return

        await channel.send(
            embed=self.create_start_embed(),
            view=AOMStartView(self)
        )

        logger.info(
            "Startnachricht erstellt: %s",
            channel.name
        )

    async def create_event(self, interaction, event_data):
        await interaction.response.send_message(
            "Die Eingaben wurden erfolgreich geprüft. "
            "Die Veröffentlichung ist noch nicht implementiert.",
            ephemeral=True
        )

    @commands.Cog.listener()
    async def on_ready(self):
        async with self.start_lock:

            if not self.channel_ids:
                logger.warning(
                    "Keine AOM_CHANNEL_IDS konfiguriert."
                )
                return

            for channel_id in self.channel_ids:
                try:
                    await self.ensure_start_message(channel_id)

                except discord.HTTPException:
                    logger.exception(
                        "Fehler im Kanal %s", channel_id
                    )


async def setup(bot):
    await bot.add_cog(AOMPlaner(bot))
