import logging

import discord

from aom_embeds import create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


def can_edit_time(interaction, event_data):

    return (
        interaction.user.id == event_data["creator_id"]
        or (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        )
    )


class AOMTimeModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        current_time
    ):

        super().__init__(
            title="Uhrzeit bearbeiten",
            timeout=600
        )

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id

        self.event_time = discord.ui.TextInput(
            label="Uhrzeit",
            placeholder="z.B. 20 Uhr, Abends, Ganztägig",
            default=current_time or None,
            max_length=100,
            required=False
        )

        self.add_item(self.event_time)

    async def on_submit(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Dieses Formular gehört einem anderen Nutzer.",
                ephemeral=True
            )
            return

        await update_event_time(
            self.planer,
            interaction,
            self.event_id,
            self.event_time.value.strip()
        )


async def open_time_modal(
    planer,
    interaction,
    event_id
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

    if not can_edit_time(interaction, event_data):

        await interaction.response.send_message(
            "Nur der Veranstalter und Administratoren "
            "dürfen die Uhrzeit bearbeiten.",
            ephemeral=True
        )
        return

    await interaction.response.send_modal(
        AOMTimeModal(
            planer,
            event_id,
            interaction.user.id,
            event_data.get("time", "")
        )
    )


async def update_event_time(
    planer,
    interaction,
    event_id,
    new_time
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
                content="Diese Veranstaltung ist ungültig."
            )
            return

        if not can_edit_time(interaction, event_data):

            await interaction.edit_original_response(
                content="Du darfst die Uhrzeit nicht bearbeiten."
            )
            return

        previous_time = event_data.get("time", "")
        previous_page = event_data.get("page", 0)

        event_data["time"] = new_time

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=previous_page
            )

            event_data["page"] = layout.page

            planer.save_events()

        except (AOMStorageError, ValueError):

            event_data["time"] = previous_time
            event_data["page"] = previous_page

            logger.exception(
                "Uhrzeit konnte nicht gespeichert werden."
            )

            await interaction.edit_original_response(
                content="Die Uhrzeit konnte nicht gespeichert werden."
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
                "Gespeicherte Uhrzeit konnte "
                "in Discord nicht angezeigt werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Uhrzeit wurde gespeichert, "
                    "aber die öffentliche Übersicht "
                    "konnte nicht aktualisiert werden."
                )
            )
            return

        logger.info(
            "Uhrzeit geändert | Event: %s | Nutzer: %s | Uhrzeit: %s",
            event_id,
            interaction.user.id,
            new_time or "Nicht festgelegt"
        )

    try:

        await interaction.delete_original_response()

    except discord.HTTPException:

        logger.warning(
            "Temporäre Antwort konnte nicht entfernt werden."
        )
