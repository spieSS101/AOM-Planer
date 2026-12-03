from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

import discord

from aom_cleanup import get_expiration_date


BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")


WEEKDAYS = (
    "Montag",
    "Dienstag",
    "Mittwoch",
    "Donnerstag",
    "Freitag",
    "Samstag",
    "Sonntag"
)


WISH_CATEGORIES = {
    "alcohol": "🍺 Alkohol",
    "food": "🍕 Essen & Snacks",
    "other": "🥤 Sonstiges & alkoholfreie Getränke"
}


def format_date(date_string):

    try:
        parsed = datetime.strptime(date_string, "%d.%m.%Y")
    except ValueError:
        return discord.utils.escape_markdown(date_string)

    return f"{WEEKDAYS[parsed.weekday()]}, {date_string}"


def date_sort_key(value):

    try:
        return (0, datetime.strptime(value, "%d.%m.%Y"))
    except ValueError:
        return (1, datetime.max)


def date_button_key(value):

    try:
        datetime.strptime(value, "%d.%m.%Y")
        if len(value) <= 10:
            return value
    except ValueError:
        pass

    return sha256(value.encode("utf-8")).hexdigest()[:32]


def get_deletion_date(event_data):

    return get_expiration_date(
        event_data
    ).astimezone(BERLIN_TIMEZONE)


