from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

import discord


BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")

MAX_COMPONENTS = 40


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


def count_components(item):

    count = 1

    for child in getattr(item, "children", []):

        count += count_components(child)

    accessory = getattr(item, "accessory", None)

    if accessory is not None:

        count += count_components(accessory)

    return count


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

        self.page = page
        self.page_count = 1

        self.container = discord.ui.Container(
            accent_colour=discord.Colour.dark_teal()
        )

        self.add_item(self.container)

    def component_count(self):

        return count_components(
            self.container
        )

    def add_component(self, component):

        self.container.add_item(
            component
        )


class AOMEventBuilder:

    def __init__(self, planer, event_data):

        self.planer = planer
        self.event_data = event_data
        self.event_id = event_data["event_id"]

        self.layouts = []

        self.current_layout = None

        self.new_layout()

    def new_layout(self):

        layout = AOMEventLayout(
            self.planer,
            self.event_data,
            page=len(self.layouts)
        )

        self.layouts.append(layout)

        self.current_layout = layout

        if len(self.layouts) > 1:

            name = discord.utils.escape_markdown(
                self.event_data["name"]
            )

            layout.add_component(
                discord.ui.TextDisplay(
                    f"-# {name} – Fortsetzung"
                )
            )

        return layout

    def add_component(self, component):

        self.add_group([component])

    def add_group(self, components):

        required = sum(
            count_components(component)
            for component in components
        )

        if required > MAX_COMPONENTS - 2:

            raise ValueError(
                "Komponentengruppe ist zu groß."
            )

        if (
            self.current_layout.component_count()
            + required
            > MAX_COMPONENTS
        ):

            self.new_layout()

        for component in components:

            self.current_layout.add_component(
                component
            )

    def text(self, content):

        return discord.ui.TextDisplay(
            content
        )

    def separator(
        self,
        large=False,
        visible=True
    ):

        return discord.ui.Separator(
            visible=visible,
            spacing=(
                discord.SeparatorSpacing.large
                if large
                else discord.SeparatorSpacing.small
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

        self.add_component(
            self.text(
                f"# {name}\n"
                f"{description}"
            )
        )

        self.add_component(
            self.separator(
                large=True,
                visible=False
            )
        )

        content = (
            f"**🕒 Uhrzeit:** {event_time}\n"
            f"**📍 Ort:** {location}"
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

        if links:

            content += (
                "\n" + " | ".join(links)
            )

        self.add_component(
            self.text(content)
        )

    def create_date_section(self, date):

        votes = self.event_data.get(
            "date_votes", {}
        ).get(date, [])

        button = discord.ui.Button(
            label=str(len(votes)),
            emoji="👍",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:date:{self.event_id}:"
                f"{date_button_key(date)}"
            )
        )

        async def callback(interaction):

            await self.planer.toggle_date_vote(
                interaction,
                self.event_id,
                date
            )

        button.callback = callback

        return discord.ui.Section(
            self.text(
                format_date(date)
            ),
            accessory=button
        )

    def build_dates(self):

        dates = sorted(
            self.event_data["dates"],
            key=date_sort_key
        )

        heading = [
            self.separator(large=True),
            self.text(
                "**📅 Terminabstimmung**"
            )
        ]

        if not dates:

            self.add_group(
                heading + [
                    self.text(
                        "*Keine Terminvorschläge*"
                    )
                ]
            )

            return

        self.add_group(
            heading + [
                self.create_date_section(
                    dates[0]
                )
            ]
        )

        for date in dates[1:]:

            self.add_group([
                self.separator(),
                self.create_date_section(date)
            ])

    def build_attendance(self):

        attendees = self.event_data.get(
            "attendees", []
        )

        attendance_button = discord.ui.Button(
            label=f"Zusagen · {len(attendees)}",
            emoji="✅",
            style=discord.ButtonStyle.success,
            custom_id=(
                f"aom:attendance:{self.event_id}"
            )
        )

        participants_button = discord.ui.Button(
            label="Teilnehmer anzeigen",
            emoji="👥",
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

        async def participants_callback(interaction):

            from aom_attendance import show_attendees

            await show_attendees(
                self.planer,
                interaction,
                self.event_id
            )

        attendance_button.callback = (
            attendance_callback
        )

        participants_button.callback = (
            participants_callback
        )

        self.add_group([
            self.separator(large=True),

            self.text(
                "**👥 Teilnahme**"
            ),

            discord.ui.ActionRow(
                attendance_button,
                participants_button
            )
        ])

    def create_category_section(self, category):

        button = discord.ui.Button(
            label="+",
            style=discord.ButtonStyle.success,
            custom_id=(
                f"aom:add:{self.event_id}:{category}"
            )
        )

        async def callback(interaction):

            await self.planer.open_wish_modal(
                interaction,
                self.event_id,
                category
            )

        button.callback = callback

        return discord.ui.Section(
            self.text(
                f"## {WISH_CATEGORIES[category]}"
            ),
            accessory=button
        )

    def create_wish_section(self, category, wish):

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
            custom_id=(
                f"aom:wish:{self.event_id}:{wish_id}"
            )
        )

        async def callback(interaction):

            await self.planer.toggle_wish_vote(
                interaction,
                self.event_id,
                category,
                wish_id
            )

        button.callback = callback

        return discord.ui.Section(
            self.text(name),
            accessory=button
        )

    def build_wishes(self):

        for index, category in enumerate(
            WISH_CATEGORIES
        ):

            wishes = self.event_data.get(
                "wishes", {}
            ).get(category, [])

            sorted_wishes = sorted(
                wishes,
                key=lambda wish: -len(
                    wish.get("votes", [])
                )
            )

            group = []

            if index == 0:

                group.extend([
                    self.separator(large=True),

                    self.text(
                        "## 🛒 Was wird benötigt?"
                    ),

                    self.separator(
                        large=True,
                        visible=False
                    )
                ])

            else:

                group.append(
                    self.separator(large=True)
                )

            group.append(
                self.create_category_section(
                    category
                )
            )

            if sorted_wishes:

                group.append(
                    self.create_wish_section(
                        category,
                        sorted_wishes[0]
                    )
                )

            self.add_group(group)

            for wish in sorted_wishes[1:]:

                components = [
                    self.separator(),

                    self.create_wish_section(
                        category,
                        wish
                    )
                ]

                required = sum(
                    count_components(component)
                    for component in components
                )

                if (
                    self.current_layout.component_count()
                    + required
                    > MAX_COMPONENTS
                ):

                    self.new_layout()

                    self.add_component(
                        self.text(
                            f"## {WISH_CATEGORIES[category]}"
                        )
                    )

                    self.add_component(
                        self.create_wish_section(
                            category,
                            wish
                        )
                    )

                else:

                    self.add_group(components)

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

        deletion_date = get_deletion_date(
            self.event_data
        )

        creator_id = self.event_data["creator_id"]

        self.add_group([
            self.separator(large=True),

            discord.ui.ActionRow(
                votes_button,
                wishes_button
            ),

            discord.ui.ActionRow(
                time_button,
                delete_button
            ),

            self.text(
                f"-# Erstellt von <@{creator_id}>\n"
                f"-# Automatische Löschung: "
                f"{deletion_date.strftime('%d.%m.%Y, %H:%M Uhr')}"
            )
        ])

    def build(self):

        self.build_header()

        self.build_dates()

        self.build_attendance()

        self.build_wishes()

        self.build_management()

        for index, layout in enumerate(
            self.layouts
        ):

            layout.page = index

            layout.page_count = len(
                self.layouts
            )

        return self.layouts


def create_event_layouts(
    planer,
    event_data
):

    builder = AOMEventBuilder(
        planer,
        event_data
    )

    return builder.build()


def create_event_layout(
    planer,
    event_data,
    page=0
):

    layouts = create_event_layouts(
        planer,
        event_data
    )

    page = max(
        0,
        min(page, len(layouts) - 1)
    )

    return layouts[page]
