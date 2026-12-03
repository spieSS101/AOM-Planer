import os
import asyncio
import logging
import uuid

import discord
from discord.ext import commands

from aom_forms import AOMEventModal
from aom_embeds import create_event_layout
from aom_votes import toggle_date_vote, toggle_wish_vote
from aom_wishes import open_wish_modal
from aom_cleanup import AOMCleanup

from aom_storage import (
    load_events,
    save_events,
    AOMStorageError
)

from aom_restore import (
    register_event_views,
    restore_events
)

from aom_location_edit import (
    create_location_message,
    register_location_views
)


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
    async def create_event(self, interaction, button):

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
        self.event_lock = asyncio.Lock()

        self.initialized = False

        self.channel_ids = {
            int(channel_id.strip())
            for channel_id in os.getenv(
                "AOM_CHANNEL_IDS", ""
            ).split(",")
            if channel_id.strip()
        }

        self.events = load_events()

        self.cleanup = AOMCleanup(self)

    async def cog_load(self):

        self.bot.add_view(
            AOMStartView(self)
        )

        register_event_views(self)
        register_location_views(self)

        self.cleanup.start()

    async def cog_unload(self):

        self.cleanup.stop()

    def save_events(self):

        save_events(self.events)

    def create_start_embed(self):

        return discord.Embed(
            title="AOM – Alcoholic Operations Management",
            description=(
                "Moin, ich bin Alkfred, dein persönlicher "
                "Freizeit- und Saufbeauftragter. "
                "Hier planen wir gemeinsame Aktivitäten aller Art."
            ),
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

            channel = await self.bot.fetch_channel(
                channel_id
            )

        if not isinstance(channel, discord.TextChannel):

            logger.warning(
                "Kanal %s ist kein Textkanal.",
                channel_id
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
            return False

        event_id = uuid.uuid4().hex

        event_data["event_id"] = event_id
        event_data["page"] = 0

        event_data["date_votes"] = {
            date: []
            for date in event_data["dates"]
        }

        event_data["wishes"] = {
            "alcohol": [],
            "food": [],
            "other": []
        }

        event_data["attendees"] = []

        event_data["location_pending"] = not bool(
            event_data.get("location_url")
        )

        event_data.pop(
            "location_message_id",
            None
        )

        location_message_failed = False

        async with self.event_lock:

            try:

                channel = self.bot.get_channel(
                    event_data["channel_id"]
                )

                if channel is None:

                    channel = await self.bot.fetch_channel(
                        event_data["channel_id"]
                    )

                if not isinstance(
                    channel, discord.TextChannel
                ):

                    await interaction.edit_original_response(
                        content="Der Veranstaltungskanal ist ungültig."
                    )
                    return False

                layout = create_event_layout(
                    self,
                    event_data
                )

                message = await channel.send(
                    view=layout,
                    allowed_mentions=discord.AllowedMentions.none()
                )

            except (discord.HTTPException, ValueError):

                logger.exception(
                    "Veranstaltung konnte nicht veröffentlicht werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht veröffentlicht "
                        "werden. Bitte versuche es erneut."
                    )
                )
                return False

            event_data["message_id"] = message.id

            self.events[event_id] = event_data

            try:

                self.save_events()

            except AOMStorageError:

                del self.events[event_id]

                try:

                    await message.delete()

                except discord.HTTPException:

                    logger.exception(
                        "Nicht gespeicherte Veranstaltungsnachricht "
                        "konnte nicht entfernt werden."
                    )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht dauerhaft "
                        "gespeichert werden."
                    )
                )
                return False

            if event_data["location_pending"]:

                try:

                    await create_location_message(
                        self,
                        event_data
                    )

                    logger.info(
                        "Zusätzliche Standortnachricht erstellt | Event: %s",
                        event_id
                    )

                except (
                    discord.HTTPException,
                    AOMStorageError,
                    ValueError
                ):

                    location_message_failed = True

                    logger.exception(
                        "Zusätzliche Standortnachricht "
                        "konnte nicht erstellt werden | Event: %s",
                        event_id
                    )

        logger.info(
            "Veranstaltung erstellt und gespeichert: %s | ID: %s",
            event_data["name"],
            event_id
        )

        if location_message_failed:

            try:

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung wurde erstellt, "
                        "aber die zusätzliche Standortanfrage "
                        "konnte nicht veröffentlicht werden."
                    )
                )

            except discord.HTTPException:

                logger.warning(
                    "Fehlermeldung konnte nicht angezeigt werden."
                )

            return True

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            logger.warning(
                "Temporäre Antwort konnte nicht entfernt werden."
            )

        return True

    async def toggle_date_vote(
        self,
        interaction,
        event_id,
        date
    ):

        await toggle_date_vote(
            self,
            interaction,
            event_id,
            date
        )

    async def toggle_wish_vote(
        self,
        interaction,
        event_id,
        category,
        wish_id
    ):

        await toggle_wish_vote(
            self,
            interaction,
            event_id,
            category,
            wish_id
        )

    async def open_wish_modal(
        self,
        interaction,
        event_id,
        category
    ):

        await open_wish_modal(
            self,
            interaction,
            event_id,
            category
        )

    async def change_event_page(
        self,
        interaction,
        event_id,
        page
    ):

        await interaction.response.defer()

        async with self.event_lock:

            event_data = self.events.get(event_id)

            if event_data is None:

                await interaction.followup.send(
                    "Diese Veranstaltung existiert nicht mehr.",
                    ephemeral=True
                )
                return

            if (
                interaction.channel_id != event_data["channel_id"]
                or interaction.message is None
                or interaction.message.id != event_data["message_id"]
            ):

                await interaction.followup.send(
                    "Diese Veranstaltung ist ungültig.",
                    ephemeral=True
                )
                return

            previous_page = event_data.get("page", 0)

            try:

                layout = create_event_layout(
                    self,
                    event_data,
                    page=page
                )

                event_data["page"] = layout.page

                self.save_events()

            except (AOMStorageError, ValueError):

                event_data["page"] = previous_page

                logger.exception(
                    "Veranstaltungsseite konnte nicht gespeichert werden."
                )

                await interaction.followup.send(
                    "Die Seite konnte nicht gewechselt werden.",
                    ephemeral=True
                )
                return

            try:

                await interaction.message.edit(
                    view=layout,
                    allowed_mentions=discord.AllowedMentions.none()
                )

            except (discord.HTTPException, ValueError):

                event_data["page"] = previous_page

                try:

                    self.save_events()

                except AOMStorageError:

                    logger.exception(
                        "Vorherige Seite konnte nicht gespeichert werden."
                    )

                logger.exception(
                    "Veranstaltungsseite konnte nicht gewechselt werden."
                )

                await interaction.followup.send(
                    "Die Seite konnte nicht gewechselt werden.",
                    ephemeral=True
                )

    @commands.Cog.listener()
    async def on_ready(self):

        async with self.start_lock:

            if self.initialized:
                return

            if not self.channel_ids:

                logger.warning(
                    "Keine AOM_CHANNEL_IDS konfiguriert."
                )
                return

            try:

                await restore_events(self)

            except AOMStorageError:

                logger.exception(
                    "Wiederherstellung der Veranstaltungen fehlgeschlagen."
                )
                return

            all_channels_ready = True

            for channel_id in self.channel_ids:

                try:

                    await self.ensure_start_message(channel_id)

                except discord.HTTPException:

                    all_channels_ready = False

                    logger.exception(
                        "Fehler im Kanal %s",
                        channel_id
                    )

            self.initialized = all_channels_ready

            if self.initialized:

                logger.info(
                    "AOM Planer vollständig initialisiert."
                )

                await self.cleanup.cleanup_expired_events()


async def setup(bot):

    await bot.add_cog(
        AOMPlaner(bot)
    )
