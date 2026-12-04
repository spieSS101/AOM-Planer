
import logging
import time

import discord
from discord.ext import commands, tasks

from aom_permissions import can_access_event
from aom_storage import AOMStorageError
from aom_threads import get_event_chat, is_managed_event


logger = logging.getLogger(__name__)

OPEN = "location_prompt_open"
MESSAGE = "location_prompt_message_id"
DUE = "location_prompt_due_at"
NOTIFIED = "location_prompt_notified"

REFRESH_SECONDS = 180


# ============================================================
# BERECHTIGUNGEN UND VALIDIERUNG
# ============================================================

def is_location_prompt_context(
    planer,
    interaction,
    event_data,
    parent_view
):

    if event_data is None or parent_view is None:
        return False

    event_id = event_data.get("event_id")

    return (
        is_managed_event(event_data)
        and event_data.get("status") == "active"
        and event_data.get(OPEN) is True
        and not event_data.get("location_url")
        and (
            event_data.get("delete_request") or {}
        ).get("status") != "processing"
        and planer.events.get(event_id) is event_data
        and planer.location_prompts.get(event_id) is parent_view
        and not parent_view.completed
        and not parent_view.is_finished()
        and parent_view.event_id == event_id
        and interaction.guild_id == event_data.get("guild_id")
        and interaction.channel_id == event_data.get("chat_channel_id")
        and interaction.user.id == event_data.get("creator_id")
        and can_access_event(interaction.user, event_data)
    )


def is_prompt_message(planer, message, event_id):

    expected = f"aom:location-prompt:add:{event_id}"

    return (
        planer.bot.user is not None
        and message.author.id == planer.bot.user.id
        and any(
            getattr(child, "custom_id", None) == expected
            for row in message.components
            for child in getattr(row, "children", [])
        )
    )


# ============================================================
# STANDORTNACHRICHT ABRUFEN UND LÖSCHEN
# ============================================================

async def fetch_prompt_message(planer, event_data, channel):

    message_id = event_data.get(MESSAGE)

    if not message_id:
        return None

    try:

        message = await channel.fetch_message(message_id)

    except discord.NotFound:

        return None

    if not is_prompt_message(
        planer,
        message,
        event_data["event_id"]
    ):

        raise ValueError(
            "Standortabfrage konnte nicht eindeutig "
            "zugeordnet werden."
        )

    return message


async def remove_prompt_message(
    planer,
    event_data,
    channel=None
):

    if not event_data.get(MESSAGE):
        return

    if channel is None:

        channel = await get_event_chat(
            planer,
            event_data
        )

    if channel is not None:

        message = await fetch_prompt_message(
            planer,
            event_data,
            channel
        )

        if message is not None:

            try:

                await message.delete()

            except discord.NotFound:

                pass

    event_data.pop(MESSAGE, None)

    planer.save_events()


# ============================================================
# STANDORTABFRAGE UND BUTTONS
# ============================================================

class AOMEventLocationView(discord.ui.View):

    def __init__(self, planer, event_data):

        super().__init__(timeout=None)

        self.planer = planer
        self.event_id = event_data["event_id"]
        self.creator_id = event_data["creator_id"]
        self.channel_id = event_data["chat_channel_id"]

        self.completed = False

        self.add_location.custom_id = (
            f"aom:location-prompt:add:{self.event_id}"
        )

        self.skip_location.custom_id = (
            f"aom:location-prompt:skip:{self.event_id}"
        )

    def valid_button(self, interaction):

        event_data = self.planer.events.get(
            self.event_id
        )

        return (
            is_location_prompt_context(
                self.planer,
                interaction,
                event_data,
                self
            )
            and interaction.message is not None
            and interaction.message.id == event_data.get(MESSAGE)
        )

    async def interaction_check(self, interaction):

        if self.valid_button(interaction):

            return True

        await interaction.response.send_message(
            "Nur der Veranstaltungsersteller kann "
            "diese Standortabfrage bedienen, "
            "sofern sie noch aktiv ist.",
            ephemeral=True
        )

        return False

    # ========================================================
    # STANDORTABFRAGE DAUERHAFT BEENDEN
    # ========================================================

    async def finish(self):

        event_data = self.planer.events.get(
            self.event_id
        )

        if event_data is not None:

            previous = event_data.get(OPEN)

            event_data[OPEN] = False

            try:

                self.planer.save_events()

            except AOMStorageError:

                event_data[OPEN] = previous

                raise

        self.completed = True

        self.stop()

        if self.planer.location_prompts.get(
            self.event_id
        ) is self:

            self.planer.location_prompts.pop(
                self.event_id,
                None
            )

        if event_data is not None:

            try:

                await remove_prompt_message(
                    self.planer,
                    event_data
                )

            except (
                discord.HTTPException,
                AOMStorageError,
                ValueError
            ):

                logger.exception(
                    "Standortabfrage wird erneut "
                    "bereinigt | %s",
                    self.event_id
                )

    # ========================================================
    # LINK HINZUFÜGEN
    # ========================================================

    @discord.ui.button(
        label="Link hinzufügen",
        emoji="📍",
        style=discord.ButtonStyle.primary
    )
    async def add_location(self, interaction, button):

        from aom_location_edit import (
            open_location_prompt_modal
        )

        await open_location_prompt_modal(
            self.planer,
            interaction,
            self.event_id,
            self
        )

    # ========================================================
    # SPÄTER HINZUFÜGEN
    # ========================================================

    @discord.ui.button(
        label="Später hinzufügen",
        style=discord.ButtonStyle.secondary
    )
    async def skip_location(self, interaction, button):

        await interaction.response.defer()

        async with self.planer.event_lock:

            if not self.valid_button(interaction):

                return

            try:

                await self.finish()

            except AOMStorageError:

                await interaction.followup.send(
                    "Die Standortabfrage konnte nicht "
                    "gespeichert werden.",
                    ephemeral=True
                )


