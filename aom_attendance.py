import logging
from copy import deepcopy

import discord

from aom_embeds import create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


async def update_attendance(
    planer,
    interaction,
    event_id,
    status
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

        if status not in ("attendees", "declined"):

            await interaction.followup.send(
                "Ungültiger Teilnahmestatus.",
                ephemeral=True
            )
            return

        previous_data = deepcopy(event_data)

        attendees = event_data.setdefault(
            "attendees", []
        )

        declined = event_data.setdefault(
            "declined", []
        )

        user_id = interaction.user.id

        target = (
            attendees
            if status == "attendees"
            else declined
        )

        already_selected = user_id in target

        attendees[:] = [
            voter for voter in attendees
            if voter != user_id
        ]

        declined[:] = [
            voter for voter in declined
            if voter != user_id
        ]

        if already_selected:

            action = "zurückgezogen"

        else:

            target.append(user_id)

            action = (
                "zugesagt"
                if status == "attendees"
                else "abgesagt"
            )

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

            event_data["page"] = 0

            planer.save_events()

        except (AOMStorageError, ValueError):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Teilnahmestatus konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Deine Änderung konnte nicht gespeichert werden.",
                ephemeral=True
            )
            return

        try:

            await interaction.message.edit(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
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
            "Teilnahme aktualisiert | "
            "Aktion: %s | "
            "Event: %s | "
            "Nutzer: %s",
            action,
            event_id,
            user_id
        )


async def toggle_attendance(
    planer,
    interaction,
    event_id
):

    await update_attendance(
        planer,
        interaction,
        event_id,
        status="attendees"
    )


async def toggle_decline(
    planer,
    interaction,
    event_id
):

    await update_attendance(
        planer,
        interaction,
        event_id,
        status="declined"
    )


def build_participant_chunks(
    heading,
    users,
    empty_message
):

    chunks = []

    content = (
        f"## {heading} ({len(users)})\n\n"
    )

    if not users:

        return [
            content + empty_message
        ]

    for user_id in users:

        line = f"• <@{user_id}>\n"

        if len(content) + len(line) > 1900:

            chunks.append(content)

            content = (
                f"## {heading} – Fortsetzung\n\n"
            )

        content += line

    if content:

        chunks.append(content)

    return chunks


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
                content=(
                    "Diese Veranstaltung existiert nicht mehr."
                )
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

        declined = list(
            event_data.get("declined", [])
        )

    accepted_chunks = build_participant_chunks(
        "✅ Zusagen",
        attendees,
        "Bisher hat noch niemand zugesagt."
    )

    declined_chunks = build_participant_chunks(
        "❌ Absagen",
        declined,
        "Bisher hat noch niemand abgesagt."
    )

    chunks = accepted_chunks + declined_chunks

    combined_chunks = []

    current_content = ""

    for chunk in chunks:

        separator = (
            "\n\n"
            if current_content
            else ""
        )

        if (
            len(current_content)
            + len(separator)
            + len(chunk)
            > 1900
        ):

            combined_chunks.append(
                current_content
            )

            current_content = chunk

        else:

            current_content += (
                separator + chunk
            )

    if current_content:

        combined_chunks.append(
            current_content
        )

    await interaction.edit_original_response(
        content=combined_chunks[0],
        allowed_mentions=(
            discord.AllowedMentions.none()
        )
    )

    for chunk in combined_chunks[1:]:

        await interaction.followup.send(
            chunk,
            ephemeral=True,
            allowed_mentions=(
                discord.AllowedMentions.none()
            )
        )
