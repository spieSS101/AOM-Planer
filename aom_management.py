
import logging
from copy import deepcopy

import discord

from aom_embeds import (
    WISH_CATEGORIES,
    MAX_SELECT_OPTIONS,
    format_date,
    date_sort_key,
    create_event_layout
)

from aom_storage import AOMStorageError

from aom_location_edit import (
    delete_location_message,
    get_event_channel
)

from aom_forms import close_location_prompt
from aom_threads import delete_event_thread

import aom_permissions as permissions

from aom_delete_requests import (
    create_delete_request,
    expire_delete_request,
    get_request_guild,
    get_request_member
)


logger = logging.getLogger(__name__)


# ============================================================
# BERECHTIGUNGEN
# ============================================================

def is_admin(interaction):
    return permissions.is_admin(interaction.user)


def can_delete_event(interaction, event_data):
    return permissions.can_delete_event(
        interaction.user,
        event_data
    )


def can_delete_wish(interaction, event_data, wish):
    return permissions.can_delete_wish(
        interaction.user,
        event_data,
        wish
    )


def can_request_event_deletion(interaction, event_data):
    return permissions.can_request_event_deletion(
        interaction.user,
        event_data
    )


# ============================================================
# VERANSTALTUNG ERMITTELN
# ============================================================

def get_event(
    planer,
    interaction,
    event_id,
    require_event_message=False
):

    event_data = planer.events.get(event_id)

    if event_data is None:
        return None

    if interaction.channel_id != event_data["channel_id"]:
        return None

    if event_data["channel_id"] not in planer.channel_ids:
        return None

    if require_event_message:

        if (
            interaction.message is None
            or interaction.message.id
            != event_data["message_id"]
        ):
            return None

    return event_data


def get_deletable_wishes(interaction, event_data):

    result = []

    for category in WISH_CATEGORIES:

        wishes = event_data.get(
            "wishes", {}
        ).get(category, [])

        for wish in wishes:

            if can_delete_wish(
                interaction,
                event_data,
                wish
            ):

                result.append(
                    (category, wish)
                )

    return result


def split_content(content, limit=1900):

    chunks = []

    while len(content) > limit:

        split_at = content.rfind(
            "\n", 0, limit
        )

        if split_at <= 0:

            split_at = content.rfind(
                " ", 0, limit
            )

        if split_at <= 0:
            split_at = limit

        chunks.append(
            content[:split_at]
        )

        content = content[split_at:].lstrip()

    if content:
        chunks.append(content)

    return chunks


def resolve_selected_wishes(
    interaction,
    event_data,
    selected_wishes
):

    if (
        not selected_wishes
        or len(selected_wishes) > MAX_SELECT_OPTIONS
    ):

        raise ValueError(
            "Die Wunschauswahl ist ungültig."
        )

    result = []
    seen = set()

    for category, wish_id in selected_wishes:

        wish_id = str(wish_id)

        key = (category, wish_id)

        if key in seen:
            continue

        seen.add(key)

        if category not in WISH_CATEGORIES:

            raise ValueError(
                "Eine Wunschkategorie ist ungültig."
            )

        wishes = event_data.get(
            "wishes", {}
        ).get(category, [])

        wish = next(
            (
                wish for wish in wishes
                if str(wish["wish_id"]) == wish_id
            ),
            None
        )

        if wish is None:

            raise ValueError(
                "Mindestens einer der ausgewählten "
                "Wünsche existiert nicht mehr. "
                "Bitte öffne die Wunschverwaltung erneut."
            )

        if not can_delete_wish(
            interaction,
            event_data,
            wish
        ):

            raise ValueError(
                "Du darfst nicht alle ausgewählten "
                "Wünsche löschen."
            )

        result.append(
            (category, wish)
        )

    return result


# ============================================================
# ABSTIMMUNGSTEILNEHMER ANZEIGEN
# ============================================================

