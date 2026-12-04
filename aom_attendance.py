
import logging

from copy import deepcopy

import discord

from aom_embeds import (
    create_event_layout,
    get_interaction_event
)

from aom_storage import AOMStorageError

from aom_votes import get_vote_message


logger = logging.getLogger(__name__)


# ============================================================
# TEILNAHMESTATUS AKTUALISIEREN
# ============================================================

async def update_attendance(
    planer,
    interaction,
    event_id,
    status
):

    await interaction.response.defer(
        thinking=False
    )

    async with planer.event_lock:

        # ====================================================
        # VERANSTALTUNG UND ZUGRIFF ÜBERPRÜFEN
        # ====================================================

        event_data = get_interaction_event(
            planer,
            interaction,
            event_id,
            require_event_message=True
        )

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung ist nicht mehr verfügbar "
                "oder du besitzt keine Zugriffsberechtigung.",
                ephemeral=True
            )

            return

        if status not in (
            "attendees",
            "declined"
        ):

            await interaction.followup.send(
                "Ungültiger Teilnahmestatus.",
                ephemeral=True
            )

            return

        # ====================================================
        # BISHERIGEN TEILNAHMESTATUS SICHERN
        # ====================================================

        previous_data = deepcopy(
            event_data
        )

        attendees = event_data.setdefault(
            "attendees",
            []
        )

        declined = event_data.setdefault(
            "declined",
            []
        )

        user_id = interaction.user.id

        target = (
            attendees
            if status == "attendees"
            else declined
        )

        already_selected = (
            user_id in target
        )

        # ====================================================
        # BISHERIGE ZU- ODER ABSAGE ENTFERNEN
        # ====================================================

        # Ein Nutzer kann niemals gleichzeitig
        # zugesagt und abgesagt haben.

        attendees[:] = [
            voter
            for voter in attendees
            if voter != user_id
        ]

        declined[:] = [
            voter
            for voter in declined
            if voter != user_id
        ]

        # ====================================================
        # NEUEN TEILNAHMESTATUS SETZEN
        # ====================================================

        if already_selected:

            # Erneuter Klick auf denselben Button:
            # Bisherige Zu- oder Absage zurücknehmen.

            action = "zurückgezogen"

        else:

            # Neue Zu- oder Absage hinzufügen.

            target.append(user_id)

            action = (
                "zugesagt"
                if status == "attendees"
                else "abgesagt"
            )

        # ====================================================
        # PLANUNGSÜBERSICHT VORBEREITEN
        # ====================================================

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

            message = await get_vote_message(
                planer,
                interaction,
                event_data
            )

            event_data["page"] = 0

        except (
            discord.HTTPException,
            ValueError,
            TypeError,
            KeyError
        ):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Teilnahmestatus konnte nicht "
                "vorbereitet werden | Event: %s",
                event_id
            )

            await interaction.followup.send(
                "Deine Änderung konnte nicht verarbeitet "
                "werden. Dein bisheriger Teilnahmestatus "
                "bleibt erhalten.",
                ephemeral=True
            )

            return

        # ====================================================
        # TEILNAHMESTATUS DAUERHAFT SPEICHERN
        # ====================================================

        try:

            planer.save_events()

        except (
            AOMStorageError,
            ValueError
        ):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Teilnahmestatus konnte nicht "
                "gespeichert werden | Event: %s",
                event_id
            )

            await interaction.followup.send(
                "Deine Änderung konnte nicht "
                "gespeichert werden.",
                ephemeral=True
            )

            return

        # ====================================================
        # PLANUNGSÜBERSICHT AKTUALISIEREN
        # ====================================================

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

            logger.exception(
                "Teilnehmerübersicht konnte nicht "
                "aktualisiert werden | Event: %s",
                event_id
            )

            await interaction.followup.send(
                "Deine Änderung wurde gespeichert, "
                "aber die Planungsübersicht konnte "
                "nicht aktualisiert werden.",
                ephemeral=True
            )

            return

        # ====================================================
        # ÄNDERUNG PROTOKOLLIEREN
        # ====================================================

        logger.info(
            "Teilnahme aktualisiert | "
            "Aktion: %s | "
            "Event: %s | "
            "Nutzer: %s | "
            "Personenkreis: %s",
            action,
            event_id,
            user_id,
            event_data.get(
                "audience_role_id",
                "legacy"
            )
        )

        # Keine zusätzliche Erfolgsnachricht.


# ============================================================
# ZUSAGE
# ============================================================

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


# ============================================================
# ABSAGE
# ============================================================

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


# ============================================================
# TEILNEHMERLISTE FORMATIEREN
# ============================================================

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

        # Discord-Nachrichten dürfen das
        # Zeichenlimit nicht überschreiten.

        if len(content) + len(line) > 1900:

            chunks.append(
                content
            )

            content = (
                f"## {heading} – Fortsetzung\n\n"
            )

        content += line

    if content:

        chunks.append(
            content
        )

    return chunks


# ============================================================
# TEILNEHMERLISTEN ZUSAMMENFÜHREN
# ============================================================

def combine_participant_chunks(chunks):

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

            if current_content:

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

    return combined_chunks


# ============================================================
# TEILNEHMER PRIVAT ANZEIGEN
# ============================================================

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

        # ====================================================
        # VERANSTALTUNG UND PERSONENKREIS ÜBERPRÜFEN
        # ====================================================

        event_data = get_interaction_event(
            planer,
            interaction,
            event_id,
            require_event_message=True
        )

        if event_data is None:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung ist nicht "
                    "mehr verfügbar oder du besitzt "
                    "keine Zugriffsberechtigung."
                )
            )

            return

        # ====================================================
        # AKTUELLE TEILNAHMEDATEN ÜBERNEHMEN
        # ====================================================

        attendees = list(
            event_data.get(
                "attendees",
                []
            )
        )

        declined = list(
            event_data.get(
                "declined",
                []
            )
        )

    # ========================================================
    # ZUSAGEN FORMATIEREN
    # ========================================================

    accepted_chunks = build_participant_chunks(
        "✅ Zusagen",
        attendees,
        "Bisher hat noch niemand zugesagt."
    )

    # ========================================================
    # ABSAGEN FORMATIEREN
    # ========================================================

    declined_chunks = build_participant_chunks(
        "❌ Absagen",
        declined,
        "Bisher hat noch niemand abgesagt."
    )

    # ========================================================
    # TEILNEHMERÜBERSICHT ZUSAMMENSTELLEN
    # ========================================================

    chunks = (
        accepted_chunks
        + declined_chunks
    )

    combined_chunks = (
        combine_participant_chunks(
            chunks
        )
    )

    # ========================================================
    # PRIVATE TEILNEHMERÜBERSICHT SENDEN
    # ========================================================

    try:

        await interaction.edit_original_response(
            content=combined_chunks[0],
            allowed_mentions=(
                discord.AllowedMentions.none()
            )
        )

        # Weitere Nachrichten werden ausschließlich
        # bei besonders langen Teilnehmerlisten benötigt.
        #
        # Alle Nachrichten bleiben privat sichtbar.

        for chunk in combined_chunks[1:]:

            await interaction.followup.send(
                chunk,
                ephemeral=True,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

    except discord.HTTPException:

        logger.exception(
            "Private Teilnehmerübersicht konnte "
            "nicht angezeigt werden | Event: %s",
            event_id
        )