# ============================================================
# BUTTONS ERSTELLEN ODER WIEDERVERWENDEN
# ============================================================

def get_prompt_view(planer, event_data):

    event_id = event_data["event_id"]

    view = planer.location_prompts.get(event_id)

    if view is None or view.is_finished():

        view = AOMEventLocationView(
            planer,
            event_data
        )

        planer.location_prompts[event_id] = view

    return view


# ============================================================
# STANDORTABFRAGE IM VERANSTALTUNGS-TC SENDEN
# ============================================================

async def send_prompt(
    planer,
    event_data,
    channel,
    view
):

    first = not event_data.get(
        NOTIFIED,
        False
    )

    creator_id = event_data["creator_id"]

    message = await channel.send(
        content=(
            f"<@{creator_id}>\n"
            "**📍 Möchtest du einen Standortlink hinzufügen?**"
            "\n\n"
            "Füge einen Link von **Google Maps** oder "
            "**Apple Karten** ein. Es wird automatisch "
            "ein Link für beide Kartendienste erstellt."
            "\n\n"
            "Alternativ kannst du den Standortlink "
            "auch nachträglich hinzufügen."
            "\n\n"
            "-# Nur der Veranstaltungsersteller kann "
            "diese Abfrage bedienen."
        ),
        view=view,
        silent=not first,
        allowed_mentions=discord.AllowedMentions(
            everyone=False,
            roles=False,
            replied_user=False,
            users=[
                discord.Object(id=creator_id)
            ] if first else False
        )
    )

    event_data[MESSAGE] = message.id

    event_data[NOTIFIED] = True

    event_data.pop(DUE, None)

    planer.save_events()


# ============================================================
# ERSTMALIGE STANDORTABFRAGE
# ============================================================

async def show_location_prompt(
    planer,
    interaction,
    event_id
):

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if (
            event_data is None
            or not is_managed_event(event_data)
            or event_data.get("status") != "active"
            or event_data.get("creator_id") != interaction.user.id
            or event_data.get("location_url")
        ):

            return False

        event_data[OPEN] = True

        planer.save_events()

        try:

            channel = await get_event_chat(
                planer,
                event_data
            )

            if channel is None:

                return False

            view = get_prompt_view(
                planer,
                event_data
            )

            if not event_data.get(MESSAGE):

                await send_prompt(
                    planer,
                    event_data,
                    channel,
                    view
                )

        except (
            discord.HTTPException,
            AOMStorageError,
            ValueError
        ):

            logger.exception(
                "Standortabfrage konnte nicht "
                "gesendet werden | %s",
                event_id
            )

            return False

    try:

        await interaction.delete_original_response()

    except discord.NotFound:

        pass

    except discord.HTTPException:

        logger.warning(
            "Temporäre Formularantwort konnte "
            "nicht entfernt werden."
        )

    return True


# ============================================================
# AUTOMATISCHE AKTUALISIERUNG DER STANDORTABFRAGE
# ============================================================

