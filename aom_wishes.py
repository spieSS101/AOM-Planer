import logging
import uuid
from datetime import datetime, timezone

import discord

from aom_embeds import WISH_CATEGORIES, create_event_embed


logger = logging.getLogger(__name__)


class AOMWishCategorySelect(discord.ui.Select):

    def __init__(self):
        options = [
            discord.SelectOption(
                label=title,
                value=category
            )
            for category, title in WISH_CATEGORIES.items()
        ]

        super().__init__(
            placeholder="Wähle eine Wunschkategorie",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction):
        await interaction.response.send_modal(
            AOMWishModal(
                self.view.planer,
                self.view.event_id,
                self.values[0]
            )
        )


class AOMWishCategoryView(discord.ui.View):

    def __init__(self, planer, event_id, user_id):
        super().__init__(timeout=600)

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id

        self.add_item(AOMWishCategorySelect())

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "Diese Auswahl gehört einem anderen Nutzer.",
                ephemeral=True
            )
            return False

        return True


class AOMWishModal(discord.ui.Modal):

    def __init__(self, planer, event_id, category):
        super().__init__(
            title=f"Wunsch hinzufügen – {WISH_CATEGORIES[category]}"
            [:45]
        )

        self.planer = planer
        self.event_id = event_id
        self.category = category

    wish_name = discord.ui.TextInput(
        label="Was wünschst du dir?",
        placeholder="Gib deinen Wunsch ein",
        min_length=1,
        max_length=80,
        required=True
    )

    async def on_submit(self, interaction):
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


async def open_wish_creation(planer, interaction, event_id):

    event_data = planer.events.get(event_id)

    if event_data is None:
        await interaction.response.send_message(
            "Diese Veranstaltung existiert nicht mehr.",
            ephemeral=True
        )
        return

    if interaction.channel_id != event_data["channel_id"]:
        await interaction.response.send_message(
            "Diese Veranstaltung gehört zu einem anderen Kanal.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        f"**➕ Wunsch hinzufügen – {event_data['name']}**\n\n"
        "Wähle eine Kategorie aus.",
        view=AOMWishCategoryView(
            planer,
            event_id,
            interaction.user.id
        ),
        ephemeral=True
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

        # Die semantische Duplikaterkennung durch KI
        # wird später an dieser Stelle integriert.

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
                embed=create_event_embed(event_data),
                allowed_mentions=discord.AllowedMentions.none()
            )

        except discord.HTTPException:
            wishes.remove(wish)

            logger.exception(
                "Wunsch konnte nicht hinzugefügt werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Dein Wunsch konnte nicht hinzugefügt werden. "
                    "Bitte versuche es erneut."
                )
            )
            return

        logger.info(
            "Wunsch hinzugefügt: %s | Kategorie: %s | Event: %s",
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
