
import logging

from datetime import datetime, timezone

import discord

from aom_dates import parse_date

from aom_location import (
    convert_location_url,
    LocationError
)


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
        placeholder=(
            "Ein Vorschlag pro Zeile, "
            "z.B. Freitag oder 12.12.2026"
        ),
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
        label="Ort",
        placeholder="Adresse oder Treffpunkt",
        max_length=MAX_LOCATION_LENGTH,
        required=True
    )

    async def on_submit(self, interaction):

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
            "declined": []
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

        view = AOMLocationView(
            event_data,
            self.on_complete,
            interaction
        )

        await interaction.response.send_message(
            "**📍 Möchtest du einen Standortlink hinzufügen?**"
            "\n\n"
            "Du kannst einen Link von **Google Maps** "
            "oder **Apple Karten** einfügen. "
            "Der Link für den jeweils anderen "
            "Kartendienst wird automatisch erstellt."
            "\n\n"
            "Alternativ kannst du den Standortlink "
            "auch nachträglich hinzufügen.",
            view=view,
            ephemeral=True
        )


class AOMLocationView(discord.ui.View):

    def __init__(
        self,
        event_data,
        on_complete,
        prompt_interaction
    ):

        super().__init__(timeout=600)

        self.event_data = event_data

        self.on_complete = on_complete

        self.prompt_interaction = prompt_interaction

        self.completed = False

        self.processing = False

    async def interaction_check(self, interaction):

        if (
            interaction.user.id
            != self.event_data["creator_id"]
        ):

            await interaction.response.send_message(
                "Dieses Formular gehört einem anderen Nutzer.",
                ephemeral=True
            )

            return False

        if (
            interaction.channel_id
            != self.event_data["channel_id"]
        ):

            await interaction.response.send_message(
                "Diese Planung gehört zu einem anderen Kanal.",
                ephemeral=True
            )

            return False

        return True

    async def on_timeout(self):

        if self.processing or self.completed:

            return

        await self.remove_prompt()

    async def remove_prompt(self):

        try:

            await self.prompt_interaction.delete_original_response()

        except discord.NotFound:

            pass

        except discord.HTTPException:

            logger.warning(
                "Private Standortabfrage konnte "
                "nicht entfernt werden."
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
                "Diese Planung wird bereits verarbeitet "
                "oder wurde abgeschlossen.",
                ephemeral=True
            )
            return

        await interaction.response.send_modal(
            AOMLocationModal(self)
        )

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
                "Diese Planung ist nicht mehr verfügbar "
                "oder wird bereits verarbeitet.",
                ephemeral=True
            )
            return

        self.processing = True

        try:

            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

            await self.finish(
                interaction,
                None
            )

        finally:

            self.processing = False

            if (
                self.is_finished()
                and not self.completed
            ):

                await self.remove_prompt()

    async def finish(
        self,
        interaction,
        location_data
    ):

        if self.completed:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung wurde "
                    "bereits veröffentlicht."
                )
            )
            return

        event_data = self.event_data.copy()

        if location_data:

            event_data.update({
                "location_url": (
                    location_data["original_url"]
                ),
                "google_maps": (
                    location_data["google_maps"]
                ),
                "apple_maps": (
                    location_data["apple_maps"]
                ),
                "latitude": (
                    location_data["latitude"]
                ),
                "longitude": (
                    location_data["longitude"]
                )
            })

        event_data["created_at"] = (
            datetime.now(timezone.utc).isoformat()
        )

        event_data["attendees"] = []

        event_data["declined"] = []

        try:

            success = await self.on_complete(
                interaction,
                event_data
            )

        except Exception:

            logger.exception(
                "Veranstaltung konnte nicht "
                "vollständig verarbeitet werden."
            )

            try:

                await interaction.edit_original_response(
                    content=(
                        "Bei der Veröffentlichung ist "
                        "ein unerwarteter Fehler aufgetreten."
                        "\n\n"
                        "Bitte prüfe zuerst, ob die Veranstaltung "
                        "bereits im Kanal vorhanden ist."
                    )
                )

            except discord.HTTPException:

                pass

            self.stop()

            await self.remove_prompt()

            return

        if not success:

            if self.is_finished():

                await self.remove_prompt()

            return

        self.completed = True

        self.stop()

        await self.remove_prompt()


class AOMLocationModal(discord.ui.Modal):

    def __init__(self, parent_view):

        super().__init__(
            title="Standortlink hinzufügen",
            timeout=600
        )

        self.parent_view = parent_view

    location_url = discord.ui.TextInput(
        label="Google Maps oder Apple Karten",
        placeholder=(
            "https://maps.app.goo.gl/... "
            "oder https://maps.apple.com/..."
        ),
        style=discord.TextStyle.paragraph,
        max_length=MAX_LOCATION_URL_LENGTH,
        required=True
    )

    async def on_submit(self, interaction):

        view = self.parent_view

        if (
            view.completed
            or view.processing
            or view.is_finished()
            or interaction.user.id
            != view.event_data["creator_id"]
            or interaction.channel_id
            != view.event_data["channel_id"]
        ):

            await interaction.response.send_message(
                "Diese Planung ist nicht mehr verfügbar.",
                ephemeral=True
            )
            return

        url = self.location_url.value.strip()

        if not url or len(url) > MAX_LOCATION_URL_LENGTH:

            await interaction.response.send_message(
                "Bitte gib einen gültigen Standortlink ein.",
                ephemeral=True
            )
            return

        view.processing = True

        try:

            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

            try:

                location_data = await convert_location_url(
                    url
                )

            except LocationError as error:

                await interaction.edit_original_response(
                    content=(
                        "**Standort konnte nicht verarbeitet werden.**"
                        f"\n\n{error}"
                        "\n\n"
                        "Du kannst über die vorherige "
                        "Standortabfrage einen anderen Link "
                        "eingeben oder den Link später hinzufügen."
                    )
                )
                return

            await view.finish(
                interaction,
                location_data
            )

        finally:

            view.processing = False

            if (
                view.is_finished()
                and not view.completed
            ):

                await view.remove_prompt()
