
import logging
from copy import deepcopy

import discord

from aom_embeds import (
    create_event_layout,
    WISH_CATEGORIES
)

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


CLEAR_VOTES_VALUE = "__clear_votes__"


# ============================================================
# ABSTIMMUNG AKTUALISIEREN
# ============================================================

async def update_votes(
    planer,
    interaction,
    event_id,
    category=None,
    selected_values=None,
    toggle_value=None
):

    await interaction.response.defer(
        thinking=False
    )

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )
            return

        if (
            interaction.channel_id not in planer.channel_ids
            or interaction.channel_id != event_data["channel_id"]
            or interaction.message is None
            or interaction.message.id != event_data["message_id"]
            or planer.bot.user is None
            or interaction.message.author.id != planer.bot.user.id
            or planer.is_start_message(interaction.message)
        ):

            await interaction.followup.send(
                "Diese Abstimmung ist ungültig.",
                ephemeral=True
            )
            return

        user_id = interaction.user.id

        previous_data = deepcopy(event_data)

        selected = {
            str(value)
            for value in (selected_values or [])
        }

        # ====================================================
        # ABSTIMMUNGSLOGIK
        # ====================================================

        # Stimmen werden grundsätzlich nur hinzugefügt.
        # Bereits vorhandene Stimmen bleiben erhalten.
        # Eine leere Auswahl verändert keine Stimmen.
        # Nur die ausdrückliche Rücknahmeoption entfernt Stimmen.

        clear_votes = CLEAR_VOTES_VALUE in selected

        if clear_votes:

            selected.clear()

        elif toggle_value is not None:

            # Kompatibilität mit bisherigen Abstimmungsfunktionen.
            # Auch hier werden Stimmen nur hinzugefügt.

            selected.add(str(toggle_value))

        if not selected and not clear_votes:

            return

        changed = False

        # ====================================================
        # TERMINABSTIMMUNG
        # ====================================================

        if category is None:

            dates = event_data.get("dates", [])

            valid_values = set(dates)

            if not selected.issubset(valid_values):

                await interaction.followup.send(
                    "Mindestens ein ausgewählter Termin "
                    "existiert nicht mehr. "
                    "Bitte stimme erneut ab.",
                    ephemeral=True
                )
                return

            date_votes = event_data.setdefault(
                "date_votes", {}
            )

            for date in dates:

                voters = date_votes.setdefault(
                    date, []
                )

                # Ausschließlich eigene Stimmen entfernen,
                # wenn die Rücknahmeoption ausgewählt wurde.

                if clear_votes:

                    if user_id in voters:

                        voters[:] = [
                            voter
                            for voter in voters
                            if voter != user_id
                        ]

                        changed = True

                    continue

                # Neue Stimmen ergänzen.
                # Bestehende Stimmen bleiben unverändert.

                if date in selected:

                    if user_id not in voters:

                        voters.append(user_id)

                        changed = True

        # ====================================================
        # WUNSCHABSTIMMUNG
        # ====================================================

        else:

            if category not in WISH_CATEGORIES:

                await interaction.followup.send(
                    "Diese Wunschkategorie ist ungültig.",
                    ephemeral=True
                )
                return

            wishes = event_data.get(
                "wishes", {}
            ).get(category, [])

            valid_values = {
                str(wish["wish_id"])
                for wish in wishes
            }

            if not selected.issubset(valid_values):

                await interaction.followup.send(
                    "Mindestens ein ausgewählter Wunsch "
                    "existiert nicht mehr. "
                    "Bitte stimme erneut ab.",
                    ephemeral=True
                )
                return

            for wish in wishes:

                wish_id = str(
                    wish["wish_id"]
                )

                voters = wish.setdefault(
                    "votes", []
                )

                # Ausschließlich eigene Stimmen entfernen,
                # wenn die Rücknahmeoption ausgewählt wurde.

                if clear_votes:

                    if user_id in voters:

                        voters[:] = [
                            voter
                            for voter in voters
                            if voter != user_id
                        ]

                        changed = True

                    continue

                # Neue Stimmen ergänzen.
                # Doppelte Stimmen werden verhindert.

                if wish_id in selected:

                    if user_id not in voters:

                        voters.append(user_id)

                        changed = True

        # ====================================================
        # UNVERÄNDERTE ABSTIMMUNG
        # ====================================================

        # Wenn keine Stimme hinzugefügt oder entfernt wurde,
        # ist keine Speicherung notwendig.

        if not changed:

            event_data.clear()

            event_data.update(
                previous_data
            )

            # Dropdown trotzdem zurücksetzen.
            # Dadurch bleibt die Auswahl nicht sichtbar hängen.

            try:

                layout = create_event_layout(
                    planer,
                    event_data,
                    page=0
                )

                await interaction.message.edit(
                    view=layout,
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

            except (
                discord.HTTPException,
                ValueError,
                TypeError,
                KeyError
            ):

                logger.exception(
                    "Abstimmungsmenü konnte nicht "
                    "zurückgesetzt werden."
                )

            return

        # ====================================================
        # LAYOUT ERSTELLEN
        # ====================================================

        try:

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

            event_data["page"] = 0

        except (ValueError, TypeError, KeyError):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Abstimmungslayout konnte nicht "
                "erstellt werden."
            )

            await interaction.followup.send(
                "Die Abstimmung konnte nicht "
                "verarbeitet werden. "
                "Deine bisherigen Stimmen bleiben erhalten.",
                ephemeral=True
            )
            return

        # ====================================================
        # ABSTIMMUNG SPEICHERN
        # ====================================================

        try:

            planer.save_events()

        except (AOMStorageError, ValueError):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Abstimmung konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Deine Abstimmung konnte nicht "
                "gespeichert werden.",
                ephemeral=True
            )
            return

        # ====================================================
        # ÖFFENTLICHE VERANSTALTUNG AKTUALISIEREN
        # ====================================================

        try:

            await interaction.message.edit(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        except (discord.HTTPException, ValueError):

            logger.exception(
                "Gespeicherte Abstimmung konnte "
                "in Discord nicht angezeigt werden."
            )

            await interaction.followup.send(
                "Deine Abstimmung wurde gespeichert, "
                "aber die öffentliche Übersicht konnte "
                "nicht aktualisiert werden.",
                ephemeral=True
            )
            return

        logger.info(
            "Abstimmung aktualisiert | "
            "Event: %s | "
            "Nutzer: %s | "
            "Kategorie: %s | "
            "Aktion: %s",
            event_id,
            user_id,
            category or "dates",
            "Stimmen entfernt"
            if clear_votes
            else "Stimmen hinzugefügt"
        )


# ============================================================
# TERMINSTIMMEN HINZUFÜGEN
# ============================================================

async def set_date_votes(
    planer,
    interaction,
    event_id,
    selected_dates
):

    await update_votes(
        planer,
        interaction,
        event_id,
        selected_values=selected_dates
    )


# ============================================================
# WUNSCHSTIMMEN HINZUFÜGEN
# ============================================================

async def set_wish_votes(
    planer,
    interaction,
    event_id,
    category,
    selected_wish_ids
):

    await update_votes(
        planer,
        interaction,
        event_id,
        category=category,
        selected_values=selected_wish_ids
    )


# ============================================================
# TERMINSTIMMEN ZURÜCKNEHMEN
# ============================================================

async def clear_date_votes(
    planer,
    interaction,
    event_id
):

    await update_votes(
        planer,
        interaction,
        event_id,
        selected_values=[CLEAR_VOTES_VALUE]
    )


# ============================================================
# WUNSCHSTIMMEN ZURÜCKNEHMEN
# ============================================================

async def clear_wish_votes(
    planer,
    interaction,
    event_id,
    category
):

    await update_votes(
        planer,
        interaction,
        event_id,
        category=category,
        selected_values=[CLEAR_VOTES_VALUE]
    )


# ============================================================
# EINZELNE TERMINSTIMME HINZUFÜGEN
# Kompatibilität mit bisherigen Funktionen
# ============================================================

async def toggle_date_vote(
    planer,
    interaction,
    event_id,
    date
):

    await update_votes(
        planer,
        interaction,
        event_id,
        selected_values=[date]
    )


# ============================================================
# EINZELNE WUNSCHSTIMME HINZUFÜGEN
# Kompatibilität mit bisherigen Funktionen
# ============================================================

async def toggle_wish_vote(
    planer,
    interaction,
    event_id,
    category,
    wish_id
):

    await update_votes(
        planer,
        interaction,
        event_id,
        category=category,
        selected_values=[wish_id]
    )
