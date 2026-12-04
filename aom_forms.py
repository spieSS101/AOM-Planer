
import logging

from datetime import datetime, timezone

import discord

from aom_dates import parse_date

from aom_permissions import (
    STARTING_POINT_ID,
    AUDIENCE_ROLES,
    get_audience_roles,
    can_create_event,
    can_access_event
)


logger = logging.getLogger(__name__)


MAX_EVENT_NAME_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 500
MAX_DATE_LENGTH = 100
MAX_DATES = 10
MAX_TIME_LENGTH = 100
MAX_LOCATION_LENGTH = 150
MAX_LOCATION_URL_LENGTH = 2000


# ============================================================
# TERMINVORSCHLÄGE SORTIEREN
# ============================================================

def sort_dates(values):

    recognized = []
    unrecognized = []

    for value in values:

        try:

            parsed = datetime.strptime(
                value,
                "%d.%m.%Y"
            )

            recognized.append(
                (parsed, value)
            )

        except ValueError:

            unrecognized.append(value)

    recognized.sort(
        key=lambda item: item[0]
    )

    return [
        value
        for _, value in recognized
    ] + unrecognized


# ============================================================
# STARTING POINT ÜBERPRÜFEN
# ============================================================

def is_valid_creation_context(interaction):

    return (
        interaction.guild is not None
        and interaction.channel_id == STARTING_POINT_ID
        and isinstance(interaction.user, discord.Member)
        and not interaction.user.bot
    )


# ============================================================
# ERSTELLUNG EINER VERANSTALTUNG STARTEN
# ============================================================

async def open_event_creation(
    planer,
    interaction
):

    if (
        not is_valid_creation_context(interaction)
        or interaction.message is None
        or not planer.is_start_message(
            interaction.message
        )
    ):

        await interaction.response.send_message(
            "Veranstaltungen können ausschließlich "
            "im Starting Point erstellt werden.",
            ephemeral=True
        )

        return

    if not planer.initialized:

        await interaction.response.send_message(
            "Der AOM Planer ist noch nicht bereit. "
            "Bitte versuche es erneut.",
            ephemeral=True
        )

        return

    roles = get_audience_roles(
        interaction.user
    )

    # Keine AOM-Rolle vorhanden.

    if not roles:

        await interaction.response.send_message(
            "Du besitzt keine AOM-Rolle und kannst "
            "deshalb keine Veranstaltung erstellen.",
            ephemeral=True
        )

        return

    # Genau eine Rolle:
    # Personenkreis automatisch auswählen.

    if len(roles) == 1:

        await interaction.response.send_modal(
            AOMEventModal(
                on_complete=planer.create_event,
                audience_role_id=roles[0].id,
                user_id=interaction.user.id,
                guild_id=interaction.guild_id
            )
        )

        return

    # Mehrere Rollen:
    # Private Personenkreisauswahl anzeigen.

    view = AOMAudienceView(
        planer=planer,
        interaction=interaction,
        roles=roles
    )

    await interaction.response.send_message(
        content=(
            "**👥 Personenkreis auswählen**"
            "\n\n"
            "Für welchen Personenkreis möchtest du "
            "eine Veranstaltung erstellen?"
        ),
        view=view,
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none()
    )


# ============================================================
# PRIVATE PERSONENKREISAUSWAHL
# ============================================================