class AOMLocationPrompts(commands.Cog):

    def __init__(self, bot):

        self.bot = bot

        self.retry_after = {}

    async def cog_load(self):

        self.refresh_prompts.start()

    def cog_unload(self):

        self.refresh_prompts.cancel()

    # ========================================================
    # CHATNACHRICHTEN ERKENNEN
    # ========================================================

    @commands.Cog.listener()
    async def on_message(self, message):

        if (
            message.guild is None
            or message.author.bot
            or message.is_system()
        ):

            return

        if not isinstance(
            message.channel,
            discord.TextChannel
        ):

            return

        planer = self.bot.get_cog("AOMPlaner")

        if planer is None or not planer.initialized:

            return

        async with planer.event_lock:

            for event_data in planer.events.values():

                if (
                    event_data.get(OPEN) is True
                    and not event_data.get("location_url")
                    and event_data.get("status") == "active"
                    and event_data.get("guild_id") == message.guild.id
                    and event_data.get("chat_channel_id") == message.channel.id
                    and message.id > (event_data.get(MESSAGE) or 0)
                ):

                    # Jede neue Chatnachricht setzt
                    # den 3-Minuten-Timer zurück.

                    event_data[DUE] = (
                        time.time() + REFRESH_SECONDS
                    )

                    try:

                        planer.save_events()

                    except AOMStorageError:

                        logger.exception(
                            "Standort-Timer konnte nicht "
                            "gespeichert werden."
                        )

                    break

    # ========================================================
    # ABGELAUFENE TIMER ÜBERPRÜFEN
    # ========================================================

    @tasks.loop(seconds=5)
    async def refresh_prompts(self):

        planer = self.bot.get_cog("AOMPlaner")

        if (
            planer is None
            or not planer.initialized
            or not self.bot.is_ready()
        ):

            return

        async with planer.event_lock:

            for event_id, event_data in list(
                planer.events.items()
            ):

                if (
                    not is_managed_event(event_data)
                    or event_data.get("status") != "active"
                ):

                    continue

                if time.time() < self.retry_after.get(
                    event_id,
                    0
                ):

                    continue

                try:

                    await self.refresh_event(
                        planer,
                        event_id,
                        event_data
                    )

                    self.retry_after.pop(
                        event_id,
                        None
                    )

                except (
                    discord.HTTPException,
                    AOMStorageError,
                    ValueError
                ):

                    self.retry_after[event_id] = (
                        time.time() + 60
                    )

                    logger.exception(
                        "Standortabfrage konnte nicht "
                        "aktualisiert werden | %s",
                        event_id
                    )

            for event_id in list(self.retry_after):

                if event_id not in planer.events:

                    self.retry_after.pop(
                        event_id,
                        None
                    )

    # ========================================================
    # EINZELNE VERANSTALTUNG AKTUALISIEREN
    # ========================================================

    async def refresh_event(
        self,
        planer,
        event_id,
        event_data
    ):

        # Geschlossene Standortabfragen bereinigen.

        if (
            not event_data.get(OPEN)
            or event_data.get("location_url")
        ):

            view = planer.location_prompts.get(
                event_id
            )

            if isinstance(view, AOMEventLocationView):

                await view.finish()

            elif event_data.get(OPEN):

                event_data[OPEN] = False

                planer.save_events()

            if event_data.get(MESSAGE):

                await remove_prompt_message(
                    planer,
                    event_data
                )

            return

        if (
            event_data.get("delete_request") or {}
        ).get("status") == "processing":

            return

        view = planer.location_prompts.get(
            event_id
        )

        due = event_data.get(DUE)

        refresh = (
            due is not None
            and time.time() >= due
        )

        # Ohne Chataktivität erfolgt keine erneute
        # Veröffentlichung und keine Discord-Abfrage.

        if (
            view is not None
            and not view.is_finished()
            and event_data.get(MESSAGE)
            and not refresh
        ):

            return

        channel = await get_event_chat(
            planer,
            event_data
        )

        if channel is None:

            return

        # Persistente Buttons nach einem Neustart
        # wieder mit der vorhandenen Nachricht verbinden.

        if view is None or view.is_finished():

            view = get_prompt_view(
                planer,
                event_data
            )

            message = await fetch_prompt_message(
                planer,
                event_data,
                channel
            )

            if message is not None and not refresh:

                self.bot.add_view(
                    view,
                    message_id=message.id
                )

                return

            if message is None:

                event_data.pop(
                    MESSAGE,
                    None
                )

        # Alte Nachricht nach drei Minuten Ruhe löschen.

        if refresh:

            await remove_prompt_message(
                planer,
                event_data,
                channel
            )

        # Standortabfrage lautlos ganz unten veröffentlichen.

        await send_prompt(
            planer,
            event_data,
            channel,
            view
        )


# ============================================================
# EXTENSION LADEN
# ============================================================

async def setup(bot):

    await bot.add_cog(
        AOMLocationPrompts(bot)
    )