async def show_votes(planer, interaction, event_id):

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    async with planer.event_lock:

        event_data = get_event(
            planer,
            interaction,
            event_id,
            require_event_message=True
        )

        if event_data is None:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung existiert "
                    "nicht mehr oder ist ungültig."
                )
            )

            return

        lines = [
            "**👥 Abstimmungsteilnehmer**",
            "",
            "**📅 Terminabstimmung**"
        ]

        dates = sorted(
            event_data.get("dates", []),
            key=date_sort_key
        )

        date_votes = event_data.get(
            "date_votes", {}
        )

        for date in dates:

            voters = date_votes.get(
                date, []
            )

            mentions = " ".join(
                f"<@{user_id}>"
                for user_id in voters
            )

            lines.append(
                f"\n**{format_date(date)}**"
            )

            lines.append(
                mentions or "*Keine Stimmen*"
            )

        for category, title in WISH_CATEGORIES.items():

            lines.append(
                f"\n**{title}**"
            )

            wishes = sorted(
                event_data.get(
                    "wishes", {}
                ).get(category, []),
                key=lambda wish: -len(
                    wish.get("votes", [])
                )
            )

            if not wishes:

                lines.append(
                    "*Keine Wünsche*"
                )

            for wish in wishes:

                name = discord.utils.escape_markdown(
                    wish["name"]
                )

                mentions = " ".join(
                    f"<@{user_id}>"
                    for user_id in wish.get("votes", [])
                )

                lines.append(
                    f"\n**{name}**"
                )

                lines.append(
                    mentions or "*Keine Stimmen*"
                )

    chunks = split_content(
        "\n".join(lines)
    )

    await interaction.edit_original_response(
        content=chunks[0],
        allowed_mentions=discord.AllowedMentions.none()
    )

    for chunk in chunks[1:]:

        await interaction.followup.send(
            chunk,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none()
        )


# ============================================================
# PRIVATE VERWALTUNGSMENÜS
# ============================================================

class AOMPrivateView(discord.ui.View):

    def __init__(self, user_id):

        super().__init__(timeout=300)

        self.user_id = user_id

    async def interaction_check(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Dieses Menü gehört einem anderen Nutzer.",
                ephemeral=True
            )

            return False

        return True


# ============================================================
# MEHRFACHAUSWAHL ZUM LÖSCHEN VON WÜNSCHEN
# ============================================================

class AOMWishDeleteSelect(discord.ui.Select):

    def __init__(self, wishes):

        options = []

        for category, wish in wishes:

            options.append(
                discord.SelectOption(
                    label=wish["name"][:100],
                    description=WISH_CATEGORIES[category],
                    value=f'{category}:{wish["wish_id"]}'
                )
            )

        super().__init__(
            placeholder="Wünsche zum Löschen auswählen",
            min_values=1,
            max_values=len(options),
            options=options
        )

    async def callback(self, interaction):

        selected_wishes = [
            tuple(value.split(":", 1))
            for value in self.values
        ]

        event_data = get_event(
            self.view.planer,
            interaction,
            self.view.event_id
        )

        if event_data is None:

            await interaction.response.send_message(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )

            return

        try:

            wishes = resolve_selected_wishes(
                interaction,
                event_data,
                selected_wishes
            )

        except ValueError as error:

            await interaction.response.send_message(
                str(error),
                ephemeral=True
            )

            return

        count = len(wishes)

        heading = (
            "**Wunsch endgültig löschen?**"
            if count == 1
            else f"**{count} Wünsche endgültig löschen?**"
        )

        lines = [heading, ""]

        for category, title in WISH_CATEGORIES.items():

            category_wishes = [
                wish
                for selected_category, wish in wishes
                if selected_category == category
            ]

            if not category_wishes:
                continue

            lines.append(f"**{title}**")

            for wish in category_wishes:

                name = discord.utils.escape_markdown(
                    wish["name"]
                )

                lines.append(f"• {name}")

            lines.append("")

        lines.append(
            "Dabei werden auch alle zugehörigen "
            "Stimmen entfernt."
        )

        content = "\n".join(lines)

        view = AOMDeleteConfirmView(
            self.view.planer,
            self.view.event_id,
            interaction.user.id,
            selected_wishes=selected_wishes
        )

        if len(content) <= 2000:

            await interaction.response.edit_message(
                content=content,
                embed=None,
                view=view,
                allowed_mentions=discord.AllowedMentions.none()
            )

        else:

            description = "\n".join(lines[2:])

            if len(description) > 4096:

                await interaction.response.send_message(
                    "Die ausgewählte Wunschliste ist zu lang. "
                    "Bitte wähle weniger Wünsche gleichzeitig aus.",
                    ephemeral=True
                )

                return

            embed = discord.Embed(
                title=heading.replace("**", ""),
                description=description,
                color=discord.Color.red()
            )

            await interaction.response.edit_message(
                content=None,
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none()
            )

        self.view.stop()


