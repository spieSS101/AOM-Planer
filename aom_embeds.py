
from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo
from copy import deepcopy

import discord

from aom_threads import (
    get_thread_url,
    is_managed_event
)

from aom_permissions import can_access_event


BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")

MAX_SELECT_OPTIONS = 25
MAX_MESSAGE_COMPONENTS = 40
MAX_MESSAGE_TEXT = 4000

CLEAR_VOTES_VALUE = "__clear_votes__"


# ============================================================
# DESIGN UND FESTE ABSTÄNDE
# ============================================================

SMALL_SPACE = "\n\n"
MEDIUM_SPACE = "\n\u200b\n"
LARGE_SPACE = "\n\u200b\n\u200b\n"
EXTRA_LARGE_SPACE = "\n\u200b\n\u200b\n\u200b\n"

WISH_LINE_SPACE = "\n-# \u200b\n"

EVENT_COLOR = discord.Colour.dark_teal()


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


# ============================================================
# DATUMSFUNKTIONEN
# ============================================================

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


# ============================================================
# ZUGRIFF AUF DIE PLANUNGSÜBERSICHT
# ============================================================

def get_interaction_event(
    planer,
    interaction,
    event_id,
    require_event_message=True
):

    event = planer.events.get(event_id)

    if event is None:

        return None

    if (
        interaction.channel_id
        not in planer.channel_ids
        or interaction.channel_id
        != event.get("channel_id")
    ):

        return None

    if is_managed_event(event):

        if event.get("status") != "active":

            return None

        if (
            interaction.guild_id
            != event.get("guild_id")
            or interaction.channel_id
            != event.get("thread_id")
        ):

            return None

    if not can_access_event(
        interaction.user,
        event
    ):

        return None

    request = event.get(
        "delete_request"
    ) or {}

    if request.get("status") == "processing":

        return None

    if require_event_message:

        message = interaction.message

        if (
            message is None
            or message.id != event.get("message_id")
            or planer.bot.user is None
            or message.author.id != planer.bot.user.id
            or planer.is_start_message(message)
        ):

            return None

    return event


# ============================================================
# DISCORD-KOMPONENTENLIMIT
# ============================================================

def validate_layout_limits(layout):

    component_count = layout.total_children_count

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
            "Das Textlimit der Veranstaltung "
            "wurde überschritten "
            f"({text_length}/{MAX_MESSAGE_TEXT} Zeichen). "
            "Bitte kürze oder entferne bestehende Inhalte."
        )


# ============================================================
# PRIVATE STIMMENRÜCKNAHME
# ============================================================

