import logging
import uuid
from datetime import datetime, timezone

import discord

from aom_embeds import WISH_CATEGORIES, create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


class AOMWishModal(discord.ui.Modal):

    def __init__(self, planer, event_id, category, user_id):

        super().__init__(
            title=f"Wunsch hinzufügen – {WISH_CATEGORIES[category]}"[:45],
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
        max_length=80,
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
        interaction.channel_id != event_data["channel_id"]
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
                content="Diese Veranstaltung existiert nicht mehr."
            )
            return

        if interaction.channel_id != event_data["channel_id"]:

            await interaction.edit_original_response(
                content="Diese Veranstaltung gehört zu einem anderen Kanal."
            )
            return

        if category not in WISH_CATEGORIES:

            await interaction.edit_original_response(
                content="Diese Wunschkategorie ist ungültig."
            )
            return

        wishes = event_data.setdefault(
            "wishes", {}
        ).setdefault(category, [])

        previous_page = event_data.get("page", 0)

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
                page=previous_page
            )

            event_data["page"] = layout.page

            planer.save_events()

        except (AOMStorageError, ValueError):

            wishes.remove(wish)

            event_data["page"] = previous_page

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
            "Wunsch hinzugefügt und gespeichert: "
            "%s | Kategorie: %s | Event: %s",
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