class AOMWishManagementView(AOMPrivateView):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        wishes,
        page=0
    ):

        super().__init__(user_id)

        self.planer = planer
        self.event_id = event_id
        self.wishes = wishes

        self.page_count = max(
            1,
            (
                len(wishes)
                + MAX_SELECT_OPTIONS - 1
            ) // MAX_SELECT_OPTIONS
        )

        self.page = max(
            0,
            min(page, self.page_count - 1)
        )

        start = self.page * MAX_SELECT_OPTIONS

        self.add_item(
            AOMWishDeleteSelect(
                wishes[
                    start:start + MAX_SELECT_OPTIONS
                ]
            )
        )

        if self.page_count > 1:

            previous = discord.ui.Button(
                emoji="◀️",
                disabled=self.page == 0,
                style=discord.ButtonStyle.secondary,
                row=1
            )

            following = discord.ui.Button(
                emoji="▶️",
                disabled=(
                    self.page >= self.page_count - 1
                ),
                style=discord.ButtonStyle.secondary,
                row=1
            )

            async def previous_callback(interaction):

                await self.change_page(
                    interaction,
                    self.page - 1
                )

            async def following_callback(interaction):

                await self.change_page(
                    interaction,
                    self.page + 1
                )

            previous.callback = previous_callback
            following.callback = following_callback

            self.add_item(previous)
            self.add_item(following)

    async def change_page(self, interaction, page):

        event_data = get_event(
            self.planer,
            interaction,
            self.event_id
        )

        if event_data is None:

            await interaction.response.edit_message(
                content=(
                    "Diese Veranstaltung existiert nicht mehr."
                ),
                view=None
            )

            self.stop()
            return

        wishes = get_deletable_wishes(
            interaction,
            event_data
        )

        if not wishes:

            await interaction.response.edit_message(
                content=(
                    "Es sind keine Wünsche mehr vorhanden, "
                    "die du löschen darfst."
                ),
                view=None
            )

            self.stop()
            return

        view = AOMWishManagementView(
            self.planer,
            self.event_id,
            self.user_id,
            wishes,
            page
        )

        await interaction.response.edit_message(
            content=(
                "**⚙️ Wünsche verwalten**\n\n"
                "Wähle einen oder mehrere Wünsche "
                "zum Löschen aus.\n\n"
                f"Seite {view.page + 1} "
                f"von {view.page_count}"
            ),
            view=view
        )

        self.stop()

    @discord.ui.button(
        label="Schließen",
        style=discord.ButtonStyle.secondary,
        row=2
    )
    async def close_menu(self, interaction, button):

        await interaction.response.defer()

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            logger.warning(
                "Wunschverwaltung konnte nicht "
                "geschlossen werden."
            )

        self.stop()


async def open_wish_management(
    planer,
    interaction,
    event_id
):

    event_data = get_event(
        planer,
        interaction,
        event_id,
        require_event_message=True
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung existiert "
            "nicht mehr oder ist ungültig.",
            ephemeral=True
        )

        return

    wishes = get_deletable_wishes(
        interaction,
        event_data
    )

    if not wishes:

        await interaction.response.send_message(
            "Es sind keine Wünsche vorhanden, "
            "die du löschen darfst.",
            ephemeral=True
        )

        return

    view = AOMWishManagementView(
        planer,
        event_id,
        interaction.user.id,
        wishes
    )

    content = (
        "**⚙️ Wünsche verwalten**\n\n"
        "Wähle einen oder mehrere Wünsche "
        "zum Löschen aus."
    )

    if view.page_count > 1:

        content += (
            f"\n\nSeite 1 von {view.page_count}"
        )

    await interaction.response.send_message(
        content,
        view=view,
        ephemeral=True
    )


