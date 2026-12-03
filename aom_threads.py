
import logging

import discord

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


THREAD_AUTO_ARCHIVE_DURATION = 1440
MAX_THREAD_NAME_LENGTH = 100


def get_thread_name(event_data):

    name = str(
        event_data.get("name") or "Veranstaltung"
    ).strip()

    return name[:MAX_THREAD_NAME_LENGTH]


def get_event_url(guild_id, event_data):

    return (
        f"https://discord.com/channels/"
        f"{guild_id}/"
        f'{event_data["channel_id"]}/'
        f'{event_data["message_id"]}'
    )


def get_thread_url(event_data):

    guild_id = event_data.get("guild_id")
    thread_id = event_data.get("thread_id")

    if not guild_id or not thread_id:

        return None

    return (
        f"https://discord.com/channels/"
        f"{guild_id}/{thread_id}"
    )


async def get_thread_channel(planer, event_data):

    channel_id = event_data["channel_id"]

    if channel_id not in planer.channel_ids:

        raise ValueError(
            "Veranstaltungskanal nicht freigegeben."
        )

    channel = planer.bot.get_channel(channel_id)

    if channel is None:

        channel = await planer.bot.fetch_channel(
            channel_id
        )

    if not isinstance(channel, discord.TextChannel):

        raise ValueError(
            "Ungültiger Veranstaltungskanal."
        )

    return channel


def validate_event_thread(
    thread,
    event_data
):

    if not isinstance(thread, discord.Thread):

        raise ValueError(
            "Der zugeordnete Kanal ist kein Thread."
        )

    if thread.parent_id != event_data["channel_id"]:

        raise ValueError(
            "Der Thread befindet sich nicht im "
            "zugehörigen Veranstaltungskanal."
        )

    if thread.id != event_data["message_id"]:

        raise ValueError(
            "Der Thread gehört nicht zur "
            "Veranstaltungsnachricht."
        )

    guild_id = event_data.get("guild_id")

    if (
        guild_id is not None
        and thread.guild.id != guild_id
    ):

        raise ValueError(
            "Der Thread gehört nicht zum "
            "zugehörigen Discord-Server."
        )

    return thread


async def get_event_thread(
    planer,
    event_data
):

    thread_id = (
        event_data.get("thread_id")
        or event_data.get("message_id")
    )

    if not thread_id:

        return None

    if event_data["channel_id"] not in planer.channel_ids:

        raise ValueError(
            "Veranstaltungskanal nicht freigegeben."
        )

    if thread_id != event_data.get("message_id"):

        raise ValueError(
            "Ungültige Threadzuordnung."
        )

    thread = planer.bot.get_channel(thread_id)

    if thread is None:

        try:

            thread = await planer.bot.fetch_channel(
                thread_id
            )

        except discord.NotFound:

            return None

    return validate_event_thread(
        thread,
        event_data
    )


def create_thread_reference_view(
    guild_id,
    event_data
):

    view = discord.ui.View(
        timeout=None
    )

    view.add_item(
        discord.ui.Button(
            label="Zur Veranstaltung",
            emoji="📅",
            style=discord.ButtonStyle.link,
            url=get_event_url(
                guild_id,
                event_data
            )
        )
    )

    return view


def is_thread_reference_message(
    planer,
    message,
    event_data
):

    if planer.bot.user is None:

        return False

    if message.author.id != planer.bot.user.id:

        return False

    expected_url = get_event_url(
        message.guild.id,
        event_data
    )

    return any(
        getattr(component, "url", None)
        == expected_url
        for row in message.components
        for component in getattr(
            row,
            "children",
            []
        )
    )


async def find_thread_reference_message(
    planer,
    thread,
    event_data
):

    reference_id = event_data.get(
        "thread_reference_message_id"
    )

    if reference_id:

        try:

            message = await thread.fetch_message(
                reference_id
            )

            if is_thread_reference_message(
                planer,
                message,
                event_data
            ):

                return message

        except discord.NotFound:

            pass

    async for message in thread.history(
        limit=None,
        oldest_first=True
    ):

        if is_thread_reference_message(
            planer,
            message,
            event_data
        ):

            return message

    return None


