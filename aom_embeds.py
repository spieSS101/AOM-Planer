
from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

import discord


BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")

MAX_SELECT_OPTIONS = 25
MAX_MESSAGE_COMPONENTS = 40
MAX_MESSAGE_TEXT = 4000

CLEAR_VOTES_VALUE = "__clear_votes__"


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
    "other": "🥤 Sonstiges & Softdrinks"
}


def format_date(date_string):

    try:

        parsed = datetime.strptime(
            date_string,
            "%d.%m.%Y"
        )

    except ValueError:

        return discord.utils.escape_markdown(
            date_string
        )

    return (
        f"{WEEKDAYS[parsed.weekday()]}, "
        f"{date_string}"
    )


def date_sort_key(value):

    try:

        return (
            0,
            datetime.strptime(value, "%d.%m.%Y")
        )

    except ValueError:

        return (1, datetime.max)


def date_button_key(value):

    try:

        datetime.strptime(
            value,
            "%d.%m.%Y"
        )

        if len(value) <= 10:
            return value

    except ValueError:

        pass

    return sha256(
        value.encode("utf-8")
    ).hexdigest()[:32]


def get_deletion_date(event_data):

    from aom_cleanup import get_expiration_date

    return get_expiration_date(
        event_data
    ).astimezone(BERLIN_TIMEZONE)


