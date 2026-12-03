
import logging

from datetime import datetime, timezone

import discord

from aom_dates import parse_date


logger = logging.getLogger(__name__)


MAX_EVENT_NAME_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 500
MAX_DATE_LENGTH = 100
MAX_DATES = 10
MAX_TIME_LENGTH = 100
MAX_LOCATION_LENGTH = 150
MAX_LOCATION_URL_LENGTH = 2000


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


class AOMEventModal(discord.ui.Modal):

    def __init__(self, on_complete):

        super().__init__(
            title="Veranstaltung erstellen"
        )

        self.on_complete = on_complete
        self.processing = False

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

    async def on_submit(self, interaction):

        if self.processing:

            await interaction.response.send_message(
                "Diese Veranstaltung wird bereits verarbeitet.",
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

        event_data = {
            "name": self.event_name.value.strip(),
            "description": self.description.value.strip(),
            "dates": sort_dates(valid_dates),
            "time": self.event_time.value.strip(),
            "location": self.location.value.strip(),
            "location_url": None,
            "google_maps": None,
            "apple_maps": None,
            "latitude": None,
            "longitude": None,
            "creator_id": interaction.user.id,
            "channel_id": interaction.channel_id,
            "attendees": [],
            "declined": [],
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

            await self.on_complete(
                interaction,
                event_data
            )

        except Exception:

            logger.exception(
                "Veranstaltung konnte nicht "
                "vollständig verarbeitet werden."
            )

            error_message = (
                "Bei der Veröffentlichung ist "
                "ein unerwarteter Fehler aufgetreten."
                "\n\n"
                "Bitte prüfe zuerst, ob die Veranstaltung "
                "bereits im Kanal vorhanden ist."
            )

            try:

                await interaction.edit_original_response(
                    content=error_message,
                    view=None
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

    async def interaction_check(self, interaction):

        if interaction.user.id != self.creator_id:

            await interaction.response.send_message(
                "Diese Standortabfrage gehört "
                "einem anderen Nutzer.",
                ephemeral=True
            )

            return False

        if interaction.channel_id != self.channel_id:

            await interaction.response.send_message(
                "Diese Planung gehört zu einem anderen Kanal.",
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

            # Falls die Nachricht nicht gelöscht werden kann,
            # werden zumindest ihre Buttons entfernt.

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

        if prompts.get(self.event_id) is self:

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
                "direkt über die Veranstaltung hinzufügen."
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
# ZENTRALE VERWALTUNG DER STANDORTABFRAGEN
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


async def show_location_prompt(
    planer,
    interaction,
    event_id
):

    # Eine eventuell bereits vorhandene Nachfrage
    # für dieselbe Veranstaltung wird zuerst geschlossen.

    await close_location_prompt(
        planer,
        event_id
    )

    # Die ursprüngliche Formularantwort wird entfernt.
    # Dadurch wird die neue Nachfrage nicht an der
    # ursprünglichen Position im Chat angezeigt.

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

        event_data = planer.events.get(event_id)

        if (
            event_data is None
            or event_data.get("location_url")
            or event_data["creator_id"] != interaction.user.id
            or event_data["channel_id"] != interaction.channel_id
            or interaction.channel_id not in planer.channel_ids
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

            # Neue private Nachricht statt Bearbeitung
            # der ursprünglichen Formularantwort.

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

            # Die konkrete private Nachricht wird über
            # die Event-ID zentral registriert.

            planer.location_prompts[event_id] = view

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