# ============================================================
# BESTÄTIGUNG DER DIREKTEN LÖSCHUNG
# ============================================================

class AOMDeleteConfirmView(AOMPrivateView):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        category=None,
        wish_id=None,
        selected_wishes=None
    ):

        super().__init__(user_id)

        self.planer = planer
        self.event_id = event_id

        if selected_wishes is not None:

            self.selected_wishes = tuple(
                selected_wishes
            )

        elif wish_id is not None:

            self.selected_wishes = (
                (category, wish_id),
            )

        else:

            self.selected_wishes = None

        self.processing = False

    @discord.ui.button(
        label="Endgültig löschen",
        emoji="🗑️",
        style=discord.ButtonStyle.danger
    )
    async def confirm(self, interaction, button):

        if self.processing:

            await interaction.response.send_message(
                "Die Löschung wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            if self.selected_wishes is None:

                success = await delete_event(
                    self.planer,
                    interaction,
                    self.event_id
                )

            else:

                success = await delete_wishes(
                    self.planer,
                    interaction,
                    self.event_id,
                    self.selected_wishes
                )

            if success:

                self.stop()

                try:

                    await interaction.delete_original_response()

                except discord.HTTPException:

                    logger.warning(
                        "Verwaltungsmenü konnte "
                        "nicht entfernt werden."
                    )

        finally:

            self.processing = False

    @discord.ui.button(
        label="Abbrechen",
        style=discord.ButtonStyle.secondary
    )
    async def cancel(self, interaction, button):

        if self.processing:

            await interaction.response.send_message(
                "Die Löschung wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        await interaction.response.defer()

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            logger.warning(
                "Löschabfrage konnte nicht entfernt werden."
            )

        self.stop()


# ============================================================
# BESTÄTIGUNG EINER LÖSCHANFRAGE
# ============================================================

class AOMDeleteRequestConfirmView(AOMPrivateView):

    def __init__(
        self,
        planer,
        event_id,
        user_id
    ):

        super().__init__(user_id)

        self.planer = planer
        self.event_id = event_id
        self.processing = False

    @discord.ui.button(
        label="Löschung beantragen",
        style=discord.ButtonStyle.danger
    )
    async def confirm(self, interaction, button):

        if self.processing:

            await interaction.response.send_message(
                "Die Anfrage wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            success = await create_delete_request(
                self.planer,
                interaction,
                self.event_id
            )

            if success:

                self.stop()

                try:

                    await interaction.message.delete()

                except discord.HTTPException:

                    try:

                        await interaction.message.edit(
                            view=None
                        )

                    except discord.HTTPException:

                        pass

        finally:

            self.processing = False

    @discord.ui.button(
        label="Abbrechen",
        style=discord.ButtonStyle.secondary
    )
    async def cancel(self, interaction, button):

        if self.processing:

            await interaction.response.send_message(
                "Die Anfrage wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        await interaction.response.defer()

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            pass

        self.stop()


# ============================================================
# LÖSCHMENÜ ÖFFNEN
# ============================================================

async def open_event_delete(
    planer,
    interaction,
    event_id
):

    event_data = get_event(
        planer,
        interaction,
        event_id,
        require_event_message=True
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung existiert "
            "nicht mehr oder ist ungültig.",
            ephemeral=True
        )

        return

    event_name = discord.utils.escape_markdown(
        event_data["name"]
    )

    if can_delete_event(
        interaction,
        event_data
    ):

        await interaction.response.send_message(
            "**Veranstaltung endgültig löschen?**\n\n"
            f"**Veranstaltung:** {event_name}\n\n"
            "Alle Termine, Wünsche, Stimmen, Zusagen, "
            "Absagen und zugehörigen Standortnachrichten "
            "werden ebenfalls gelöscht.\n\n"
            "**Der zugehörige Thread wird inklusive "
            "aller Nachrichten vollständig gelöscht.**",
            view=AOMDeleteConfirmView(
                planer,
                event_id,
                interaction.user.id
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none()
        )

        return

    if can_request_event_deletion(
        interaction,
        event_data
    ):

        request = event_data.get("delete_request")

        if (
            request
            and request.get("status")
            in ("pending", "processing")
        ):

            await interaction.response.send_message(
                "Für diese Veranstaltung existiert "
                "bereits eine offene Löschanfrage.",
                ephemeral=True
            )

            return

        await interaction.response.send_message(
            "**Löschung beantragen?**\n\n"
            f"**Veranstaltung:** {event_name}\n\n"
            "Die Anfrage wird an den Ersteller "
            "und alle Spieß-Mitglieder gesendet.",
            view=AOMDeleteRequestConfirmView(
                planer,
                event_id,
                interaction.user.id
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none()
        )

        return

    await interaction.response.send_message(
        "Du darfst diese Veranstaltung weder "
        "löschen noch eine Löschung beantragen.",
        ephemeral=True
    )


# ============================================================
# EINZEL- UND MEHRFACHLÖSCHUNG VON WÜNSCHEN
# ============================================================

async def delete_wish(
    planer,
    interaction,
    event_id,
    category,
    wish_id
):

    return await delete_wishes(
        planer,
        interaction,
        event_id,
        [(category, wish_id)]
    )


async def delete_wishes(
    planer,
    interaction,
    event_id,
    selected_wishes
):

    await interaction.response.defer()

    async with planer.event_lock:

        event_data = get_event(
            planer,
            interaction,
            event_id
        )

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )

            return False

        try:

            wishes_to_delete = resolve_selected_wishes(
                interaction,
                event_data,
                selected_wishes
            )

        except ValueError as error:

            await interaction.followup.send(
                str(error),
                ephemeral=True
            )

            return False

        try:

            channel = await get_event_channel(
                planer,
                event_data
            )

            message = await channel.fetch_message(
                event_data["message_id"]
            )

            if (
                planer.bot.user is None
                or message.author.id != planer.bot.user.id
                or planer.is_start_message(message)
            ):

                raise ValueError(
                    "Ungültige Veranstaltungsnachricht."
                )

        except (
            discord.HTTPException,
            ValueError
        ):

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht geladen werden."
            )

            await interaction.followup.send(
                "Die Veranstaltung konnte nicht geladen "
                "werden. Es wurden keine Wünsche gelöscht.",
                ephemeral=True
            )

            return False

        previous_data = deepcopy(event_data)

        deleted_names = []

        for category, wish in wishes_to_delete:

            wishes = event_data.get(
                "wishes", {}
            ).get(category, [])

            wishes.remove(wish)

            deleted_names.append(
                wish["name"]
            )

        event_data["page"] = 0

        layout = None

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

        except ValueError as error:

            logger.warning(
                "Layout nach Wunschlöschung weiterhin "
                "ungültig | Event: %s | Grund: %s",
                event_id,
                error
            )

        except (
            TypeError,
            KeyError
        ):

            event_data.clear()
            event_data.update(previous_data)

            logger.exception(
                "Layout konnte nach Wunschlöschung "
                "nicht erstellt werden."
            )

            await interaction.followup.send(
                "Die Wünsche konnten nicht gelöscht werden.",
                ephemeral=True
            )

            return False

        try:

            planer.save_events()

        except AOMStorageError:

            event_data.clear()
            event_data.update(previous_data)

            logger.exception(
                "Wunschlöschung konnte nicht "
                "gespeichert werden."
            )

            await interaction.followup.send(
                "Die ausgewählten Wünsche konnten "
                "nicht dauerhaft gelöscht werden.",
                ephemeral=True
            )

            return False

        if layout is None:

            await interaction.followup.send(
                "Die ausgewählten Wünsche wurden gelöscht. "
                "Die Veranstaltung überschreitet jedoch "
                "weiterhin die Discord-Layoutlimits oder "
                "enthält einen anderen Layoutfehler.\n\n"
                "Die öffentliche Übersicht konnte deshalb "
                "noch nicht aktualisiert werden.",
                ephemeral=True
            )

            return True

        try:

            await message.edit(
                view=layout,
                allowed_mentions=discord.AllowedMentions.none()
            )

        except (
            discord.HTTPException,
            ValueError
        ):

            logger.exception(
                "Übersicht konnte nach Wunschlöschung "
                "nicht aktualisiert werden."
            )

            await interaction.followup.send(
                "Die ausgewählten Wünsche wurden gelöscht, "
                "aber die öffentliche Übersicht konnte "
                "nicht aktualisiert werden.",
                ephemeral=True
            )

        logger.info(
            "Wünsche dauerhaft gelöscht | "
            "Event: %s | Anzahl: %s | Wünsche: %s "
            "| Nutzer: %s",
            event_id,
            len(deleted_names),
            ", ".join(deleted_names),
            interaction.user.id
        )

        return True


# ============================================================
# DIREKTE VERANSTALTUNGSLÖSCHUNG
# ============================================================

async def delete_event(
    planer,
    interaction,
    event_id
):

    if not interaction.response.is_done():

        await interaction.response.defer()

    async with planer.event_lock:

        event_data = get_event(
            planer,
            interaction,
            event_id
        )

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )

            return False

        if not can_delete_event(
            interaction,
            event_data
        ):

            await interaction.followup.send(
                "Du darfst diese Veranstaltung nicht löschen.",
                ephemeral=True
            )

            return False

        request = event_data.get("delete_request")

        if (
            request
            and request.get("status") == "processing"
        ):

            await interaction.followup.send(
                "Eine genehmigte Löschanfrage "
                "wird bereits verarbeitet.",
                ephemeral=True
            )

            return False

        return await delete_event_internal(
            planer,
            interaction,
            event_id,
            event_data,
            approved_request=False
        )


# ============================================================
# GENEHMIGTE LÖSCHANFRAGE AUSFÜHREN
# ============================================================

async def delete_approved_event(
    planer,
    interaction,
    event_id,
    request_id
):

    if not interaction.response.is_done():

        await interaction.response.defer()

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if event_data is None:

            return False

        if event_data["channel_id"] not in planer.channel_ids:

            return False

        request = event_data.get("delete_request")

        if (
            request is None
            or request.get("request_id") != request_id
            or request.get("status") != "processing"
            or request.get("decided_by") != interaction.user.id
        ):

            return False

        valid_message = any(
            reference["user_id"] == interaction.user.id
            and interaction.message is not None
            and reference["message_id"] == interaction.message.id
            and reference["channel_id"] == interaction.channel_id
            for reference in request.get("messages", [])
        )

        if not valid_message:

            return False

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

            member = await get_request_member(
                guild,
                interaction.user.id
            )

        except (
            discord.HTTPException,
            ValueError
        ):

            logger.exception(
                "Genehmigungsberechtigung konnte "
                "nicht geprüft werden."
            )

            return False

        if (
            member is None
            or not permissions.can_decide_delete_request(
                member,
                event_data
            )
        ):

            return False

        return await delete_event_internal(
            planer,
            interaction,
            event_id,
            event_data,
            approved_request=True
        )


# ============================================================
# GEMEINSAME VERANSTALTUNGS- UND THREADLÖSCHUNG
# ============================================================

async def delete_event_internal(
    planer,
    interaction,
    event_id,
    event_data,
    approved_request=False
):

    # Diese Funktion darf ausschließlich innerhalb
    # des Event-Locks und nach Berechtigungsprüfung
    # aufgerufen werden.

    message = None

    try:

        channel = await get_event_channel(
            planer,
            event_data
        )

        message = await channel.fetch_message(
            event_data["message_id"]
        )

        if (
            planer.bot.user is None
            or message.author.id != planer.bot.user.id
        ):

            raise ValueError(
                "Die Nachricht gehört nicht zum AOM Planer."
            )

        if planer.is_start_message(message):

            raise ValueError(
                "Die permanente Startnachricht "
                "darf nicht gelöscht werden."
            )

    except discord.NotFound:

        message = None

        logger.info(
            "Veranstaltungsnachricht existiert "
            "bereits nicht mehr: %s",
            event_id
        )

    except ValueError as error:

        logger.warning(
            "Löschung verweigert | "
            "Event: %s | Grund: %s",
            event_id,
            error
        )

        await interaction.followup.send(
            str(error),
            ephemeral=True
        )

        return False

    except discord.HTTPException:

        logger.exception(
            "Veranstaltungsnachricht konnte "
            "nicht geladen werden."
        )

        await interaction.followup.send(
            "Die Veranstaltung konnte nicht gelöscht werden.",
            ephemeral=True
        )

        return False

    # Zuerst wird der vollständige Thread gelöscht.

    try:

        await delete_event_thread(
            planer,
            event_data
        )

    except (
        discord.HTTPException,
        ValueError,
        TypeError,
        KeyError
    ):

        logger.exception(
            "Veranstaltungsthread konnte nicht "
            "gelöscht werden | Event: %s",
            event_id
        )

        await interaction.followup.send(
            "Der zugehörige Thread konnte nicht "
            "gelöscht werden.\n\n"
            "Die Veranstaltung bleibt deshalb erhalten. "
            "Bitte versuche es erneut.",
            ephemeral=True
        )

        return False

    # Threadzuordnung dauerhaft aktualisieren.

    try:

        planer.save_events()

    except AOMStorageError:

        logger.exception(
            "Thread wurde gelöscht, aber die "
            "Speicherdatei konnte nicht aktualisiert "
            "werden | Event: %s",
            event_id
        )

        await interaction.followup.send(
            "Der Thread wurde gelöscht, aber die "
            "Speicherdatei konnte nicht aktualisiert "
            "werden. Bitte versuche es erneut.",
            ephemeral=True
        )

        return False

    # Alte Standortnachrichten entfernen.

    try:

        await delete_location_message(
            planer,
            event_data
        )

    except discord.NotFound:

        event_data.pop(
            "location_message_id",
            None
        )

    except (
        discord.HTTPException,
        ValueError
    ):

        logger.exception(
            "Zugehörige Standortnachricht konnte "
            "nicht gelöscht werden | Event: %s",
            event_id
        )

        await interaction.followup.send(
            "Der Thread wurde entfernt, aber eine "
            "zugehörige Standortnachricht konnte "
            "nicht gelöscht werden.\n\n"
            "Bitte versuche die Löschung erneut.",
            ephemeral=True
        )

        return False

    # Öffentliche Veranstaltung entfernen.

    if message is not None:

        try:

            await message.delete()

        except discord.NotFound:

            pass

        except discord.HTTPException:

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht gelöscht werden."
            )

            await interaction.followup.send(
                "Der Thread wurde gelöscht, aber die "
                "Veranstaltungsnachricht konnte nicht "
                "entfernt werden. Bitte versuche es erneut.",
                ephemeral=True
            )

            return False

    # Offene private Standortabfrage schließen.

    try:

        await close_location_prompt(
            planer,
            event_id
        )

    except discord.HTTPException:

        logger.warning(
            "Private Standortabfrage konnte "
            "nicht geschlossen werden | Event: %s",
            event_id
        )

    # Veranstaltung dauerhaft aus dem Speicher entfernen.

    del planer.events[event_id]

    try:

        planer.save_events()

    except AOMStorageError:

        planer.events[event_id] = event_data

        logger.exception(
            "Veranstaltung wurde in Discord gelöscht, "
            "aber die Speicherdatei konnte nicht "
            "aktualisiert werden."
        )

        await interaction.followup.send(
            "Die Veranstaltung und der Thread "
            "wurden gelöscht, aber die Speicherdatei "
            "konnte nicht aktualisiert werden.",
            ephemeral=True
        )

        return False

    # Bei einer direkten Löschung werden eventuell
    # offene Löschanfragen ungültig gemacht.
    #
    # Bei einer genehmigten Löschung übernimmt
    # aom_delete_requests.py die Aktualisierung.

    if not approved_request:

        try:

            await expire_delete_request(
                planer,
                event_data
            )

        except Exception:

            logger.exception(
                "Offene Löschanfragen konnten "
                "nicht geschlossen werden | Event: %s",
                event_id
            )

    logger.info(
        "Veranstaltung inklusive Thread und "
        "Standortnachrichten dauerhaft gelöscht "
        "| Event: %s | Nutzer: %s | Genehmigt: %s",
        event_id,
        interaction.user.id,
        approved_request
    )

    return True
