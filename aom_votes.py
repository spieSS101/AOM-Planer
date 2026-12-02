import logging

import discord

from aom_embeds import create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


async def toggle_vote(
    planer,
    interaction,
    event_id,
    date=None,
    category=None,
    wish_id=None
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

        if date is not None:

            if date not in event_data["dates"]:

                await interaction.followup.send(
                    "Dieser Termin existiert nicht mehr.",
                    ephemeral=True
                )
                return

            voters = event_data.setdefault(
                "date_votes", {}
            ).setdefault(date, [])

        else:

            wishes = event_data.get(
                "wishes", {}
            ).get(category, [])

            wish = next(
                (
                    wish for wish in wishes
                    if wish["wish_id"] == wish_id
                ),
                None
            )

            if wish is None:

                await interaction.followup.send(
                    "Dieser Wunsch existiert nicht mehr.",
                    ephemeral=True
                )
                return

            voters = wish.setdefault("votes", [])

        previous_votes = list(voters)
        previous_page = event_data.get("page", 0)

        user_id = interaction.user.id

        if user_id in voters:

            voters.remove(user_id)
            action = "zurückgezogen"

        else:

            voters.append(user_id)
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

            voters[:] = previous_votes
            event_data["page"] = previous_page

            logger.exception(
                "Abstimmung konnte nicht gespeichert werden."
            )

            await interaction.followup.send(
                "Deine Abstimmung konnte nicht gespeichert werden.",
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
                "Gespeicherte Abstimmung konnte "
                "in Discord nicht angezeigt werden."
            )

            await interaction.followup.send(
                "Deine Stimme wurde gespeichert, "
                "aber die öffentliche Übersicht konnte "
                "nicht aktualisiert werden.",
                ephemeral=True
            )
            return

        logger.info(
            "Stimme %s | Event: %s | Nutzer: %s",
            action,
            event_id,
            user_id
        )


async def toggle_date_vote(
    planer,
    interaction,
    event_id,
    date
):

    await toggle_vote(
        planer,
        interaction,
        event_id,
        date=date
    )


async def toggle_wish_vote(
    planer,
    interaction,
    event_id,
    category,
    wish_id
):

    await toggle_vote(
        planer,
        interaction,
        event_id,
        category=category,
        wish_id=wish_id
    )
