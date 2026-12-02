import logging

import discord

from aom_embeds import create_event_layout


logger = logging.getLogger(__name__)


def register_event_views(planer):

    for event_id, event_data in planer.events.items():

        layout = create_event_layout(
            planer,
            event_data,
            page=event_data.get("page", 0)
        )

        planer.bot.add_view(
            layout,
            message_id=event_data["message_id"]
        )

        logger.info(
            "Veranstaltungsbuttons registriert: %s",
            event_id
        )


async def restore_events(planer):

    async with planer.event_lock:

        removed_events = []

        for event_id, event_data in list(
            planer.events.items()
        ):

            try:

                channel = planer.bot.get_channel(
                    event_data["channel_id"]
                )

                if channel is None:
                    channel = await planer.bot.fetch_channel(
                        event_data["channel_id"]
                    )

                if not isinstance(
                    channel, discord.TextChannel
                ):
                    logger.warning(
                        "Ungültiger Veranstaltungskanal: %s",
                        event_id
                    )
                    continue

                message = await channel.fetch_message(
                    event_data["message_id"]
                )

                if message.author.id != planer.bot.user.id:

                    logger.warning(
                        "Veranstaltungsnachricht gehört "
                        "nicht zum AOM Planer: %s",
                        event_id
                    )

                    continue

                layout = create_event_layout(
                    planer,
                    event_data,
                    page=event_data.get("page", 0)
                )

                await message.edit(
                    view=layout,
                    allowed_mentions=discord.AllowedMentions.none()
                )

                event_data["page"] = layout.page

                logger.info(
                    "Veranstaltung wiederhergestellt: %s",
                    event_data["name"]
                )

            except discord.NotFound:

                removed_events.append(event_id)

                logger.warning(
                    "Veranstaltung existiert nicht mehr: %s",
                    event_id
                )

            except (discord.HTTPException, ValueError):

                logger.exception(
                    "Veranstaltung konnte nicht "
                    "wiederhergestellt werden: %s",
                    event_id
                )

        for event_id in removed_events:
            del planer.events[event_id]

        planer.save_events()
