import logging

import discord

from aom_embeds import create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


async def toggle_attendance(
    planer,
    interaction,
    event_id
):

    await interaction.response.defer()

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )
            return

        if (
            interaction.channel_id != event_data["channel_id"]
            or interaction.message is None
            or interaction.message.id != event_data["message_id"]
        ):

            await interaction.followup.send(
                "Diese Veranstaltung ist ungültig.",
                ephemeral=True
            )
            return

        attendees = event_data.setdefault(
            "attendees", []
        )

        previous_attendees = list(attendees)
        previous_page = event_data.get("page", 0)

        user_id = interaction.user.id

        if user_id in attendees:

            attendees.remove(user_id)

            action = "zurückgezogen"

        else:

            attendees.append(user_id)

            action = "abgegeben"

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=previous_page
            )

            event_data["page"] = layout.page

            planer.save_events()

        except (AOMStorageError, ValueError):

            attendees[:] = previous_attendees

            event_data["page"] = previous_page

            logger.exception(
                "Teilnahmezusage konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Deine Teilnahme konnte nicht gespeichert werden.",
                ephemeral=True
            )
            return

        try:

            await interaction.message.edit(
                view=layout,
                allowed_mentions=discord.AllowedMentions.none()
            )

        except (discord.HTTPException, ValueError):

            logger.exception(
                "Teilnehmerübersicht konnte nicht aktualisiert werden."
            )

            await interaction.followup.send(
                "Deine Änderung wurde gespeichert, "
                "aber die öffentliche Übersicht konnte "
                "nicht aktualisiert werden.",
                ephemeral=True
            )
            return

        logger.info(
            "Teilnahmezusage %s | Event: %s | Nutzer: %s",
            action,
            event_id,
            user_id
        )


async def show_attendees(
    planer,
    interaction,
    event_id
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

        if (
            interaction.channel_id != event_data["channel_id"]
            or interaction.message is None
            or interaction.message.id != event_data["message_id"]
        ):

            await interaction.edit_original_response(
                content="Diese Veranstaltung ist ungültig."
            )
            return

        attendees = list(
            event_data.get("attendees", [])
        )

    if not attendees:

        await interaction.edit_original_response(
            content=(
                "**👥 Zugesagte Teilnehmer (0)**\n\n"
                "Bisher hat noch niemand zugesagt."
            )
        )
        return

    chunks = []

    content = (
        f"**👥 Zugesagte Teilnehmer ({len(attendees)})**\n\n"
    )

    for user_id in attendees:

        line = f"• <@{user_id}>\n"

        if len(content) + len(line) > 1900:

            chunks.append(content)

            content = "**👥 Weitere Teilnehmer**\n\n"

        content += line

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
