
import asyncio
import logging
import uuid

from datetime import datetime, timezone

import discord
from discord.ext import commands

from aom_forms import (
    open_event_creation,
    show_location_prompt
)

from aom_embeds import (
    create_event_layout,
    WISH_CATEGORIES
)

from aom_votes import (
    toggle_date_vote,
    toggle_wish_vote
)

from aom_wishes import open_wish_modal

from aom_cleanup import (
    AOMCleanup,
    get_expiration_date
)

from aom_permissions import (
    STARTING_POINT_ID,
    EVENT_CATEGORY_ID,
    LEGACY_CHANNEL_IDS,
    AUDIENCE_ROLES,
    can_create_event
)

from aom_threads import (
    is_managed_event,
    prepare_event_space,
    get_event_chat,
    get_event_thread,
    delete_event_space
)

from aom_delete_requests import (
    register_delete_request_views
)

from aom_storage import (
    load_events,
    save_events,
    AOMStorageError
)

from aom_restore import (
    register_event_views,
    restore_events
)


logger = logging.getLogger(__name__)


# ============================================================
# PERMANENTER STARTBUTTON
# ============================================================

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
        interaction,
        button
    ):

        await open_event_creation(
            self.planer,
            interaction
        )


# ============================================================
# ZENTRALE BOT-LOGIK
# ============================================================

