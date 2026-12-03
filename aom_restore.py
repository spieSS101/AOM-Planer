import logging

import discord

from aom_embeds import create_event_layout

from aom_location_edit import (
    restore_location_message,
    delete_location_message
)

from aom_storage import AOMStorageError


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

            if (
                event_data["channel_id"]
                not in planer.channel_ids
            ):

                logger.warning(
                    "Wiederherstellung verweigert: "
                    "Kanal nicht freigegeben | Event: %s",
                    event_id
                )

                continue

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

                if (
                    message.author.id != planer.bot.user.id
                    or planer.is_start_message(message)
                ):

                    logger.warning(
                        "Ungültige Veranstaltungsnachricht: %s",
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

                logger.warning(
                    "Veranstaltung existiert nicht mehr: %s",
                    event_id
                )

                try:

                    await delete_location_message(
                        planer,
                        event_data
                    )

                except discord.NotFound:

                    event_data.pop(
                        "location_message_id",
                        None
                    )

                except (
                    discord.HTTPException,
                    ValueError
                ):

                    logger.exception(
                        "Verbliebene Standortnachricht "
                        "konnte nicht entfernt werden: %s",
                        event_id
                    )

                    continue

                removed_events.append(event_id)

                continue

            except (
                discord.HTTPException,
                ValueError
            ):

                logger.exception(
                    "Veranstaltung konnte nicht "
                    "wiederhergestellt werden: %s",
                    event_id
                )

                continue

            try:

                await restore_location_message(
                    planer,
                    event_data
                )

            except (
                discord.HTTPException,
                AOMStorageError,
                ValueError
            ):

                logger.exception(
                    "Standortnachricht konnte nicht "
                    "wiederhergestellt werden: %s",
                    event_id
                )

        removed_data = {}

        for event_id in removed_events:

            removed_data[event_id] = (
                planer.events.pop(event_id)
            )

        try:

            planer.save_events()

        except AOMStorageError:

            planer.events.update(
                removed_data
            )

            logger.exception(
                "Wiederhergestellte Veranstaltungen "
                "konnten nicht gespeichert werden."
            )

            raise

        logger.info(
            "Wiederherstellung abgeschlossen | "
            "Aktive Veranstaltungen: %s | "
            "Entfernte Veranstaltungen: %s",
            len(planer.events),
            len(removed_events)
        )