class AOMEventLayout(discord.ui.LayoutView):

    def __init__(
        self,
        planer,
        event_data,
        page=0
    ):

        super().__init__(timeout=None)

        self.planer = planer
        self.event_data = event_data
        self.event_id = event_data["event_id"]

        self.entries = self.build_entries()

        self.page_size = 4

        self.page_count = max(
            1,
            (
                len(self.entries)
                + self.page_size - 1
            ) // self.page_size
        )

        self.page = max(
            0,
            min(page, self.page_count - 1)
        )

        self.container = discord.ui.Container(
            accent_colour=discord.Colour.dark_teal()
        )

        self.add_item(self.container)

        self.build_header()
        self.build_attendance()
        self.build_content()
        self.build_footer()

    def add_text(self, content):

        self.container.add_item(
            discord.ui.TextDisplay(content)
        )

    def add_separator(self):

        self.container.add_item(
            discord.ui.Separator(
                visible=True,
                spacing=discord.SeparatorSpacing.small
            )
        )

    def build_header(self):

        event = self.event_data

        name = discord.utils.escape_markdown(
            event["name"]
        )

        description = discord.utils.escape_markdown(
            event["description"]
        )

        event_time = discord.utils.escape_markdown(
            event.get("time") or "Noch nicht festgelegt"
        )

        location = discord.utils.escape_markdown(
            event["location"]
        )

        links = []

        if event.get("google_maps"):

            links.append(
                f'[Google Maps]({event["google_maps"]})'
            )

        if event.get("apple_maps"):

            links.append(
                f'[Apple Karten]({event["apple_maps"]})'
            )

        content = (
            f"# {name}\n"
            f"{description}\n\n"
            f"**🕒 Uhrzeit:** {event_time}\n"
            f"**📍 Ort:** {location}"
        )

        if links:

            content += "\n" + " | ".join(links)

        self.add_text(content)

        self.add_separator()

    def build_attendance(self):

        attendees = self.event_data.get(
            "attendees", []
        )

        self.add_text(
            "**👥 Teilnahme**"
        )

        attendance_button = discord.ui.Button(
            label=f"Zusagen · {len(attendees)}",
            emoji="✅",
            style=discord.ButtonStyle.success,
            custom_id=f"aom:attendance:{self.event_id}"
        )

        participants_button = discord.ui.Button(
            label="Teilnehmer anzeigen",
            emoji="👥",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:participants:{self.event_id}"
        )

        async def attendance_callback(interaction):

            from aom_attendance import toggle_attendance

            await toggle_attendance(
                self.planer,
                interaction,
                self.event_id
            )

        async def participants_callback(interaction):

            from aom_attendance import show_attendees

            await show_attendees(
                self.planer,
                interaction,
                self.event_id
            )

        attendance_button.callback = attendance_callback

        participants_button.callback = participants_callback

        self.container.add_item(
            discord.ui.ActionRow(
                attendance_button,
                participants_button
            )
        )

        self.add_separator()

    def build_entries(self):

        entries = []

        dates = sorted(
            self.event_data["dates"],
            key=date_sort_key
        )

        for date in dates:

            entries.append(
                ("date", None, date)
            )

        for category in WISH_CATEGORIES:

            entries.append(
                ("category", category, None)
            )

            wishes = self.event_data.get(
                "wishes", {}
            ).get(category, [])

            sorted_wishes = sorted(
                wishes,
                key=lambda wish: -len(
                    wish.get("votes", [])
                )
            )

            for wish in sorted_wishes:

                entries.append(
                    ("wish", category, wish)
                )

        return entries

    def add_date(self, date):

        votes = self.event_data.get(
            "date_votes", {}
        ).get(date, [])

        button = discord.ui.Button(
            label=str(len(votes)),
            emoji="👍",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:date:{self.event_id}:{date_button_key(date)}"
        )

        async def callback(interaction):

            await self.planer.toggle_date_vote(
                interaction,
                self.event_id,
                date
            )

        button.callback = callback

        self.container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    format_date(date)
                ),
                accessory=button
            )
        )

    def add_category(self, category):

        button = discord.ui.Button(
            label="+",
            style=discord.ButtonStyle.success,
            custom_id=f"aom:add:{self.event_id}:{category}"
        )

        async def callback(interaction):

            await self.planer.open_wish_modal(
                interaction,
                self.event_id,
                category
            )

        button.callback = callback

        self.container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"**{WISH_CATEGORIES[category]}**"
                ),
                accessory=button
            )
        )

    def add_wish(self, category, wish):

        name = discord.utils.escape_markdown(
            wish["name"]
        )

        wish_id = wish["wish_id"]

        button = discord.ui.Button(
            label=str(
                len(wish.get("votes", []))
            ),
            emoji="👍",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:wish:{self.event_id}:{wish_id}"
        )

        async def callback(interaction):

            await self.planer.toggle_wish_vote(
                interaction,
                self.event_id,
                category,
                wish_id
            )

        button.callback = callback

        self.container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(name),
                accessory=button
            )
        )

    def build_content(self):

        start = self.page * self.page_size

        end = start + self.page_size

        visible_entries = self.entries[start:end]

        previous_type = None
        previous_category = None

        for entry_type, category, value in visible_entries:

            if entry_type == "date":

                if previous_type is None:

                    self.add_text(
                        "**📅 Terminabstimmung**"
                    )

                elif previous_type == "date":

                    self.add_separator()

                self.add_date(value)

            elif entry_type == "category":

                if previous_type is not None:

                    self.add_separator()

                self.add_category(category)

            elif entry_type == "wish":

                if previous_category != category:

                    self.add_category(category)

                elif previous_type == "wish":

                    self.add_separator()

                self.add_wish(category, value)

            previous_type = entry_type

            previous_category = category

    def build_navigation(self):

        if self.page_count <= 1:
            return

        self.add_text(
            f"-# Seite {self.page + 1} "
            f"von {self.page_count}"
        )

        previous_button = discord.ui.Button(
            emoji="◀️",
            style=discord.ButtonStyle.secondary,
            disabled=self.page == 0,
            custom_id=f"aom:prev:{self.event_id}"
        )

        next_button = discord.ui.Button(
            emoji="▶️",
            style=discord.ButtonStyle.secondary,
            disabled=self.page >= self.page_count - 1,
            custom_id=f"aom:next:{self.event_id}"
        )

        async def previous_callback(interaction):

            await self.planer.change_event_page(
                interaction,
                self.event_id,
                self.page - 1
            )

        async def next_callback(interaction):

            await self.planer.change_event_page(
                interaction,
                self.event_id,
                self.page + 1
            )

        previous_button.callback = previous_callback

        next_button.callback = next_callback

        self.container.add_item(
            discord.ui.ActionRow(
                previous_button,
                next_button
            )
        )

    def build_management(self):

        votes_button = discord.ui.Button(
            label="Stimmen",
            emoji="👥",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:management:votes:{self.event_id}"
        )

        wishes_button = discord.ui.Button(
            label="Wünsche verwalten",
            emoji="⚙️",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:management:wishes:{self.event_id}"
        )

        time_button = discord.ui.Button(
            label="Uhrzeit bearbeiten",
            emoji="🕒",
            style=discord.ButtonStyle.secondary,
            custom_id=f"aom:management:time:{self.event_id}"
        )

        delete_button = discord.ui.Button(
            label="Event löschen",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            custom_id=f"aom:management:delete:{self.event_id}"
        )

        async def votes_callback(interaction):

            from aom_management import show_votes

            await show_votes(
                self.planer,
                interaction,
                self.event_id
            )

        async def wishes_callback(interaction):

            from aom_management import open_wish_management

            await open_wish_management(
                self.planer,
                interaction,
                self.event_id
            )

        async def time_callback(interaction):

            from aom_time import open_time_modal

            await open_time_modal(
                self.planer,
                interaction,
                self.event_id
            )

        async def delete_callback(interaction):

            from aom_management import open_event_delete

            await open_event_delete(
                self.planer,
                interaction,
                self.event_id
            )

        votes_button.callback = votes_callback

        wishes_button.callback = wishes_callback

        time_button.callback = time_callback

        delete_button.callback = delete_callback

        self.container.add_item(
            discord.ui.ActionRow(
                votes_button,
                wishes_button,
                time_button,
                delete_button
            )
        )

    def build_footer(self):

        self.add_separator()

        self.build_navigation()

        self.build_management()

        deletion_date = get_deletion_date(
            self.event_data
        )

        creator_id = self.event_data["creator_id"]

        self.add_text(
            f"-# Erstellt von <@{creator_id}>\n"
            f"-# Automatische Löschung: "
            f"{deletion_date.strftime('%d.%m.%Y, %H:%M Uhr')}"
        )


def create_event_layout(
    planer,
    event_data,
    page=0
):

    return AOMEventLayout(
        planer,
        event_data,
        page
    )