def validate_layout_limits(layout):

    component_count = sum(
        1 for _ in layout.walk_children()
    )

    if component_count > MAX_MESSAGE_COMPONENTS:

        raise ValueError(
            f"Das Komponentenlimit wurde überschritten "
            f"({component_count}/{MAX_MESSAGE_COMPONENTS})."
        )

    text_length = sum(
        len(item.content)
        for item in layout.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    )

    if text_length > MAX_MESSAGE_TEXT:

        raise ValueError(
            f"Das Textlimit der Veranstaltung "
            f"wurde überschritten "
            f"({text_length}/{MAX_MESSAGE_TEXT} Zeichen). "
            "Bitte kürze oder entferne bestehende Inhalte."
        )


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

        self.page = 0
        self.page_count = 1

        self.container = discord.ui.Container(
            accent_colour=discord.Colour.dark_teal()
        )

        self.add_item(self.container)

        self.build_header()
        self.build_dates()
        self.build_attendance()
        self.build_wishes()
        self.build_management()
        self.build_footer()

    def add_text(self, content):

        self.container.add_item(
            discord.ui.TextDisplay(content)
        )

    def add_separator(
        self,
        large=False,
        visible=True
    ):

        self.container.add_item(
            discord.ui.Separator(
                visible=visible,
                spacing=(
                    discord.SeparatorSpacing.large
                    if large
                    else discord.SeparatorSpacing.small
                )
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
            event.get("time")
            or "Noch nicht festgelegt"
        )

        location = discord.utils.escape_markdown(
            event["location"]
        )

        location_button = discord.ui.Button(
            label=(
                "Standort bearbeiten"
                if event.get("location_url")
                else "Standortlink hinzufügen"
            ),
            emoji="📍",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:location:edit:{self.event_id}"
            )
        )

        async def location_callback(interaction):

            from aom_location_edit import (
                open_location_modal
            )

            await open_location_modal(
                self.planer,
                interaction,
                self.event_id
            )

        location_button.callback = location_callback

        self.container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(
                    f"# {name}\n{description}"
                ),
                accessory=location_button
            )
        )

        time_content = (
            f"**🕒 Uhrzeit:** {event_time}"
        )

        location_content = (
            f"**📍 Ort:** {location}"
        )

        google_url = event.get("google_maps")
        apple_url = event.get("apple_maps")

        if google_url and apple_url:

            self.container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        time_content
                    ),
                    accessory=discord.ui.Button(
                        label="Google Maps",
                        style=discord.ButtonStyle.link,
                        url=google_url
                    )
                )
            )

            self.container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        location_content
                    ),
                    accessory=discord.ui.Button(
                        label="Apple Karten",
                        style=discord.ButtonStyle.link,
                        url=apple_url
                    )
                )
            )

        elif google_url or apple_url:

            self.container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"{time_content}\n"
                        f"{location_content}"
                    ),
                    accessory=discord.ui.Button(
                        label=(
                            "Google Maps"
                            if google_url
                            else "Apple Karten"
                        ),
                        style=discord.ButtonStyle.link,
                        url=google_url or apple_url
                    )
                )
            )

        else:

            self.add_text(
                f"{time_content}\n"
                f"{location_content}"
            )

    def build_dates(self):

        self.add_separator()

        dates = sorted(
            self.event_data["dates"],
            key=date_sort_key
        )

        if not dates:

            self.add_text(
                "## 📅 Terminabstimmung\n"
                "*Keine Terminvorschläge vorhanden.*"
            )

            return

        date_votes = self.event_data.get(
            "date_votes", {}
        )

        lines = []
        options = []
        date_mapping = {}

        for date in dates:

            votes = len(
                date_votes.get(date, [])
            )

            formatted = format_date(date)

            lines.append(
                f"**{formatted}** · 👍 {votes}"
            )

            key = date_button_key(date)

            date_mapping[key] = date

            try:

                parsed = datetime.strptime(
                    date,
                    "%d.%m.%Y"
                )

                option_label = (
                    f"{WEEKDAYS[parsed.weekday()]}, "
                    f"{date}"
                )

            except ValueError:

                option_label = date

            options.append(
                discord.SelectOption(
                    label=option_label[:100],
                    value=key,
                    description=f"{votes} Stimmen"
                )
            )

        options.append(
            discord.SelectOption(
                label="Eigene Stimmen zurücknehmen",
                value=CLEAR_VOTES_VALUE,
                description=(
                    "Entfernt deine Stimmen für alle Termine"
                ),
                emoji="↩️"
            )
        )

        self.add_text(
            "## 📅 Terminabstimmung\n"
            + "\n".join(lines)
        )

        select = discord.ui.Select(
            placeholder="Termine auswählen",
            min_values=1,
            max_values=len(options),
            options=options,
            custom_id=(
                f"aom:select:dates:{self.event_id}"
            )
        )

        async def callback(interaction):

            from aom_votes import set_date_votes

            values = list(select.values)

            if CLEAR_VOTES_VALUE in values:

                selected_dates = []

            else:

                selected_dates = [
                    date_mapping[value]
                    for value in values
                    if value in date_mapping
                ]

            await set_date_votes(
                self.planer,
                interaction,
                self.event_id,
                selected_dates
            )

        select.callback = callback

        self.container.add_item(
            discord.ui.ActionRow(select)
        )

    def build_attendance(self):

        self.add_separator()

        self.add_text(
            "## 👥 Teilnahme"
        )

        attendees = self.event_data.get(
            "attendees", []
        )

        declined = self.event_data.get(
            "declined", []
        )

        attendance_button = discord.ui.Button(
            label=f"Zusagen · {len(attendees)}",
            emoji="✅",
            style=discord.ButtonStyle.success,
            custom_id=(
                f"aom:attendance:{self.event_id}"
            )
        )

        decline_button = discord.ui.Button(
            label=f"Absagen · {len(declined)}",
            emoji="❌",
            style=discord.ButtonStyle.danger,
            custom_id=(
                f"aom:decline:{self.event_id}"
            )
        )

        participants_button = discord.ui.Button(
            label="Teilnehmer anzeigen",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:participants:{self.event_id}"
            )
        )

        async def attendance_callback(interaction):

            from aom_attendance import toggle_attendance

            await toggle_attendance(
                self.planer,
                interaction,
                self.event_id
            )

        async def decline_callback(interaction):

            from aom_attendance import toggle_decline

            await toggle_decline(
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
        decline_button.callback = decline_callback
        participants_button.callback = participants_callback

        self.container.add_item(
            discord.ui.ActionRow(
                attendance_button,
                decline_button,
                participants_button
            )
        )

    def build_wishes(self):

        self.add_separator()

        self.add_text(
            "## 🛒 Was wird benötigt?"
        )

        for index, category in enumerate(
            WISH_CATEGORIES
        ):

            if index != 0:

                self.add_separator()

            self.build_category(category)

    def build_category(self, category):

        wishes = self.event_data.get(
            "wishes", {}
        ).get(category, [])

        sorted_wishes = sorted(
            wishes,
            key=lambda wish: -len(
                wish.get("votes", [])
            )
        )

        add_button = discord.ui.Button(
            label="Wunsch hinzufügen",
            style=discord.ButtonStyle.success,
            custom_id=(
                f"aom:add:{self.event_id}:{category}"
            )
        )

        async def add_callback(interaction):

            await self.planer.open_wish_modal(
                interaction,
                self.event_id,
                category
            )

        add_button.callback = add_callback

        lines = []
        options = []

        for wish in sorted_wishes:

            name = discord.utils.escape_markdown(
                wish["name"]
            )

            votes = len(
                wish.get("votes", [])
            )

            lines.append(
                f"**{name}**  👍 {votes}"
            )

            if len(options) < MAX_SELECT_OPTIONS:

                options.append(
                    discord.SelectOption(
                        label=wish["name"][:100],
                        value=str(wish["wish_id"]),
                        description=f"{votes} Stimmen"
                    )
                )

        heading = (
            f"### {WISH_CATEGORIES[category]}"
        )

        if lines:

            content = (
                heading + "\n" + "\n".join(lines)
            )

        else:

            content = (
                heading
                + "\n*Noch keine Wünsche vorhanden.*"
            )

        self.container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(content),
                accessory=add_button
            )
        )

        if not sorted_wishes:

            return

        if len(options) < MAX_SELECT_OPTIONS:

            options.append(
                discord.SelectOption(
                    label="Eigene Stimmen zurücknehmen",
                    value=CLEAR_VOTES_VALUE,
                    description=(
                        "Entfernt deine Stimmen "
                        "in dieser Kategorie"
                    ),
                    emoji="↩️"
                )
            )

        select = discord.ui.Select(
            placeholder="Wünsche auswählen",
            min_values=0,
            max_values=len(options),
            options=options,
            custom_id=(
                f"aom:select:wishes:"
                f"{self.event_id}:{category}"
            )
        )

        async def select_callback(interaction):

            from aom_votes import set_wish_votes

            values = list(select.values)

            if CLEAR_VOTES_VALUE in values:

                values = []

            await set_wish_votes(
                self.planer,
                interaction,
                self.event_id,
                category,
                values
            )

        select.callback = select_callback

        self.container.add_item(
            discord.ui.ActionRow(select)
        )

    def build_management(self):

        votes_button = discord.ui.Button(
            label="Stimmen",
            emoji="👥",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:votes:{self.event_id}"
            )
        )

        wishes_button = discord.ui.Button(
            label="Wünsche verwalten",
            emoji="⚙️",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:wishes:{self.event_id}"
            )
        )

        time_button = discord.ui.Button(
            label="Uhrzeit bearbeiten",
            emoji="🕒",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:time:{self.event_id}"
            )
        )

        delete_button = discord.ui.Button(
            label="Event löschen",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            custom_id=(
                f"aom:management:delete:{self.event_id}"
            )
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

    layout = AOMEventLayout(
        planer,
        event_data,
        page=0
    )

    validate_layout_limits(layout)

    return layout
