import logging

import discord

from aom_embeds import (
    WISH_CATEGORIES,
    format_date,
    create_event_layout
)

from aom_storage import AOMStorageError
from aom_location_edit import delete_location_message


logger = logging.getLogger(__name__)


def is_admin(interaction):

    return (
        isinstance(interaction.user, discord.Member)
        and interaction.user.guild_permissions.administrator
    )


def can_delete_event(interaction, event_data):

    return (
        interaction.user.id == event_data["creator_id"]
        or is_admin(interaction)
    )


def can_delete_wish(interaction, event_data, wish):

    return (
        interaction.user.id == wish["creator_id"]
        or can_delete_event(interaction, event_data)
    )


def get_event(planer, interaction, event_id):

    event_data = planer.events.get(event_id)

    if event_data is None:
        return None

    if interaction.channel_id != event_data["channel_id"]:
        return None

    if event_data["channel_id"] not in planer.channel_ids:
        return None

    return event_data


def get_deletable_wishes(interaction, event_data):

    result = []

    for category, wishes in event_data["wishes"].items():

        for wish in wishes:

            if can_delete_wish(
                interaction,
                event_data,
                wish
            ):

                result.append((category, wish))

    return result


async def show_votes(planer, interaction, event_id):

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    async with planer.event_lock:

        event_data = get_event(
            planer, interaction, event_id
        )

        if event_data is None:

            await interaction.edit_original_response(
                content="Diese Veranstaltung existiert nicht mehr."
            )
            return

        lines = [
            "**👥 Abstimmungsteilnehmer**",
            "",
            "**📅 Terminabstimmung**"
        ]

        for date in event_data["dates"]:

            voters = event_data["date_votes"].get(
                date, []
            )

            mentions = " ".join(
                f"<@{user_id}>" for user_id in voters
            )

            lines.append(
                f"\n**{format_date(date)}**"
            )

            lines.append(
                mentions or "*Keine Stimmen*"
            )

        for category, title in WISH_CATEGORIES.items():

            lines.append(f"\n**{title}**")

            wishes = sorted(
                event_data["wishes"].get(category, []),
                key=lambda wish: -len(wish["votes"])
            )

            if not wishes:
                lines.append("*Keine Wünsche*")

            for wish in wishes:

                name = discord.utils.escape_markdown(
                    wish["name"]
                )

                mentions = " ".join(
                    f"<@{user_id}>"
                    for user_id in wish["votes"]
                )

                lines.append(f"\n**{name}**")

                lines.append(
                    mentions or "*Keine Stimmen*"
                )

    content = "\n".join(lines)

    chunks = []

    while len(content) > 1900:

        split_at = content.rfind("\n", 0, 1900)

        if split_at <= 0:
            split_at = content.rfind(" ", 0, 1900)

        if split_at <= 0:
            split_at = 1900

        chunks.append(content[:split_at])

        content = content[split_at:].lstrip()

    if content:
        chunks.append(content)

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
            placeholder="Wunsch zum Löschen auswählen",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction):

        category, wish_id = self.values[0].split(
            ":", 1
        )

        view = AOMDeleteConfirmView(
            self.view.planer,
            self.view.event_id,
            interaction.user.id,
            category=category,
            wish_id=wish_id
        )

        await interaction.response.edit_message(
            content=(
                "**Wunsch endgültig löschen?**\n\n"
                "Dabei werden auch alle zugehörigen "
                "Stimmen entfernt."
            ),
            view=view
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
            1, (len(wishes) + 24) // 25
        )

        self.page = max(
            0, min(page, self.page_count - 1)
        )

        start = self.page * 25

        self.add_item(
            AOMWishDeleteSelect(
                wishes[start:start + 25]
            )
        )

        if self.page_count > 1:

            previous = discord.ui.Button(
                emoji="◀️",
                disabled=self.page == 0,
                style=discord.ButtonStyle.secondary
            )

            following = discord.ui.Button(
                emoji="▶️",
                disabled=self.page >= self.page_count - 1,
                style=discord.ButtonStyle.secondary
            )

            async def previous_callback(interaction):

                await self.change_page(
                    interaction, self.page - 1
                )

            async def following_callback(interaction):

                await self.change_page(
                    interaction, self.page + 1
                )

            previous.callback = previous_callback
            following.callback = following_callback

            self.add_item(previous)
            self.add_item(following)

    async def change_page(self, interaction, page):

        view = AOMWishManagementView(
            self.planer,
            self.event_id,
            self.user_id,
            self.wishes,
            page
        )

        await interaction.response.edit_message(
            content=(
                "**⚙️ Wünsche verwalten**\n"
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

        await interaction.delete_original_response()

        self.stop()


async def open_wish_management(
    planer,
    interaction,
    event_id
):

    event_data = get_event(
        planer, interaction, event_id
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung existiert nicht mehr.",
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

    await interaction.response.send_message(
        "**⚙️ Wünsche verwalten**\n\n"
        "Wähle einen Wunsch zum Löschen aus.",
        view=AOMWishManagementView(
            planer,
            event_id,
            interaction.user.id,
            wishes
        ),
        ephemeral=True
    )


class AOMDeleteConfirmView(AOMPrivateView):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        category=None,
        wish_id=None
    ):

        super().__init__(user_id)

        self.planer = planer
        self.event_id = event_id
        self.category = category
        self.wish_id = wish_id

    @discord.ui.button(
        label="Endgültig löschen",
        emoji="🗑️",
        style=discord.ButtonStyle.danger
    )
    async def confirm(self, interaction, button):

        if self.wish_id is None:

            success = await delete_event(
                self.planer,
                interaction,
                self.event_id
            )

        else:

            success = await delete_wish(
                self.planer,
                interaction,
                self.event_id,
                self.category,
                self.wish_id
            )

        if success:

            self.stop()

            try:

                await interaction.delete_original_response()

            except discord.HTTPException:

                logger.warning(
                    "Verwaltungsmenü konnte nicht entfernt werden."
                )

    @discord.ui.button(
        label="Abbrechen",
        style=discord.ButtonStyle.secondary
    )
    async def cancel(self, interaction, button):

        await interaction.response.defer()

        await interaction.delete_original_response()

        self.stop()


async def open_event_delete(
    planer,
    interaction,
    event_id
):

    event_data = get_event(
        planer, interaction, event_id
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung existiert nicht mehr.",
            ephemeral=True
        )
        return

    if not can_delete_event(interaction, event_data):

        await interaction.response.send_message(
            "Nur der Veranstalter und Administratoren "
            "dürfen diese Veranstaltung löschen.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        "**Veranstaltung endgültig löschen?**\n\n"
        "Alle Termine, Wünsche, Stimmen und "
        "zugehörigen Standortnachrichten "
        "werden ebenfalls gelöscht.",
        view=AOMDeleteConfirmView(
            planer,
            event_id,
            interaction.user.id
        ),
        ephemeral=True
    )


async def delete_wish(
    planer,
    interaction,
    event_id,
    category,
    wish_id
):

    await interaction.response.defer()

    async with planer.event_lock:

        event_data = get_event(
            planer, interaction, event_id
        )

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )
            return False

        wishes = event_data["wishes"].get(
            category, []
        )

        wish = next(
            (
                wish for wish in wishes
                if wish["wish_id"] == wish_id
            ),
            None
        )

        if wish is None:

            await interaction.followup.send(
                "Dieser Wunsch existiert nicht mehr.",
                ephemeral=True
            )
            return False

        if not can_delete_wish(
            interaction, event_data, wish
        ):

            await interaction.followup.send(
                "Du darfst diesen Wunsch nicht löschen.",
                ephemeral=True
            )
            return False

        original_index = wishes.index(wish)

        previous_page = event_data.get("page", 0)

        wishes.remove(wish)

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=previous_page
            )

            event_data["page"] = layout.page

            planer.save_events()

        except (AOMStorageError, ValueError):

            wishes.insert(original_index, wish)

            event_data["page"] = previous_page

            logger.exception(
                "Wunschlöschung konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Der Wunsch konnte nicht dauerhaft gelöscht werden.",
                ephemeral=True
            )
            return False

        try:

            channel = planer.bot.get_channel(
                event_data["channel_id"]
            )

            if channel is None:

                channel = await planer.bot.fetch_channel(
                    event_data["channel_id"]
                )

            message = await channel.fetch_message(
                event_data["message_id"]
            )

            await message.edit(
                view=layout,
                allowed_mentions=discord.AllowedMentions.none()
            )

        except (discord.HTTPException, ValueError):

            logger.exception(
                "Übersicht konnte nach Wunschlöschung "
                "nicht aktualisiert werden."
            )

            await interaction.followup.send(
                "Der Wunsch wurde gelöscht, aber die "
                "öffentliche Übersicht konnte nicht "
                "aktualisiert werden.",
                ephemeral=True
            )

        logger.info(
            "Wunsch dauerhaft gelöscht | Event: %s | Wunsch: %s | Nutzer: %s",
            event_id,
            wish["name"],
            interaction.user.id
        )

        return True


