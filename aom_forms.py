from datetime import datetime, timezone

import discord

from aom_dates import parse_date
from aom_location import convert_location_url, LocationError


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

        super().__init__(title="Veranstaltung erstellen")

        self.on_complete = on_complete

    event_name = discord.ui.TextInput(
        label="Veranstaltungsname",
        placeholder="z.B. Geburtstag, Kneipenabend, Fußballspiel...",
        max_length=100,
        required=True
    )

    description = discord.ui.TextInput(
        label="Beschreibung",
        placeholder="Was steht an?",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True
    )

    dates = discord.ui.TextInput(
        label="Terminvorschläge",
        placeholder="z.B. Freitag, 12.12.2026 oder nächstes Wochenende",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True
    )

    event_time = discord.ui.TextInput(
        label="Uhrzeit (optional)",
        placeholder="Kann auch später hinzugefügt werden",
        max_length=100,
        required=False
    )

    location = discord.ui.TextInput(
        label="Ort",
        placeholder="Adresse oder Treffpunkt",
        max_length=150,
        required=True
    )

    async def on_submit(self, interaction):

        lines = [
            line.strip()
            for line in self.dates.value.splitlines()
            if line.strip()
        ]

        if not 1 <= len(lines) <= 10:

            await interaction.response.send_message(
                "Bitte gib 1 bis 10 Terminvorschläge an.",
                ephemeral=True
            )
            return

        valid_dates = []
        seen_dates = set()

        for line in lines:

            parsed_date = parse_date(line)

            normalized = parsed_date.casefold()

            if normalized not in seen_dates:

                seen_dates.add(normalized)

                valid_dates.append(parsed_date)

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
            "channel_id": interaction.channel_id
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

        await interaction.response.send_message(
            "**Möchtest du einen Standortlink hinzufügen?**\n\n"
            "Füge einen Google Maps- oder Apple Karten-Link ein. "
            "Es wird automatisch ein Link "
            "für beide Kartendienste erstellt.",
            view=AOMLocationView(
                event_data,
                self.on_complete
            ),
            ephemeral=True
        )


class AOMLocationView(discord.ui.View):

    def __init__(self, event_data, on_complete):

        super().__init__(timeout=600)

        self.event_data = event_data
        self.on_complete = on_complete
        self.completed = False
        self.processing = False

    async def interaction_check(self, interaction):

        if interaction.user.id != self.event_data["creator_id"]:

            await interaction.response.send_message(
                "Dieses Formular gehört einem anderen Nutzer.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Standortlink hinzufügen",
        emoji="📍",
        style=discord.ButtonStyle.primary
    )
    async def add_location(self, interaction, button):

        if self.completed or self.processing:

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
        label="Ohne Link veröffentlichen",
        style=discord.ButtonStyle.secondary
    )
    async def skip_location(self, interaction, button):

        await self.finish(interaction, None)

    async def finish(self, interaction, location_data):

        if (
            self.completed
            or self.is_finished()
            or self.processing
        ):

            message = (
                "Diese Planung ist nicht mehr verfügbar "
                "oder wird bereits verarbeitet."
            )

            if interaction.response.is_done():

                await interaction.followup.send(
                    message,
                    ephemeral=True
                )

            else:

                await interaction.response.send_message(
                    message,
                    ephemeral=True
                )

            return

        self.completed = True

        if location_data:

            self.event_data.update({
                "location_url": location_data["original_url"],
                "google_maps": location_data["google_maps"],
                "apple_maps": location_data["apple_maps"],
                "latitude": location_data["latitude"],
                "longitude": location_data["longitude"]
            })

        self.event_data["created_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        self.stop()

        await self.on_complete(
            interaction,
            self.event_data
        )


class AOMLocationModal(discord.ui.Modal):

    def __init__(self, parent_view):

        super().__init__(title="Standortlink hinzufügen")

        self.parent_view = parent_view

    location_url = discord.ui.TextInput(
        label="Google Maps oder Apple Karten",
        placeholder="https://maps.app.goo.gl/... oder maps.apple.com",
        max_length=2000,
        required=True
    )

    async def on_submit(self, interaction):

        view = self.parent_view

        if (
            view.completed
            or view.processing
            or view.is_finished()
            or interaction.user.id != view.event_data["creator_id"]
        ):

            await interaction.response.send_message(
                "Diese Planung ist nicht mehr verfügbar.",
                ephemeral=True
            )
            return

        view.processing = True

        try:

            await interaction.response.defer(
                ephemeral=True,
                thinking=True
            )

            location_data = await convert_location_url(
                self.location_url.value.strip()
            )

        except LocationError as error:

            await interaction.followup.send(
                f"**Standort konnte nicht verarbeitet werden.**\n\n"
                f"{error}\n\n"
                "Du kannst über die vorherige Nachricht "
                "einen anderen Link eingeben oder "
                "ohne Standortlink fortfahren.",
                ephemeral=True
            )
            return

        finally:

            view.processing = False

        await view.finish(interaction, location_data)
