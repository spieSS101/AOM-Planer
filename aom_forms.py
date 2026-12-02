from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

import discord


TIMEZONE = ZoneInfo("Europe/Berlin")


class AOMEventModal(discord.ui.Modal):

    def __init__(self, on_complete):
        super().__init__(title="Veranstaltung erstellen")
        self.on_complete = on_complete

    event_name = discord.ui.TextInput(
        label="Veranstaltungsname",
        placeholder="Stammtisch Dezember",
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
        placeholder="11.12.2026\n12.12.2026\n18.12.2026",
        style=discord.TextStyle.paragraph,
        max_length=200,
        required=True
    )

    event_time = discord.ui.TextInput(
        label="Uhrzeit",
        placeholder="20 Uhr, Abends, Ganztägig ...",
        max_length=100,
        required=True
    )

    location = discord.ui.TextInput(
        label="Ort",
        placeholder="Adresse oder Treffpunkt",
        max_length=150,
        required=True
    )

    async def on_submit(self, interaction):
        today = datetime.now(TIMEZONE).date()
        valid_dates = []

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

        for line in lines:
            try:
                date = datetime.strptime(
                    line, "%d.%m.%Y"
                ).date()

                if date < today:
                    raise ValueError

                formatted_date = date.strftime("%d.%m.%Y")

                if formatted_date not in valid_dates:
                    valid_dates.append(formatted_date)

            except ValueError:
                await interaction.response.send_message(
                    f"Ungültiger Termin: {line}\n"
                    "Bitte verwende TT.MM.JJJJ und "
                    "keine vergangenen Termine.",
                    ephemeral=True
                )
                return

        event_data = {
            "name": self.event_name.value.strip(),
            "description": self.description.value.strip(),
            "dates": valid_dates,
            "time": self.event_time.value.strip(),
            "location": self.location.value.strip(),
            "location_url": None,
            "creator_id": interaction.user.id,
            "channel_id": interaction.channel_id
        }

        required_fields = (
            "name", "description", "time", "location"
        )

        if any(not event_data[key] for key in required_fields):
            await interaction.response.send_message(
                "Bitte fülle alle Pflichtfelder aus.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            "Möchtest du einen Standortlink hinzufügen?",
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

    @discord.ui.button(
        label="Standortlink hinzufügen",
        emoji="📍",
        style=discord.ButtonStyle.primary
    )
    async def add_location(self, interaction, button):
        if self.completed:
            await interaction.response.send_message(
                "Diese Planung wurde bereits abgeschlossen.",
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

    async def finish(self, interaction, url):
        if self.completed or self.is_finished():
            await interaction.response.send_message(
                "Diese Planung ist nicht mehr verfügbar.",
                ephemeral=True
            )
            return

        self.completed = True
        self.event_data["location_url"] = url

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
        label="Standortlink",
        placeholder="https://maps.google.com/...",
        max_length=2000,
        required=True
    )

    async def on_submit(self, interaction):
        url = self.location_url.value.strip()

        try:
            parsed = urlsplit(url)

            valid = (
                parsed.scheme in ("https", "http")
                and bool(parsed.hostname)
                and not parsed.username
                and not parsed.password
                and not any(c.isspace() for c in url)
            )

        except ValueError:
            valid = False

        if not valid:
            await interaction.response.send_message(
                "Bitte gib einen gültigen HTTP- "
                "oder HTTPS-Link ein.",
                ephemeral=True
            )
            return

        await self.parent_view.finish(interaction, url)
