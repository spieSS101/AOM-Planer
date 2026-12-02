import os
import asyncio
import logging
import uuid

import discord
from discord.ext import commands

from aom_forms import AOMEventModal
from aom_embeds import create_event_embed
from aom_votes import open_date_vote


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


class AOMEventView(discord.ui.View):

    def __init__(self, planer, event_id):
        super().__init__(timeout=None)

        self.planer = planer
        self.event_id = event_id

        date_button = discord.ui.Button(
            label="Termin abstimmen",
            emoji="📅",
            style=discord.ButtonStyle.primary,
            custom_id=f"aom:date_vote:{event_id}",
            row=0
        )

        date_button.callback = self.date_vote

        self.add_item(date_button)

    async def date_vote(self, interaction):
        await open_date_vote(
            self.planer,
            interaction,
            self.event_id
        )


class AOMPlaner(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

        self.start_lock = asyncio.Lock()
        self.event_lock = asyncio.Lock()

        self.events = {}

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

        if not interaction.response.is_done():
            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

        if (
            interaction.channel_id not in self.channel_ids
            or interaction.channel_id != event_data["channel_id"]
            or interaction.user.id != event_data["creator_id"]
        ):
            await interaction.edit_original_response(
                content="Diese Veranstaltung kann hier nicht erstellt werden."
            )
            return

        event_id = uuid.uuid4().hex

        event_data["event_id"] = event_id

        event_data["date_votes"] = {
            date: []
            for date in event_data["dates"]
        }

        event_data["wishes"] = {
            "alcohol": [],
            "food": [],
            "other": []
        }

        async with self.event_lock:

            try:
                channel = self.bot.get_channel(
                    event_data["channel_id"]
                )

                if channel is None:
                    channel = await self.bot.fetch_channel(
                        event_data["channel_id"]
                    )

                if not isinstance(channel, discord.TextChannel):
                    await interaction.edit_original_response(
                        content="Der Veranstaltungskanal ist ungültig."
                    )
                    return

                embed = create_event_embed(event_data)

                message = await channel.send(
                    embed=embed,
                    view=AOMEventView(self, event_id),
                    allowed_mentions=discord.AllowedMentions.none()
                )

            except discord.HTTPException:
                logger.exception(
                    "Veranstaltung konnte nicht veröffentlicht werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht veröffentlicht "
                        "werden. Bitte versuche es erneut."
                    )
                )
                return

            event_data["message_id"] = message.id

            self.events[event_id] = event_data

        logger.info(
            "Veranstaltung erstellt: %s | Kanal: %s | ID: %s",
            event_data["name"],
            channel.name,
            event_id
        )

        await interaction.edit_original_response(
            content=(
                "✅ Deine Veranstaltung wurde erfolgreich erstellt.\n\n"
                f"[Zur Veranstaltung]({message.jump_url})"
            )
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
