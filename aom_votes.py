import logging
from copy import deepcopy

import discord

from aom_embeds import (
    create_event_layout,
    WISH_CATEGORIES
)

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


async def update_votes(
    planer,
    interaction,
    event_id,
    category=None,
    selected_values=None,
    toggle_value=None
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

        if category is None:

            dates = event_data.get("dates", [])

            valid_values = set(dates)

            if toggle_value is not None:

                if toggle_value not in valid_values:

                    await interaction.followup.send(
                        "Dieser Termin existiert nicht mehr.",
                        ephemeral=True
                    )
                    return

            elif not selected.issubset(valid_values):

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

                if toggle_value is not None:

                    if date != toggle_value:
                        continue

                    should_vote = user_id not in voters

                else:

                    should_vote = date in selected

                voters[:] = [
                    voter for voter in voters
                    if voter != user_id
                ]

                if should_vote:

                    voters.append(user_id)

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

            if toggle_value is not None:

                toggle_value = str(toggle_value)

                if toggle_value not in valid_values:

                    await interaction.followup.send(
                        "Dieser Wunsch existiert nicht mehr.",
                        ephemeral=True
                    )
                    return

            elif not selected.issubset(valid_values):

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

                if toggle_value is not None:

                    if wish_id != toggle_value:
                        continue

                    should_vote = user_id not in voters

                else:

                    should_vote = wish_id in selected

                voters[:] = [
                    voter for voter in voters
                    if voter != user_id
                ]

                if should_vote:

                    voters.append(user_id)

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
                "Abstimmung konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Deine Abstimmung konnte nicht "
                "gespeichert werden.",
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
            "Kategorie: %s",
            event_id,
            user_id,
            category or "dates"
        )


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
        toggle_value=date
    )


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
        toggle_value=wish_id
    )
