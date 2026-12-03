
import logging
import uuid
from copy import deepcopy
from datetime import datetime, timezone

import discord

from aom_embeds import (
    WISH_CATEGORIES,
    MAX_SELECT_OPTIONS,
    create_event_layout
)

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


MAX_WISH_LENGTH = 80

# Ein Dropdown-Platz bleibt für das
# Zurücknehmen der eigenen Stimmen reserviert.

MAX_WISH_OPTIONS = MAX_SELECT_OPTIONS - 1

MAX_MESSAGE_TEXT = 4000

MAX_MESSAGE_COMPONENTS = 40


def validate_layout_limits(layout):

    if layout.total_children_count > MAX_MESSAGE_COMPONENTS:

        raise ValueError(
            "Das Komponentenlimit dieser Veranstaltung "
            "wurde erreicht."
        )

    total_text_length = sum(
        len(item.content)
        for item in layout.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    )

    if total_text_length > MAX_MESSAGE_TEXT:

        raise ValueError(
            "Das Textlimit dieser Veranstaltung "
            "wurde erreicht. Bitte entferne zuerst "
            "einen bestehenden Wunsch."
        )


class AOMWishModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        category,
        user_id
    ):

        super().__init__(
            title=(
                f"Wunsch hinzufügen – "
                f"{WISH_CATEGORIES[category]}"
            )[:45],
            timeout=600
        )

        self.planer = planer
        self.event_id = event_id
        self.category = category
        self.user_id = user_id

    wish_name = discord.ui.TextInput(
        label="Was wünschst du dir?",
        placeholder="Gib deinen Wunsch ein",
        min_length=1,
        max_length=MAX_WISH_LENGTH,
        required=True
    )

    async def on_submit(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Dieses Formular gehört einem anderen Nutzer.",
                ephemeral=True
            )
            return

        name = " ".join(
            self.wish_name.value.strip().split()
        )

        if not name:

            await interaction.response.send_message(
                "Bitte gib einen gültigen Wunsch ein.",
                ephemeral=True
            )
            return

        await add_wish(
            self.planer,
            interaction,
            self.event_id,
            self.category,
            name
        )


async def open_wish_modal(
    planer,
    interaction,
    event_id,
    category
):

    event_data = planer.events.get(event_id)

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung existiert nicht mehr.",
            ephemeral=True
        )
        return

    if (
        interaction.channel_id not in planer.channel_ids
        or interaction.channel_id != event_data["channel_id"]
        or interaction.message is None
        or interaction.message.id != event_data["message_id"]
    ):

        await interaction.response.send_message(
            "Diese Veranstaltung ist ungültig.",
            ephemeral=True
        )
        return

    if category not in WISH_CATEGORIES:

        await interaction.response.send_message(
            "Diese Wunschkategorie ist ungültig.",
            ephemeral=True
        )
        return

    wishes = event_data.get(
        "wishes", {}
    ).get(category, [])

    if len(wishes) >= MAX_WISH_OPTIONS:

        await interaction.response.send_message(
            f"Diese Kategorie hat ihr Limit von "
            f"{MAX_WISH_OPTIONS} Wünschen erreicht.\n\n"
            "Es können keine weiteren Wünsche "
            "hinzugefügt werden, bis ein bestehender "
            "Wunsch entfernt wurde.",
            ephemeral=True
        )
        return

    await interaction.response.send_modal(
        AOMWishModal(
            planer,
            event_id,
            category,
            interaction.user.id
        )
    )


async def add_wish(
    planer,
    interaction,
    event_id,
    category,
    name
):

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if event_data is None:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung existiert nicht mehr."
                )
            )
            return

        if (
            interaction.channel_id not in planer.channel_ids
            or interaction.channel_id
            != event_data["channel_id"]
        ):

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung gehört "
                    "zu einem anderen Kanal."
                )
            )
            return

        if category not in WISH_CATEGORIES:

            await interaction.edit_original_response(
                content=(
                    "Diese Wunschkategorie ist ungültig."
                )
            )
            return

        name = " ".join(
            name.strip().split()
        )

        if not name or len(name) > MAX_WISH_LENGTH:

            await interaction.edit_original_response(
                content=(
                    f"Ein Wunsch muss zwischen 1 und "
                    f"{MAX_WISH_LENGTH} Zeichen enthalten."
                )
            )
            return

        existing_wishes = event_data.get(
            "wishes", {}
        ).get(category, [])

        if len(existing_wishes) >= MAX_WISH_OPTIONS:

            await interaction.edit_original_response(
                content=(
                    f"Diese Kategorie hat ihr Limit von "
                    f"{MAX_WISH_OPTIONS} Wünschen erreicht.\n\n"
                    "Bitte entferne zuerst einen "
                    "bestehenden Wunsch."
                )
            )
            return

        previous_data = deepcopy(event_data)

        wishes = event_data.setdefault(
            "wishes", {}
        ).setdefault(category, [])

        # KI-Duplikaterkennung wird später
        # an dieser Stelle integriert.

        wish = {
            "wish_id": uuid.uuid4().hex,
            "name": name,
            "creator_id": interaction.user.id,
            "created_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "votes": [interaction.user.id]
        }

        wishes.append(wish)

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

            validate_layout_limits(layout)

        except (ValueError, TypeError, KeyError) as error:

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.warning(
                "Wunsch wegen Layoutfehler abgelehnt | "
                "Event: %s | Grund: %s",
                event_id,
                error
            )

            await interaction.edit_original_response(
                content=(
                    "Der Wunsch konnte nicht "
                    "hinzugefügt werden.\n\n"
                    f"{error}"
                )
            )
            return

        try:

            channel = planer.bot.get_channel(
                event_data["channel_id"]
            )

            if channel is None:

                channel = await planer.bot.fetch_channel(
                    event_data["channel_id"]
                )

            if not isinstance(
                channel,
                discord.TextChannel
            ):

                raise ValueError(
                    "Ungültiger Veranstaltungskanal."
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

        except (discord.HTTPException, ValueError):

            event_data.clear()
            event_data.update(previous_data)

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht geladen werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Veranstaltung konnte nicht "
                    "geladen werden. Dein Wunsch "
                    "wurde nicht gespeichert."
                )
            )
            return

        try:

            event_data["page"] = 0

            planer.save_events()

        except (AOMStorageError, ValueError):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Wunsch konnte nicht gespeichert werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Dein Wunsch konnte nicht dauerhaft "
                    "gespeichert werden."
                )
            )
            return

        try:

            await message.edit(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        except (discord.HTTPException, ValueError):

            logger.exception(
                "Gespeicherter Wunsch konnte "
                "in Discord nicht angezeigt werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Dein Wunsch wurde gespeichert, "
                    "aber die öffentliche Übersicht konnte "
                    "nicht aktualisiert werden."
                )
            )
            return

        logger.info(
            "Wunsch hinzugefügt und gespeichert | "
            "Wunsch: %s | "
            "Kategorie: %s | "
            "Event: %s",
            name,
            category,
            event_id
        )

    try:

        await interaction.delete_original_response()

    except discord.HTTPException:

        logger.warning(
            "Temporäre Antwort konnte nicht entfernt werden."
        )
