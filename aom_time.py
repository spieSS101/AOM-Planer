import logging
from copy import deepcopy

import discord

from aom_embeds import create_event_layout
from aom_forms import MAX_TIME_LENGTH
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
            max_length=MAX_TIME_LENGTH,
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

    new_time = new_time.strip()

    if len(new_time) > MAX_TIME_LENGTH:

        await interaction.edit_original_response(
            content=(
                "Die Uhrzeit darf maximal "
                f"{MAX_TIME_LENGTH} Zeichen enthalten."
            )
        )
        return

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
            or interaction.channel_id != event_data["channel_id"]
        ):

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung ist ungültig."
                )
            )
            return

        if not can_edit_time(interaction, event_data):

            await interaction.edit_original_response(
                content=(
                    "Du darfst die Uhrzeit nicht bearbeiten."
                )
            )
            return

        previous_data = deepcopy(event_data)

        event_data["time"] = new_time

        event_data["page"] = 0

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

        except ValueError as error:

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.warning(
                "Uhrzeitänderung wegen Layoutlimit "
                "abgelehnt | Event: %s | Grund: %s",
                event_id,
                error
            )

            await interaction.edit_original_response(
                content=(
                    "Die Uhrzeit konnte nicht geändert werden."
                    "\n\n"
                    f"{error}"
                    "\n\n"
                    "Bitte versuche es mit einer kürzeren Eingabe."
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
                message.author.id != planer.bot.user.id
                or planer.is_start_message(message)
            ):

                raise ValueError(
                    "Ungültige Veranstaltungsnachricht."
                )

        except (discord.HTTPException, ValueError):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht geladen werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Veranstaltungsnachricht konnte "
                    "nicht geladen werden. "
                    "Die Uhrzeit wurde nicht geändert."
                )
            )
            return

        try:

            planer.save_events()

        except AOMStorageError:

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Uhrzeit konnte nicht gespeichert werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Uhrzeit konnte nicht dauerhaft "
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

            event_data.clear()

            event_data.update(
                previous_data
            )

            try:

                planer.save_events()

            except AOMStorageError:

                logger.exception(
                    "Vorherige Uhrzeit konnte nicht "
                    "dauerhaft wiederhergestellt werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die öffentliche Übersicht konnte "
                        "nicht aktualisiert werden. "
                        "Auch das Zurücksetzen der gespeicherten "
                        "Änderung ist fehlgeschlagen."
                    )
                )
                return

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht aktualisiert werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die öffentliche Übersicht konnte "
                    "nicht aktualisiert werden. "
                    "Die vorherige Uhrzeit wurde "
                    "wiederhergestellt."
                )
            )
            return

        logger.info(
            "Uhrzeit geändert | "
            "Event: %s | "
            "Nutzer: %s | "
            "Uhrzeit: %s",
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
