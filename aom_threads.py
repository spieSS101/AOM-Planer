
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


# ============================================================
# VERANSTALTUNGSTHREAD ERSTELLEN
# ============================================================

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

            # Bereits vorhandene Threads wiederverwenden,
            # um doppelte Threads zu verhindern.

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

    # Der Thread wird ausschließlich erstellt und
    # der Veranstaltung zugeordnet.
    #
    # Es werden keine Nachrichten gesendet,
    # angepinnt oder wiederhergestellt.

    planer.save_events()

    logger.info(
        "Veranstaltungsthread verfügbar | "
        "Event: %s | Thread: %s",
        event_data["event_id"],
        thread.id
    )

    return thread


# ============================================================
# VERANSTALTUNGSTHREAD WIEDERHERSTELLEN
# ============================================================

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


# ============================================================
# VERANSTALTUNGSTHREAD ENDGÜLTIG LÖSCHEN
# ============================================================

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