async def delete_event(
    planer,
    interaction,
    event_id
):

    await interaction.response.defer()

    async with planer.event_lock:

        event_data = get_event(
            planer, interaction, event_id
        )

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )
            return False

        if not can_delete_event(interaction, event_data):

            await interaction.followup.send(
                "Du darfst diese Veranstaltung nicht löschen.",
                ephemeral=True
            )
            return False

        try:

            channel = planer.bot.get_channel(
                event_data["channel_id"]
            )

            if channel is None:

                channel = await planer.bot.fetch_channel(
                    event_data["channel_id"]
                )

            if not isinstance(
                channel, discord.TextChannel
            ):

                await interaction.followup.send(
                    "Der Veranstaltungskanal ist ungültig.",
                    ephemeral=True
                )
                return False

            message = await channel.fetch_message(
                event_data["message_id"]
            )

            if message.author.id != planer.bot.user.id:

                await interaction.followup.send(
                    "Die Nachricht gehört nicht zum AOM Planer.",
                    ephemeral=True
                )
                return False

            if planer.is_start_message(message):

                logger.warning(
                    "Manuelle Löschung verweigert: "
                    "Permanente Startnachricht erkannt."
                )

                await interaction.followup.send(
                    "Die permanente Startnachricht "
                    "darf nicht gelöscht werden.",
                    ephemeral=True
                )
                return False

            await message.delete()

        except discord.NotFound:

            logger.info(
                "Veranstaltungsnachricht existiert "
                "bereits nicht mehr: %s",
                event_id
            )

        except discord.HTTPException:

            logger.exception(
                "Veranstaltungsnachricht konnte nicht gelöscht werden."
            )

            await interaction.followup.send(
                "Die Veranstaltung konnte nicht gelöscht werden.",
                ephemeral=True
            )
            return False

        # Zugehörige Standortnachricht entfernen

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
                "Die Veranstaltung wurde gelöscht, "
                "aber die zugehörige Standortnachricht "
                "konnte noch nicht entfernt werden."
                "\n\n"
                "Bitte versuche die Löschung erneut.",
                ephemeral=True
            )

            # Daten behalten, damit die Löschung
            # erneut versucht werden kann.

            return False

        # Veranstaltung dauerhaft aus dem Speicher entfernen

        del planer.events[event_id]

        try:

            planer.save_events()

        except AOMStorageError:

            planer.events[event_id] = event_data

            logger.exception(
                "Veranstaltung wurde in Discord gelöscht, "
                "aber die Speicherdatei konnte nicht aktualisiert werden."
            )

            await interaction.followup.send(
                "Die Veranstaltungsnachrichten wurden gelöscht, "
                "aber die Speicherdatei konnte nicht "
                "aktualisiert werden.",
                ephemeral=True
            )
            return False

        logger.info(
            "Veranstaltung inklusive Standortnachricht "
            "dauerhaft gelöscht | Event: %s | Nutzer: %s",
            event_id,
            interaction.user.id
        )

        return True