class AOMPlaner(commands.Cog):

    def __init__(self, bot):

        self.bot = bot

        self.start_lock = asyncio.Lock()

        self.event_lock = asyncio.Lock()

        self.initialized = False

        self.starting_point_id = STARTING_POINT_ID

        self.category_id = EVENT_CATEGORY_ID

        self.audience_roles = dict(
            AUDIENCE_ROLES
        )

        self.events = load_events()

        self.location_prompts = {}

        self.cleanup = AOMCleanup(self)

    # ========================================================
    # FREIGEGEBENE PLANUNGSKANÄLE
    # ========================================================

    @property
    def channel_ids(self):

        # Alte Planungskanäle bleiben für bestehende
        # Veranstaltungen weiterhin freigegeben.

        channels = set(
            LEGACY_CHANNEL_IDS
        )

        # Neue Planungsthreads werden dynamisch
        # aus den gespeicherten Veranstaltungen ermittelt.

        for event in self.events.values():

            if not is_managed_event(event):

                continue

            if event.get("status") != "active":

                continue

            thread_id = event.get(
                "thread_id"
            )

            if (
                thread_id
                and event.get("channel_id") == thread_id
                and event.get("message_id")
                and thread_id not in LEGACY_CHANNEL_IDS
            ):

                channels.add(thread_id)

        return channels

    @property
    def event_chat_ids(self):

        return {
            event["chat_channel_id"]
            for event in self.events.values()
            if (
                is_managed_event(event)
                and event.get("chat_channel_id")
                and event["chat_channel_id"]
                not in LEGACY_CHANNEL_IDS
            )
        }

    # ========================================================
    # COG INITIALISIEREN
    # ========================================================

    async def cog_load(self):

        self.bot.add_view(
            AOMStartView(self)
        )

        register_event_views(self)

        register_delete_request_views(self)

        self.cleanup.start()

    async def cog_unload(self):

        self.cleanup.stop()

    def save_events(self):

        save_events(self.events)

    # ========================================================
    # THREAD-SYSTEMNACHRICHTEN ENTFERNEN
    # ========================================================

    async def remove_thread_system_message(
        self,
        message
    ):

        if self.bot.user is None:

            return

        if message.guild is None:

            return

        allowed_channels = (
            set(LEGACY_CHANNEL_IDS)
            | self.event_chat_ids
        )

        if message.channel.id not in allowed_channels:

            return

        if message.author.id != self.bot.user.id:

            return

        if message.type != discord.MessageType.thread_created:

            return

        try:

            await message.delete()

            logger.info(
                "Thread-Systemnachricht entfernt | "
                "Kanal: %s | Nachricht: %s",
                message.channel.id,
                message.id
            )

        except discord.NotFound:

            pass

        except discord.HTTPException:

            logger.exception(
                "Thread-Systemnachricht konnte "
                "nicht entfernt werden | Nachricht: %s",
                message.id
            )

    @commands.Cog.listener()
    async def on_message(self, message):

        await self.remove_thread_system_message(
            message
        )

    # ========================================================
    # DISCORD-KOMPONENTEN DURCHSUCHEN
    # ========================================================

    def iter_message_components(
        self,
        components
    ):

        for component in components:

            yield component

            children = getattr(
                component,
                "children",
                []
            )

            if children:

                yield from self.iter_message_components(
                    children
                )

            accessory = getattr(
                component,
                "accessory",
                None
            )

            if accessory is not None:

                yield accessory

    # ========================================================
    # PERMANENTE STARTNACHRICHT
    # ========================================================

    def create_start_embed(self):

        return discord.Embed(
            title="AOM – Alcoholic Operations Management",
            description=(
                "Gemeinsame Pläne organisieren, "
                "passende Termine finden, "
                "die Teilnahme abstimmen und "
                "benötigte Dinge koordinieren."
            ),
            color=discord.Color.dark_teal()
        )

    def is_start_message(
        self,
        message
    ):

        if self.bot.user is None:

            return False

        if message.author.id != self.bot.user.id:

            return False

        return any(
            getattr(component, "custom_id", None)
            == "aom:create_event"
            for component in self.iter_message_components(
                message.components
            )
        )

    async def ensure_start_message(
        self,
        channel_id=STARTING_POINT_ID
    ):

        if channel_id != STARTING_POINT_ID:

            raise ValueError(
                "Startnachrichten dürfen ausschließlich "
                "im Starting Point erstellt werden."
            )

        channel = self.bot.get_channel(
            channel_id
        )

        if channel is None:

            channel = await self.bot.fetch_channel(
                channel_id
            )

        if not isinstance(
            channel,
            discord.TextChannel
        ):

            raise ValueError(
                "Der Starting Point ist kein Textchannel."
            )

        if channel.category_id != EVENT_CATEGORY_ID:

            raise ValueError(
                "Der Starting Point befindet sich "
                "nicht in der AOM-Veranstaltungskategorie."
            )

        async for message in channel.history(
            limit=None
        ):

            if self.is_start_message(message):

                await message.edit(
                    embed=self.create_start_embed(),
                    view=AOMStartView(self),
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

                logger.info(
                    "Startnachricht aktualisiert: %s",
                    channel.name
                )

                return message

        message = await channel.send(
            embed=self.create_start_embed(),
            view=AOMStartView(self),
            silent=True,
            allowed_mentions=(
                discord.AllowedMentions.none()
            )
        )

        logger.info(
            "Startnachricht erstellt: %s",
            channel.name
        )

        return message

    # ========================================================
    # ALTE STARTBUTTONS DEAKTIVIEREN
    # ========================================================

    async def disable_legacy_start_messages(self):

        for channel_id in LEGACY_CHANNEL_IDS:

            if channel_id == STARTING_POINT_ID:

                continue

            try:

                channel = self.bot.get_channel(
                    channel_id
                )

                if channel is None:

                    channel = await self.bot.fetch_channel(
                        channel_id
                    )

                if not isinstance(
                    channel,
                    discord.TextChannel
                ):

                    continue

                async for message in channel.history(
                    limit=None
                ):

                    if not self.is_start_message(message):

                        continue

                    embed = self.create_start_embed()

                    embed.description = (
                        "Neue Veranstaltungen werden "
                        "ab sofort im "
                        f"<#{STARTING_POINT_ID}> "
                        "erstellt."
                    )

                    await message.edit(
                        embed=embed,
                        view=None,
                        allowed_mentions=(
                            discord.AllowedMentions.none()
                        )
                    )

                    logger.info(
                        "Alter Startbutton deaktiviert | "
                        "Kanal: %s",
                        channel_id
                    )

            except discord.NotFound:

                continue

            except discord.HTTPException:

                logger.warning(
                    "Alter Startbutton konnte nicht "
                    "deaktiviert werden | Kanal: %s",
                    channel_id,
                    exc_info=True
                )

    # ========================================================
    # VERANSTALTUNGSNACHRICHT IDENTIFIZIEREN
    # ========================================================

    def is_event_message(
        self,
        message,
        event_data
    ):

        if self.bot.user is None:

            return False

        if message.author.id != self.bot.user.id:

            return False

        if self.is_start_message(message):

            return False

        if message.channel.id != event_data.get(
            "channel_id"
        ):

            return False

        expected_id = (
            f'aom:management:time:{event_data["event_id"]}'
        )

        return any(
            getattr(component, "custom_id", None)
            == expected_id
            for component in self.iter_message_components(
                message.components
            )
        )

    # ========================================================
    # BEREITS VERÖFFENTLICHTE ÜBERSICHT WIEDERFINDEN
    # ========================================================

    async def find_event_message(
        self,
        thread,
        event_data
    ):

        message_id = event_data.get(
            "message_id"
        )

        if message_id:

            try:

                message = await thread.fetch_message(
                    message_id
                )

                if self.is_event_message(
                    message,
                    event_data
                ):

                    return message

                raise ValueError(
                    "Ungültige gespeicherte "
                    "Veranstaltungsnachricht."
                )

            except discord.NotFound:

                pass

        matches = []

        async for message in thread.history(
            limit=None
        ):

            if self.is_event_message(
                message,
                event_data
            ):

                matches.append(message)

        if len(matches) > 1:

            raise ValueError(
                "Mehrere Veranstaltungsübersichten "
                "wurden im selben Thread gefunden."
            )

        if matches:

            return matches[0]

        return None

    # ========================================================
    # VERANSTALTUNGSDATEN VORBEREITEN
    # ========================================================

    def initialize_event_data(
        self,
        event_data
    ):

        event_data["event_id"] = (
            uuid.uuid4().hex
        )

        event_data["status"] = "creating"

        event_data["page"] = 0

        event_data["source_channel_id"] = (
            STARTING_POINT_ID
        )

        event_data["channel_id"] = (
            STARTING_POINT_ID
        )

        event_data["chat_channel_id"] = None

        event_data["thread_id"] = None

        event_data["message_id"] = None

        event_data[
            "thread_reference_message_id"
        ] = None

        event_data[
            "thread_members_initialized"
        ] = False

        event_data[
            "thread_member_failures"
        ] = []

        event_data["date_votes"] = {
            date: []
            for date in event_data["dates"]
        }

        event_data["wishes"] = {
            category: []
            for category in WISH_CATEGORIES
        }

        event_data["attendees"] = []

        event_data["declined"] = []

        event_data["location_pending"] = False

        event_data.pop(
            "location_message_id",
            None
        )

        return event_data

    # ========================================================
    # UNVOLLSTÄNDIGE ERSTELLUNG ZURÜCKSETZEN
    # ========================================================

    async def rollback_event_creation(
        self,
        event_data
    ):

        event_id = event_data["event_id"]

        if not is_managed_event(event_data):

            return False

        if event_data.get("status") == "active":

            return False

        try:

            await delete_event_space(
                self,
                event_data
            )

        except (
            discord.HTTPException,
            discord.ClientException,
            ValueError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Unvollständige Veranstaltung konnte "
                "nicht entfernt werden | Event: %s",
                event_id
            )

            # Der Datensatz bleibt erhalten, damit
            # später erneut aufgeräumt werden kann.

            try:

                self.save_events()

            except AOMStorageError:

                logger.exception(
                    "Unvollständige Veranstaltung "
                    "konnte nicht gespeichert werden."
                )

            return False

        removed = self.events.pop(
            event_id,
            None
        )

        try:

            self.save_events()

        except AOMStorageError:

            if removed is not None:

                self.events[event_id] = removed

            logger.exception(
                "Bereinigte Veranstaltung konnte "
                "nicht aus dem Speicher entfernt werden."
            )

            return False

        logger.info(
            "Unvollständige Veranstaltung bereinigt | "
            "Event: %s",
            event_id
        )

        return True

    # ========================================================
    # PLANUNGSÜBERSICHT VERÖFFENTLICHEN
    # ========================================================

    async def publish_event(
        self,
        thread,
        event_data
    ):

        if event_data.get("status") != "creating":

            raise ValueError(
                "Ungültiger Erstellungsstatus."
            )

        if not event_data.get(
            "thread_members_initialized"
        ):

            raise ValueError(
                "Die Thread-Mitglieder wurden "
                "noch nicht vollständig hinzugefügt."
            )

        if thread.id != event_data.get(
            "channel_id"
        ):

            raise ValueError(
                "Ungültiger Planungsthread."
            )

        if thread.id != event_data.get(
            "thread_id"
        ):

            raise ValueError(
                "Ungültige Threadzuordnung."
            )

        if thread.parent_id != event_data.get(
            "chat_channel_id"
        ):

            raise ValueError(
                "Ungültiger Veranstaltungskanal."
            )

        if (
            self.bot.user is None
            or thread.owner_id != self.bot.user.id
        ):

            raise ValueError(
                "Der Planungsthread gehört "
                "nicht zum AOM Planer."
            )

        layout = create_event_layout(
            self,
            event_data,
            page=0
        )

        message = await self.find_event_message(
            thread,
            event_data
        )

        if message is None:

            # Erst an dieser Stelle wird die eigentliche
            # Übersicht im Thread veröffentlicht.

            message = await thread.send(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        else:

            await message.edit(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        event_data["message_id"] = message.id

        event_data["status"] = "active"

        try:

            self.save_events()

        except AOMStorageError:

            # Falls die Nachricht bereits veröffentlicht
            # wurde, bleibt ihre ID für die spätere
            # Wiederherstellung erhalten.

            event_data["status"] = "creating"

            raise

        logger.info(
            "Planungsübersicht veröffentlicht | "
            "Event: %s | Thread: %s | Nachricht: %s",
            event_data["event_id"],
            thread.id,
            message.id
        )

        return message

    # ========================================================
    # VERANSTALTUNG ERSTELLEN
    # ========================================================

    async def create_event(
        self,
        interaction,
        event_data
    ):

        if not interaction.response.is_done():

            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

        if not self.initialized:

            await interaction.edit_original_response(
                content=(
                    "Der AOM Planer ist noch nicht bereit."
                )
            )

            return False

        if (
            interaction.guild is None
            or interaction.channel_id != STARTING_POINT_ID
            or interaction.user.id
            != event_data.get("creator_id")
            or interaction.guild_id
            != event_data.get("guild_id")
            or event_data.get("source_channel_id")
            != STARTING_POINT_ID
        ):

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung kann hier "
                    "nicht erstellt werden."
                )
            )

            return False

        role_id = event_data.get(
            "audience_role_id"
        )

        if (
            role_id not in AUDIENCE_ROLES
            or not can_create_event(
                interaction.user,
                role_id
            )
        ):

            await interaction.edit_original_response(
                content=(
                    "Du besitzt die ausgewählte "
                    "AOM-Rolle nicht."
                )
            )

            return False

        guild = interaction.guild

        try:

            # Rollenmitgliedschaft erneut direkt
            # bei Discord überprüfen.

            member = await guild.fetch_member(
                interaction.user.id
            )

        except discord.HTTPException:

            await interaction.edit_original_response(
                content=(
                    "Deine AOM-Rollen konnten "
                    "nicht überprüft werden."
                )
            )

            return False

        if not can_create_event(
            member,
            role_id
        ):

            await interaction.edit_original_response(
                content=(
                    "Du besitzt die ausgewählte "
                    "AOM-Rolle nicht mehr."
                )
            )

            return False

        role = guild.get_role(
            role_id
        )

        if role is None:

            await interaction.edit_original_response(
                content=(
                    "Der ausgewählte Personenkreis "
                    "existiert nicht mehr."
                )
            )

            return False

        event_data[
            "audience_role_name"
        ] = role.name

        self.initialize_event_data(
            event_data
        )

        event_id = event_data["event_id"]

        async with self.event_lock:

            # Veranstaltungsdaten bereits vor der
            # eigentlichen Kanalerstellung überprüfen.

            try:

                if (
                    get_expiration_date(event_data)
                    <= datetime.now(timezone.utc)
                ):

                    raise ValueError(
                        "Die angegebenen Termine würden "
                        "zur sofortigen automatischen "
                        "Löschung führen."
                    )

                create_event_layout(
                    self,
                    event_data,
                    page=0
                )

            except (
                ValueError,
                TypeError,
                KeyError
            ) as error:

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte "
                        "nicht erstellt werden.\n\n"
                        f"{error}"
                    )
                )

                return False

            # Erstellungsdatensatz zuerst speichern.
            # Somit bleiben auch teilweise erstellte
            # Veranstaltungen nachvollziehbar.

            self.events[event_id] = event_data

            try:

                self.save_events()

            except AOMStorageError:

                self.events.pop(
                    event_id,
                    None
                )

                logger.exception(
                    "Veranstaltungsdatensatz konnte "
                    "nicht gespeichert werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte "
                        "nicht gespeichert werden."
                    )
                )

                return False

            try:

                # =================================================
                # 1. Veranstaltungskanal erstellen
                # 2. Planungsthread erstellen
                # 3. Rollenmitglieder hinzufügen
                # =================================================

                channel, thread = (
                    await prepare_event_space(
                        self,
                        guild,
                        event_data
                    )
                )

                # =================================================
                # 4. Abstimmungsübersicht veröffentlichen
                # 5. Veranstaltung als aktiv speichern
                # =================================================

                await self.publish_event(
                    thread,
                    event_data
                )

            except Exception:

                logger.exception(
                    "Veranstaltung konnte nicht "
                    "vollständig erstellt werden | "
                    "Event: %s",
                    event_id
                )

                # Wenn die Nachricht bereits veröffentlicht
                # wurde, aber das Speichern fehlgeschlagen
                # ist, darf der Kanal nicht vorschnell
                # entfernt werden.

                if event_data.get("message_id"):

                    await interaction.edit_original_response(
                        content=(
                            "Die Planungsübersicht wurde "
                            "bereits veröffentlicht, konnte "
                            "aber nicht vollständig "
                            "gespeichert werden.\n\n"
                            "Bitte erstelle die Veranstaltung "
                            "nicht erneut. Der AOM Planer "
                            "kann die Übersicht beim "
                            "nächsten Neustart wiederfinden."
                        )
                    )

                    return True

                rollback_successful = (
                    await self.rollback_event_creation(
                        event_data
                    )
                )

                if rollback_successful:

                    await interaction.edit_original_response(
                        content=(
                            "Die Veranstaltung konnte "
                            "nicht erstellt werden.\n\n"
                            "Bereits erstellte Kanäle "
                            "wurden wieder entfernt."
                        )
                    )

                    return False

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "vollständig erstellt werden.\n\n"
                        "Auch die automatische Bereinigung "
                        "ist fehlgeschlagen. Bitte erstelle "
                        "sie vorerst nicht erneut."
                    )
                )

                return True

        logger.info(
            "Veranstaltung vollständig erstellt | "
            "Name: %s | Event: %s | "
            "Rolle: %s | TC: %s | Thread: %s",
            event_data["name"],
            event_id,
            event_data["audience_role_id"],
            event_data["chat_channel_id"],
            event_data["thread_id"]
        )

        # ====================================================
        # PRIVATE STANDORTABFRAGE IM STARTING POINT
        # ====================================================

        if not event_data.get("location_url"):

            try:

                prompt_created = (
                    await show_location_prompt(
                        self,
                        interaction,
                        event_id
                    )
                )

                if prompt_created:

                    return True

            except Exception:

                logger.exception(
                    "Private Standortabfrage konnte "
                    "nicht erstellt werden | Event: %s",
                    event_id
                )

        # Keine zusätzliche Erfolgsnachricht.

        try:

            await interaction.delete_original_response()

        except discord.NotFound:

            pass

        except discord.HTTPException:

            logger.warning(
                "Temporäre Antwort konnte "
                "nicht entfernt werden."
            )

        return True

    # ========================================================
    # UNVOLLSTÄNDIGE VERANSTALTUNGEN WIEDERHERSTELLEN
    # ========================================================

    async def recover_incomplete_events(self):

        async with self.event_lock:

            for event_id, event_data in list(
                self.events.items()
            ):

                if not is_managed_event(event_data):

                    continue

                if event_data.get("status") != "creating":

                    continue

                try:

                    channel = await get_event_chat(
                        self,
                        event_data
                    )

                    if channel is not None:

                        event_data[
                            "chat_channel_id"
                        ] = channel.id

                    thread = None

                    if channel is not None:

                        thread = await get_event_thread(
                            self,
                            event_data
                        )

                    if (
                        thread is not None
                        and event_data.get(
                            "thread_members_initialized"
                        )
                    ):

                        event_data["channel_id"] = (
                            thread.id
                        )

                        message = (
                            await self.find_event_message(
                                thread,
                                event_data
                            )
                        )

                        if message is not None:

                            # Die Übersicht wurde bereits
                            # veröffentlicht. Nur der letzte
                            # Speicherschritt fehlte.

                            event_data["message_id"] = (
                                message.id
                            )

                            event_data["status"] = (
                                "active"
                            )

                            try:

                                self.save_events()

                            except AOMStorageError:

                                event_data["status"] = (
                                    "creating"
                                )

                                raise

                            logger.info(
                                "Unterbrochene Veranstaltung "
                                "wiederhergestellt | Event: %s",
                                event_id
                            )

                            continue

                    # Noch nicht veröffentlichte
                    # Veranstaltungen werden bereinigt.
                    #
                    # Dadurch werden beim Neustart nicht
                    # automatisch neue Einladungen ausgelöst.

                    await self.rollback_event_creation(
                        event_data
                    )

                except Exception:

                    logger.exception(
                        "Unvollständige Veranstaltung "
                        "konnte nicht wiederhergestellt "
                        "werden | Event: %s",
                        event_id
                    )

    # ========================================================
    # ABSTIMMUNGEN UND WÜNSCHE
    # ========================================================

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

    # ========================================================
    # BOT INITIALISIEREN
    # ========================================================

    @commands.Cog.listener()
    async def on_ready(self):

        async with self.start_lock:

            if self.initialized:

                return

            logger.info(
                "AOM Planer wird initialisiert."
            )

            try:

                # Unterbrochene Kanalerstellungen zuerst
                # wiederherstellen oder bereinigen.

                await self.recover_incomplete_events()

                # Bestehende Veranstaltungen wiederherstellen.

                await restore_events(self)

                # Ausschließlich im Starting Point
                # eine aktive Startnachricht bereitstellen.

                await self.ensure_start_message(
                    STARTING_POINT_ID
                )

                # Alte Startbuttons deaktivieren,
                # ohne bestehende Events zu verändern.

                await self.disable_legacy_start_messages()

            except (
                discord.HTTPException,
                discord.ClientException,
                AOMStorageError,
                ValueError,
                TypeError,
                KeyError
            ):

                logger.exception(
                    "AOM Planer konnte nicht "
                    "vollständig initialisiert werden."
                )

                return

            self.initialized = True

            logger.info(
                "AOM Planer vollständig initialisiert | "
                "Starting Point: %s | Kategorie: %s",
                STARTING_POINT_ID,
                EVENT_CATEGORY_ID
            )

            await self.cleanup.cleanup_expired_events()


# ============================================================
# EXTENSION LADEN
# ============================================================

async def setup(bot):

    await bot.add_cog(
        AOMPlaner(bot)
    )