class AOMAudienceView(discord.ui.View):

    def __init__(
        self,
        planer,
        interaction,
        roles
    ):

        super().__init__(timeout=300)

        self.planer = planer

        self.owner_id = interaction.user.id

        self.guild_id = interaction.guild_id

        self.source_interaction = interaction

        self.processing = False

        self.completed = False

        self.allowed_role_ids = {
            role.id
            for role in roles
        }

        options = [
            discord.SelectOption(
                label=role.name[:100],
                value=str(role.id)
            )
            for role in roles
        ]

        self.role_select = discord.ui.Select(
            placeholder="Personenkreis auswählen",
            min_values=1,
            max_values=1,
            options=options
        )

        self.role_select.callback = (
            self.select_audience
        )

        self.add_item(
            self.role_select
        )

    async def interaction_check(
        self,
        interaction
    ):

        if interaction.user.id != self.owner_id:

            await interaction.response.send_message(
                "Diese Auswahl gehört einem anderen Nutzer.",
                ephemeral=True
            )

            return False

        if (
            not is_valid_creation_context(interaction)
            or interaction.guild_id != self.guild_id
        ):

            await interaction.response.send_message(
                "Diese Personenkreisauswahl ist ungültig.",
                ephemeral=True
            )

            return False

        return True

    async def remove_menu(self):

        try:

            await self.source_interaction.delete_original_response()

        except discord.NotFound:

            pass

        except discord.HTTPException:

            try:

                await self.source_interaction.edit_original_response(
                    view=None
                )

            except discord.HTTPException:

                logger.warning(
                    "Personenkreisauswahl konnte "
                    "nicht entfernt werden."
                )

    async def on_timeout(self):

        self.completed = True

        self.stop()

        await self.remove_menu()

    async def select_audience(
        self,
        interaction
    ):

        if (
            self.completed
            or self.processing
            or self.is_finished()
        ):

            await interaction.response.send_message(
                "Diese Auswahl ist nicht mehr verfügbar.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            if len(self.role_select.values) != 1:

                await interaction.response.send_message(
                    "Bitte wähle genau einen "
                    "Personenkreis aus.",
                    ephemeral=True
                )

                return

            try:

                role_id = int(
                    self.role_select.values[0]
                )

            except (ValueError, TypeError):

                await interaction.response.send_message(
                    "Ungültiger Personenkreis.",
                    ephemeral=True
                )

                return

            # Erneute Prüfung der tatsächlichen Rollen.
            # Eine nachträglich entzogene Rolle darf
            # nicht mehr ausgewählt werden.

            if (
                role_id not in self.allowed_role_ids
                or role_id not in AUDIENCE_ROLES
                or not can_create_event(
                    interaction.user,
                    role_id
                )
            ):

                await interaction.response.send_message(
                    "Du besitzt diese AOM-Rolle nicht mehr.",
                    ephemeral=True
                )

                return

            if not self.planer.initialized:

                await interaction.response.send_message(
                    "Der AOM Planer ist noch nicht bereit.",
                    ephemeral=True
                )

                return

            await interaction.response.send_modal(
                AOMEventModal(
                    on_complete=self.planer.create_event,
                    audience_role_id=role_id,
                    user_id=interaction.user.id,
                    guild_id=interaction.guild_id
                )
            )

            self.completed = True

            self.stop()

            # Die private Auswahl wird nach dem
            # Öffnen des Formulars entfernt.

            await self.remove_menu()

        except Exception:

            logger.exception(
                "Personenkreisauswahl konnte "
                "nicht verarbeitet werden."
            )

            try:

                if interaction.response.is_done():

                    await interaction.followup.send(
                        "Das Erstellungsformular konnte "
                        "nicht geöffnet werden.",
                        ephemeral=True
                    )

                else:

                    await interaction.response.send_message(
                        "Das Erstellungsformular konnte "
                        "nicht geöffnet werden.",
                        ephemeral=True
                    )

            except discord.HTTPException:

                pass

        finally:

            self.processing = False


# ============================================================
# FORMULAR ZUR VERANSTALTUNGSERSTELLUNG
# ============================================================

class AOMEventModal(discord.ui.Modal):

    def __init__(
        self,
        on_complete,
        audience_role_id,
        user_id,
        guild_id
    ):

        super().__init__(
            title="Veranstaltung erstellen",
            timeout=600
        )

        self.on_complete = on_complete

        self.audience_role_id = audience_role_id

        self.user_id = user_id

        self.guild_id = guild_id

        self.processing = False

        self.completed = False

    event_name = discord.ui.TextInput(
        label="Veranstaltungsname",
        placeholder=(
            "z.B. Geburtstag, Kneipenabend, Fußballspiel..."
        ),
        max_length=MAX_EVENT_NAME_LENGTH,
        required=True
    )

    description = discord.ui.TextInput(
        label="Beschreibung",
        placeholder="Was steht an?",
        style=discord.TextStyle.paragraph,
        max_length=MAX_DESCRIPTION_LENGTH,
        required=True
    )

    dates = discord.ui.TextInput(
        label="Terminvorschläge",
        placeholder="Ein Datum pro Zeile!",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True
    )

    event_time = discord.ui.TextInput(
        label="Uhrzeit (optional)",
        placeholder=(
            "Kann auch später hinzugefügt werden"
        ),
        max_length=MAX_TIME_LENGTH,
        required=False
    )

    location = discord.ui.TextInput(
        label="Ort (nachträglich änderbar)",
        placeholder="Adresse oder Treffpunkt",
        max_length=MAX_LOCATION_LENGTH,
        required=True
    )

    async def on_submit(
        self,
        interaction
    ):

        if (
            not is_valid_creation_context(interaction)
            or interaction.user.id != self.user_id
            or interaction.guild_id != self.guild_id
        ):

            await interaction.response.send_message(
                "Dieses Erstellungsformular ist ungültig.",
                ephemeral=True
            )

            return

        if (
            self.processing
            or self.completed
        ):

            await interaction.response.send_message(
                "Diese Veranstaltung wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        # Auch beim Absenden des Formulars wird
        # die ausgewählte AOM-Rolle erneut geprüft.

        if not can_create_event(
            interaction.user,
            self.audience_role_id
        ):

            await interaction.response.send_message(
                "Du besitzt die ausgewählte "
                "AOM-Rolle nicht mehr.",
                ephemeral=True
            )

            return

        audience_role = interaction.guild.get_role(
            self.audience_role_id
        )

        if audience_role is None:

            await interaction.response.send_message(
                "Der ausgewählte Personenkreis "
                "existiert nicht mehr.",
                ephemeral=True
            )

            return

        lines = [
            line.strip()
            for line in self.dates.value.splitlines()
            if line.strip()
        ]

        if not 1 <= len(lines) <= MAX_DATES:

            await interaction.response.send_message(
                f"Bitte gib 1 bis {MAX_DATES} "
                "Terminvorschläge an.\n\n"
                "Schreibe jeden Vorschlag "
                "in eine eigene Zeile.",
                ephemeral=True
            )

            return

        if len(self.dates.value) > 500:

            await interaction.response.send_message(
                "Die Terminvorschläge sind zu lang.",
                ephemeral=True
            )

            return

        valid_dates = []

        seen_dates = set()

        for line in lines:

            if len(line) > MAX_DATE_LENGTH:

                await interaction.response.send_message(
                    "Ein Terminvorschlag darf maximal "
                    f"{MAX_DATE_LENGTH} Zeichen enthalten.",
                    ephemeral=True
                )

                return

            parsed_date = parse_date(line)

            normalized = parsed_date.casefold()

            if normalized not in seen_dates:

                seen_dates.add(normalized)

                valid_dates.append(
                    parsed_date
                )

        # ====================================================
        # NEUE VERANSTALTUNGSDATEN
        # ====================================================

        event_data = {
            "name": self.event_name.value.strip(),

            "description": (
                self.description.value.strip()
            ),

            "dates": sort_dates(valid_dates),

            "time": self.event_time.value.strip(),

            "location": self.location.value.strip(),

            # Ausgewählter Personenkreis

            "audience_role_id": (
                self.audience_role_id
            ),

            "audience_role_name": (
                audience_role.name
            ),

            # Discord-Zuordnung

            "guild_id": interaction.guild_id,

            "creator_id": interaction.user.id,

            "source_channel_id": (
                interaction.channel_id
            ),

            # Wird nach der Thread-Erstellung
            # durch die Planungsthread-ID ersetzt.

            "channel_id": interaction.channel_id,

            "chat_channel_id": None,

            "thread_id": None,

            "message_id": None,

            "thread_reference_message_id": None,

            # Erstellungsstatus

            "status": "creating",

            "thread_members_initialized": False,

            "thread_member_failures": [],

            # Kartenlinks

            "location_url": None,

            "google_maps": None,

            "apple_maps": None,

            "latitude": None,

            "longitude": None,

            "location_pending": False,

            # Teilnahme

            "attendees": [],

            "declined": [],

            # Speicherung

            "created_at": (
                datetime.now(timezone.utc).isoformat()
            )
        }

        required_fields = (
            "name",
            "description",
            "location"
        )

        if any(
            not event_data[key]
            for key in required_fields
        ):

            await interaction.response.send_message(
                "Bitte fülle alle Pflichtfelder aus.",
                ephemeral=True
            )

            return

        field_limits = {
            "name": MAX_EVENT_NAME_LENGTH,
            "description": MAX_DESCRIPTION_LENGTH,
            "time": MAX_TIME_LENGTH,
            "location": MAX_LOCATION_LENGTH
        }

        if any(
            len(event_data[key]) > limit
            for key, limit in field_limits.items()
        ):

            await interaction.response.send_message(
                "Mindestens eines deiner Eingabefelder "
                "überschreitet die erlaubte Zeichenanzahl.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

            # Die Hauptlogik erstellt anschließend:
            #
            # 1. Veranstaltungskanal
            # 2. Planungsthread
            # 3. Thread-Mitgliedschaften
            # 4. Veranstaltungsübersicht

            result = await self.on_complete(
                interaction,
                event_data
            )

            if result:

                self.completed = True

                self.stop()

        except Exception:

            logger.exception(
                "Veranstaltung konnte nicht "
                "vollständig verarbeitet werden."
            )

            error_message = (
                "Bei der Veranstaltungserstellung "
                "ist ein unerwarteter Fehler aufgetreten."
                "\n\n"
                "Bitte prüfe zuerst, ob bereits ein "
                "Veranstaltungskanal erstellt wurde."
            )

            try:

                if interaction.response.is_done():

                    await interaction.edit_original_response(
                        content=error_message,
                        view=None
                    )

                else:

                    await interaction.response.send_message(
                        error_message,
                        ephemeral=True
                    )

            except discord.NotFound:

                try:

                    await interaction.followup.send(
                        error_message,
                        ephemeral=True
                    )

                except discord.HTTPException:

                    pass

            except discord.HTTPException:

                pass

        finally:

            self.processing = False


# ============================================================
# URSPRÜNGLICHEN ERSTELLUNGSKANAL ERMITTELN
# ============================================================

def get_creation_channel_id(event_data):

    # Bei neuen Veranstaltungen findet die private
    # Standortabfrage weiterhin im Starting Point statt.

    if "audience_role_id" in event_data:

        return event_data.get(
            "source_channel_id"
        ) or STARTING_POINT_ID

    # Bei alten Veranstaltungen befinden sich
    # Formular und Übersicht im selben Textchannel.

    return event_data.get(
        "channel_id"
    )


# ============================================================
# STANDORTABFRAGE VALIDIEREN
# ============================================================

def is_creation_prompt_context(
    planer,
    interaction,
    event_data
):

    if event_data is None:

        return False

    if interaction.user.id != event_data.get(
        "creator_id"
    ):

        return False

    if interaction.channel_id != get_creation_channel_id(
        event_data
    ):

        return False

    guild_id = event_data.get(
        "guild_id"
    )

    if (
        guild_id is not None
        and interaction.guild_id != guild_id
    ):

        return False

    if "audience_role_id" in event_data:

        if interaction.channel_id != STARTING_POINT_ID:

            return False

        if not can_access_event(
            interaction.user,
            event_data
        ):

            return False

    else:

        if interaction.channel_id not in planer.channel_ids:

            return False

    if event_data.get("status") == "creating":

        return False

    request = event_data.get(
        "delete_request"
    ) or {}

    if request.get("status") == "processing":

        return False

    return True


def is_location_prompt_context(
    planer,
    interaction,
    event_data,
    parent_view
):

    if not is_creation_prompt_context(
        planer,
        interaction,
        event_data
    ):

        return False

    if parent_view is None:

        return False

    if (
        parent_view.completed
        or parent_view.is_finished()
        or parent_view.event_id
        != event_data.get("event_id")
        or parent_view.creator_id
        != interaction.user.id
        or parent_view.channel_id
        != interaction.channel_id
    ):

        return False

    prompts = getattr(
        planer,
        "location_prompts",
        {}
    )

    if prompts.get(
        parent_view.event_id
    ) is not parent_view:

        return False

    return True


# ============================================================
# PRIVATE STANDORTABFRAGE
# ============================================================

class AOMLocationView(discord.ui.View):

    def __init__(
        self,
        planer,
        event_id,
        creator_id,
        channel_id,
        prompt_interaction
    ):

        super().__init__(timeout=600)

        self.planer = planer

        self.event_id = event_id

        self.creator_id = creator_id

        self.channel_id = channel_id

        self.prompt_interaction = prompt_interaction

        self.prompt_message = None

        self.completed = False

        self.processing = False

    async def interaction_check(
        self,
        interaction
    ):

        event_data = self.planer.events.get(
            self.event_id
        )

        if not is_location_prompt_context(
            self.planer,
            interaction,
            event_data,
            self
        ):

            await interaction.response.send_message(
                "Diese Standortabfrage ist "
                "nicht mehr verfügbar.",
                ephemeral=True
            )

            return False

        return True

    async def on_timeout(self):

        await self.finish()

    async def remove_prompt(self):

        if self.prompt_message is None:

            return

        try:

            await self.prompt_interaction.followup.delete_message(
                self.prompt_message.id
            )

        except discord.NotFound:

            self.prompt_message = None

        except discord.HTTPException:

            logger.warning(
                "Private Standortabfrage konnte "
                "nicht entfernt werden | Event: %s",
                self.event_id
            )

            try:

                await self.prompt_interaction.followup.edit_message(
                    self.prompt_message.id,
                    content=(
                        "Diese Standortabfrage "
                        "ist nicht mehr verfügbar."
                    ),
                    view=None
                )

            except discord.HTTPException:

                logger.warning(
                    "Private Standortabfrage konnte "
                    "nicht deaktiviert werden | Event: %s",
                    self.event_id
                )

        else:

            self.prompt_message = None

    async def finish(self):

        self.completed = True

        self.stop()

        await self.remove_prompt()

        prompts = getattr(
            self.planer,
            "location_prompts",
            {}
        )

        if prompts.get(
            self.event_id
        ) is self:

            prompts.pop(
                self.event_id,
                None
            )

    @discord.ui.button(
        label="Link hinzufügen",
        emoji="📍",
        style=discord.ButtonStyle.primary
    )
    async def add_location(
        self,
        interaction,
        button
    ):

        if (
            self.completed
            or self.processing
            or self.is_finished()
        ):

            await interaction.response.send_message(
                "Diese Standortabfrage ist "
                "nicht mehr verfügbar.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            from aom_location_edit import (
                open_location_prompt_modal
            )

            await open_location_prompt_modal(
                self.planer,
                interaction,
                self.event_id,
                self
            )

        except Exception:

            logger.exception(
                "Standortformular konnte "
                "nicht geöffnet werden."
            )

            error_message = (
                "Das Standortformular konnte "
                "nicht geöffnet werden."
                "\n\n"
                "Du kannst den Standortlink weiterhin "
                "direkt über die Planungsübersicht hinzufügen."
            )

            try:

                if interaction.response.is_done():

                    await interaction.followup.send(
                        error_message,
                        ephemeral=True
                    )

                else:

                    await interaction.response.send_message(
                        error_message,
                        ephemeral=True
                    )

            except discord.HTTPException:

                pass

        finally:

            self.processing = False

    @discord.ui.button(
        label="Später hinzufügen",
        style=discord.ButtonStyle.secondary
    )
    async def skip_location(
        self,
        interaction,
        button
    ):

        if (
            self.completed
            or self.processing
            or self.is_finished()
        ):

            await interaction.response.send_message(
                "Diese Standortabfrage ist "
                "nicht mehr verfügbar.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            await interaction.response.defer()

            await self.finish()

        finally:

            self.processing = False


# ============================================================
# PRIVATE STANDORTABFRAGE SCHLIESSEN
# ============================================================

async def close_location_prompt(
    planer,
    event_id
):

    prompts = getattr(
        planer,
        "location_prompts",
        {}
    )

    view = prompts.get(event_id)

    if view is None:

        return

    await view.finish()


# ============================================================
# PRIVATE STANDORTABFRAGE ANZEIGEN
# ============================================================

async def show_location_prompt(
    planer,
    interaction,
    event_id
):

    await close_location_prompt(
        planer,
        event_id
    )

    try:

        await interaction.delete_original_response()

    except discord.NotFound:

        pass

    except discord.HTTPException:

        logger.warning(
            "Ursprüngliche Formularantwort konnte "
            "nicht entfernt werden | Event: %s",
            event_id
        )

        return False

    async with planer.event_lock:

        event_data = planer.events.get(
            event_id
        )

        if not is_creation_prompt_context(
            planer,
            interaction,
            event_data
        ):

            return False

        if (
            event_data.get("location_url")
            or not event_data.get("message_id")
        ):

            return False

        view = AOMLocationView(
            planer=planer,
            event_id=event_id,
            creator_id=interaction.user.id,
            channel_id=interaction.channel_id,
            prompt_interaction=interaction
        )

        try:

            view.prompt_message = await interaction.followup.send(
                content=(
                    "**📍 Möchtest du einen Standortlink hinzufügen?**"
                    "\n\n"
                    "Du kannst einen Link von **Google Maps** "
                    "oder **Apple Karten** einfügen. "
                    "Der Link für den jeweils anderen "
                    "Kartendienst wird automatisch erstellt."
                    "\n\n"
                    "Alternativ kannst du den Standortlink "
                    "auch nachträglich hinzufügen."
                ),
                view=view,
                ephemeral=True,
                wait=True,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

            planer.location_prompts[
                event_id
            ] = view

            logger.info(
                "Private Standortabfrage erstellt | Event: %s",
                event_id
            )

            return True

        except discord.HTTPException:

            view.stop()

            logger.exception(
                "Private Standortabfrage konnte "
                "nicht angezeigt werden | Event: %s",
                event_id
            )

            return False