class AOMClearVotesView(discord.ui.View):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        categories
    ):

        super().__init__(timeout=300)

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id

        self.allowed_categories = set(categories)

        options = [
            discord.SelectOption(
                label=WISH_CATEGORIES[category],
                value=category
            )
            for category in categories
        ]

        self.select = discord.ui.Select(
            placeholder="Stimmen zurücknehmen",
            min_values=1,
            max_values=len(options),
            options=options
        )

        self.select.callback = self.clear_votes

        self.add_item(self.select)

    async def interaction_check(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Dieses Menü gehört einem anderen Nutzer.",
                ephemeral=True
            )

            return False

        event = get_interaction_event(
            self.planer,
            interaction,
            self.event_id,
            require_event_message=False
        )

        if event is None:

            await interaction.response.send_message(
                "Diese Abstimmung ist nicht mehr verfügbar.",
                ephemeral=True
            )

            return False

        return True

    async def clear_votes(self, interaction):

        from aom_storage import AOMStorageError
        from aom_location_edit import get_event_channel

        categories = list(self.select.values)

        await interaction.response.defer(
            thinking=False
        )

        async with self.planer.event_lock:

            event = get_interaction_event(
                self.planer,
                interaction,
                self.event_id,
                require_event_message=False
            )

            if (
                event is None
                or interaction.user.id != self.user_id
                or not categories
                or any(
                    category not in WISH_CATEGORIES
                    or category not in self.allowed_categories
                    for category in categories
                )
            ):

                await interaction.followup.send(
                    "Diese Abstimmung ist nicht mehr verfügbar.",
                    ephemeral=True
                )

                return

            previous_data = deepcopy(event)

            for category in categories:

                wishes = event.get(
                    "wishes", {}
                ).get(category, [])

                for wish in wishes:

                    wish["votes"] = [
                        voter
                        for voter in wish.get("votes", [])
                        if voter != self.user_id
                    ]

            try:

                layout = create_event_layout(
                    self.planer,
                    event
                )

                channel = await get_event_channel(
                    self.planer,
                    event
                )

                message = await channel.fetch_message(
                    event["message_id"]
                )

                if (
                    self.planer.bot.user is None
                    or message.author.id
                    != self.planer.bot.user.id
                    or message.channel.id
                    != event["channel_id"]
                    or self.planer.is_start_message(message)
                ):

                    raise ValueError(
                        "Ungültige Veranstaltungsnachricht."
                    )

                self.planer.save_events()

            except (
                discord.HTTPException,
                AOMStorageError,
                ValueError,
                TypeError,
                KeyError
            ):

                event.clear()
                event.update(previous_data)

                await interaction.followup.send(
                    "Deine Stimmen konnten nicht "
                    "zurückgenommen werden.",
                    ephemeral=True
                )

                return

            try:

                await message.edit(
                    view=layout,
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

            except (
                discord.HTTPException,
                ValueError
            ):

                await interaction.followup.send(
                    "Deine Stimmen wurden zurückgenommen, "
                    "aber die öffentliche Übersicht konnte "
                    "nicht aktualisiert werden.",
                    ephemeral=True
                )

                return

        self.stop()

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            pass


# ============================================================
# ÖFFENTLICHE VERANSTALTUNGSANSICHT
# ============================================================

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
            accent_colour=EVENT_COLOR
        )

        self.add_item(self.container)

        # Verfügbare Komponenten berechnen.
        # Dekorative Abstände nur reduzieren,
        # wenn das Discord-Limit erreicht wird.

        base = (
            1
            + 1
            + 2
            + int(bool(event_data.get("google_maps")))
            + int(bool(event_data.get("apple_maps")))
            + (3 if get_thread_url(event_data) else 0)
            + 1
            + (2 if event_data.get("dates") else 0)
            + 5
            + 1
            + 9
            + 2 * sum(
                bool(
                    event_data.get("wishes", {}).get(category)
                )
                for category in WISH_CATEGORIES
            )
            + 5
            + 1
        )

        spare = MAX_MESSAGE_COMPONENTS - base

        self.category_spacing = spare >= 2

        self.management_spacing = (
            spare >= 3 or spare == 1
        )

        self.build_header()
        self.build_location()
        self.build_dates()
        self.build_attendance()
        self.build_wishes()
        self.build_management()
        self.build_footer()

    # ========================================================
    # ZENTRALE INTERAKTIONSBERECHTIGUNG
    # ========================================================

    async def interaction_check(self, interaction):

        event = get_interaction_event(
            self.planer,
            interaction,
            self.event_id,
            require_event_message=True
        )

        if event is None:

            await interaction.response.send_message(
                "Diese Veranstaltung ist nicht verfügbar "
                "oder du besitzt keine Zugriffsberechtigung.",
                ephemeral=True
            )

            return False

        return True

    # ========================================================
    # DESIGN-HILFSFUNKTIONEN
    # ========================================================

    def add_text(self, content):

        self.container.add_item(
            discord.ui.TextDisplay(content)
        )

    def add_space(self, large=False):

        self.container.add_item(
            discord.ui.Separator(
                visible=False,
                spacing=(
                    discord.SeparatorSpacing.large
                    if large
                    else discord.SeparatorSpacing.small
                )
            )
        )

    # ========================================================
    # NAME UND BESCHREIBUNG
    # ========================================================

    def build_header(self):

        event = self.event_data

        name = discord.utils.escape_markdown(
            event["name"]
        )

        description = discord.utils.escape_markdown(
            event["description"]
        )

        description_lines = [
            f"### {line}" if line.strip() else "\u200b"
            for line in description.splitlines()
        ]

        formatted_description = "\n".join(
            description_lines
        )

        self.add_text(
            f"# {name}"
            + SMALL_SPACE
            + formatted_description
            + "\n\u200b"
        )

    # ========================================================
    # KARTENLINKS UND STANDORTBEARBEITUNG
    # ========================================================

    def build_location(self):

        event = self.event_data

        google_url = event.get("google_maps")
        apple_url = event.get("apple_maps")

        buttons = []

        if google_url:

            google_button = discord.ui.Button(
                label="Google Maps",
                style=discord.ButtonStyle.link,
                url=google_url
            )

            buttons.append(google_button)

        if apple_url:

            apple_button = discord.ui.Button(
                label="Apple Karten",
                style=discord.ButtonStyle.link,
                url=apple_url
            )

            buttons.append(apple_button)

        location_button = discord.ui.Button(
            label=(
                "Standort bearbeiten"
                if event.get("location_url")
                else "Standortlink hinzufügen"
            ),
            style=(
                discord.ButtonStyle.secondary
                if event.get("location_url")
                else discord.ButtonStyle.danger
            ),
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

        buttons.append(location_button)

        self.container.add_item(
            discord.ui.ActionRow(*buttons)
        )

    # ========================================================
    # VERANSTALTUNGSCHAT
    # ========================================================

    def build_thread(self):

        # Bei neuen Veranstaltungen führt der Link
        # zum übergeordneten Veranstaltungs-TC.
        #
        # Bei alten Veranstaltungen führt er weiterhin
        # zum bisherigen Chat-Thread.

        chat_url = get_thread_url(
            self.event_data
        )

        if not chat_url:

            return

        chat_button = discord.ui.Button(
            label="Chat öffnen",
            style=discord.ButtonStyle.link,
            url=chat_url
        )

        self.container.add_item(
            discord.ui.ActionRow(
                chat_button
            )
        )

    # ========================================================
    # ORT, CHAT UND TERMINABSTIMMUNG
    # ========================================================

    def build_dates(self):

        dates = sorted(
            self.event_data["dates"],
            key=date_sort_key
        )

        location = discord.utils.escape_markdown(
            self.event_data["location"]
        )

        chat_url = get_thread_url(
            self.event_data
        )

        if chat_url:

            self.add_text(
                f"**Ort:** {location}"
                + MEDIUM_SPACE
                + "# 💬 Chat"
            )

            self.build_thread()

            date_heading = (
                "\u200b"
                + MEDIUM_SPACE
                + "# 📅 Terminabstimmung"
            )

        else:

            date_heading = (
                f"**Ort:** {location}"
                + LARGE_SPACE
                + "# 📅 Terminabstimmung"
            )

        if not dates:

            self.add_text(
                date_heading
                + MEDIUM_SPACE
                + "*Keine Terminvorschläge vorhanden.*"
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
            date_heading
            + MEDIUM_SPACE
            + SMALL_SPACE.join(lines)
            + "\n\u200b"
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

                selected_dates = [CLEAR_VOTES_VALUE]

            elif any(
                value not in date_mapping
                for value in values
            ):

                await interaction.response.send_message(
                    "Die Terminauswahl ist nicht mehr aktuell. "
                    "Bitte stimme erneut ab.",
                    ephemeral=True
                )

                return

            else:

                selected_dates = [
                    date_mapping[value]
                    for value in values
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

    # ========================================================
    # UHRZEIT UND TEILNAHME
    # ========================================================

    def build_attendance(self):

        event_time = discord.utils.escape_markdown(
            self.event_data.get("time")
            or "Noch nicht festgelegt"
        )

        self.add_text(
            f"**🕒 Uhrzeit:** {event_time}"
            + EXTRA_LARGE_SPACE
            + "# 👥 Teilnahme"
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

    # ========================================================
    # WAS WIRD BENÖTIGT?
    # ========================================================

    def build_wishes(self):

        self.add_text(
            "\u200b\n\u200b\n\u200b\n\u200b\n\u200b\n"
            "# 🛒 Was wird benötigt?"
            + "\n\u200b"
        )

        for index, category in enumerate(WISH_CATEGORIES):

            if index > 0 and self.category_spacing:

                self.add_space(large=True)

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
            label=f"+ {WISH_CATEGORIES[category]}",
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

        self.container.add_item(
            discord.ui.ActionRow(
                add_button
            )
        )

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
                f"**{name}** · 👍 {votes}"
            )

            if len(options) < MAX_SELECT_OPTIONS:

                options.append(
                    discord.SelectOption(
                        label=wish["name"][:100],
                        value=str(wish["wish_id"]),
                        description=f"{votes} Stimmen"
                    )
                )

        if lines:

            self.add_text(
                WISH_LINE_SPACE.join(lines)
            )

        else:

            empty_content = (
                "*Noch keine Wünsche vorhanden.*"
            )

            if category != "other":

                empty_content += (
                    "\n\u200b\n\u200b"
                )

            self.add_text(empty_content)

        if sorted_wishes:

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
                min_values=1,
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

                    values = [CLEAR_VOTES_VALUE]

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

    # ========================================================
    # VERWALTUNG
    # ========================================================

    def build_management(self):

        if self.management_spacing:

            self.add_space(large=True)

        votes_button = discord.ui.Button(
            label="Stimmen",
            emoji="👥",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:votes:{self.event_id}"
            )
        )

        wishes_button = discord.ui.Button(
            label="Wünsche",
            emoji="⚙️",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:wishes:{self.event_id}"
            )
        )

        edit_button = discord.ui.Button(
            label="Bearbeiten",
            emoji="✏️",
            style=discord.ButtonStyle.secondary,
            custom_id=(
                f"aom:management:time:{self.event_id}"
            )
        )

        delete_button = discord.ui.Button(
            label="Löschen",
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

            event = get_interaction_event(
                self.planer,
                interaction,
                self.event_id,
                require_event_message=True
            )

            if event is None:

                return

            categories = [
                category
                for category in WISH_CATEGORIES
                if len(
                    event.get("wishes", {}).get(
                        category, []
                    )
                ) >= MAX_SELECT_OPTIONS
            ]

            if categories:

                await interaction.followup.send(
                    "In diesen vollständig belegten "
                    "Kategorien kannst du hier deine "
                    "eigenen Stimmen zurücknehmen.",
                    view=AOMClearVotesView(
                        self.planer,
                        self.event_id,
                        interaction.user.id,
                        categories
                    ),
                    ephemeral=True
                )

        async def wishes_callback(interaction):

            from aom_management import open_wish_management

            await open_wish_management(
                self.planer,
                interaction,
                self.event_id
            )

        async def edit_callback(interaction):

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
        edit_button.callback = edit_callback
        delete_button.callback = delete_callback

        self.container.add_item(
            discord.ui.ActionRow(
                votes_button,
                wishes_button,
                edit_button,
                delete_button
            )
        )

    # ========================================================
    # FUSSZEILE
    # ========================================================

    def build_footer(self):

        deletion_date = get_deletion_date(
            self.event_data
        )

        creator_id = self.event_data["creator_id"]

        self.add_text(
            "-# Automatische Löschung: "
            + deletion_date.strftime(
                "%d.%m.%Y, %H:%M Uhr"
            )
            + "\n"
            + f"-# Erstellt von <@{creator_id}>"
        )


# ============================================================
# LAYOUT ERSTELLEN
# ============================================================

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