async def ensure_thread_reference(
    planer,
    thread,
    event_data
):

    validate_event_thread(
        thread,
        event_data
    )

    message = await find_thread_reference_message(
        planer,
        thread,
        event_data
    )

    event_name = discord.utils.escape_markdown(
        get_thread_name(event_data)
    )

    content = (
        f"## {event_name}\n"
        "Hier könnt ihr euch zur Veranstaltung "
        "austauschen.\n\n"
        "Über den folgenden Button gelangt ihr "
        "direkt zur Veranstaltungsübersicht."
    )

    view = create_thread_reference_view(
        thread.guild.id,
        event_data
    )

    was_archived = thread.archived
    reopened = False

    try:

        if message is None or not message.pinned:

            if thread.archived:

                await thread.edit(
                    archived=False,
                    reason=(
                        "Veranstaltungsverlinkung "
                        "wiederherstellen"
                    )
                )

                reopened = True

        if message is None:

            message = await thread.send(
                content=content,
                view=view,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        event_data[
            "thread_reference_message_id"
        ] = message.id

        if not message.pinned:

            await message.pin(
                reason=(
                    "Verlinkung zur "
                    "AOM-Veranstaltung"
                )
            )

        return message

    finally:

        if was_archived and reopened:

            try:

                await thread.edit(
                    archived=True,
                    reason=(
                        "Ursprünglichen Archivstatus "
                        "wiederherstellen"
                    )
                )

            except discord.HTTPException:

                logger.warning(
                    "Archivstatus konnte nicht "
                    "wiederhergestellt werden | "
                    "Thread: %s",
                    thread.id
                )


async def ensure_event_thread(
    planer,
    event_data,
    message=None
):

    channel = await get_thread_channel(
        planer,
        event_data
    )

    if message is None:

        message = await channel.fetch_message(
            event_data["message_id"]
        )

    if (
        planer.bot.user is None
        or message.author.id != planer.bot.user.id
        or message.channel.id != channel.id
        or message.id != event_data["message_id"]
        or planer.is_start_message(message)
    ):

        raise ValueError(
            "Ungültige Veranstaltungsnachricht."
        )

    thread = await get_event_thread(
        planer,
        event_data
    )

    if thread is None:

        try:

            thread = await message.create_thread(
                name=get_thread_name(
                    event_data
                ),
                auto_archive_duration=(
                    THREAD_AUTO_ARCHIVE_DURATION
                ),
                reason=(
                    "Thread für AOM-Veranstaltung"
                )
            )

        except discord.HTTPException:

            # Falls der Thread bereits erstellt wurde,
            # beispielsweise vor einem Verbindungsabbruch,
            # wird die vorhandene Zuordnung wiederhergestellt.

            thread = await get_event_thread(
                planer,
                event_data
            )

            if thread is None:

                raise

    validate_event_thread(
        thread,
        event_data
    )

    event_data["guild_id"] = channel.guild.id
    event_data["thread_id"] = thread.id

    # Die Threadzuordnung wird bereits vor dem
    # Erstellen der Rückverlinkung gespeichert.

    planer.save_events()

    await ensure_thread_reference(
        planer,
        thread,
        event_data
    )

    planer.save_events()

    logger.info(
        "Veranstaltungsthread verfügbar | "
        "Event: %s | Thread: %s",
        event_data["event_id"],
        thread.id
    )

    return thread


async def restore_event_thread(
    planer,
    event_data,
    message=None
):

    try:

        return await ensure_event_thread(
            planer,
            event_data,
            message=message
        )

    except (
        discord.HTTPException,
        AOMStorageError,
        ValueError,
        TypeError,
        KeyError
    ):

        logger.exception(
            "Veranstaltungsthread konnte nicht "
            "wiederhergestellt werden | Event: %s",
            event_data.get("event_id")
        )

        return None


async def delete_event_thread(
    planer,
    event_data
):

    thread = await get_event_thread(
        planer,
        event_data
    )

    if thread is not None:

        try:

            await thread.delete(
                reason=(
                    "Zugehörige AOM-Veranstaltung "
                    "wurde gelöscht"
                )
            )

        except discord.NotFound:

            pass

        logger.info(
            "Veranstaltungsthread gelöscht | "
            "Event: %s | Thread: %s",
            event_data.get("event_id"),
            thread.id
        )

    event_data.pop(
        "thread_id",
        None
    )

    event_data.pop(
        "thread_reference_message_id",
        None
    )
