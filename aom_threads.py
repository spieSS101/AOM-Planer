
import logging

import discord

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)

THREAD_AUTO_ARCHIVE_DURATION = 10080
MAX_THREAD_NAME_LENGTH = 100

THREAD_REFERENCE_TEXT = (
    "Hier ist Platz für gemeinsame Absprachen, "
    "Ideen und offene Fragen."
)

THREAD_REFERENCE_BUTTON = "Zurück zur Übersicht"


# ============================================================
# THREADNAME UND VERLINKUNGEN
# ============================================================

def get_thread_name(event_data):

    name = str(
        event_data.get("name") or "Veranstaltung"
    ).strip()

    return (
        name or "Veranstaltung"
    )[:MAX_THREAD_NAME_LENGTH]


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


# ============================================================
# VERANSTALTUNGSKANAL ABRUFEN
# ============================================================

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

    guild_id = event_data.get("guild_id")

    if (
        guild_id is not None
        and channel.guild.id != guild_id
    ):

        raise ValueError(
            "Ungültiger Discord-Server."
        )

    return channel


# ============================================================
# THREADZUORDNUNG ÜBERPRÜFEN
# ============================================================

def validate_event_thread(
    thread,
    event_data,
    bot_user_id=None
):

    if not isinstance(thread, discord.Thread):

        raise ValueError(
            "Der zugeordnete Kanal ist kein Thread."
        )

    if thread.type != discord.ChannelType.public_thread:

        raise ValueError(
            "Der zugeordnete Thread ist nicht öffentlich."
        )

    if thread.parent_id != event_data["channel_id"]:

        raise ValueError(
            "Der Thread befindet sich nicht im "
            "zugehörigen Veranstaltungskanal."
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

    expected_thread_id = event_data.get("thread_id")

    if (
        expected_thread_id is not None
        and thread.id != expected_thread_id
    ):

        raise ValueError(
            "Ungültige Threadzuordnung."
        )

    if (
        bot_user_id is not None
        and thread.owner_id != bot_user_id
    ):

        raise ValueError(
            "Der Thread wurde nicht vom AOM Planer erstellt."
        )

    return thread


# ============================================================
# VORHANDENEN THREAD ABRUFEN
# ============================================================

async def get_event_thread(
    planer,
    event_data
):

    if event_data["channel_id"] not in planer.channel_ids:

        raise ValueError(
            "Veranstaltungskanal nicht freigegeben."
        )

    if planer.bot.user is None:

        raise ValueError(
            "Der AOM Planer ist noch nicht angemeldet."
        )

    thread_id = (
        event_data.get("thread_id")
        or event_data.get("message_id")
    )

    if not thread_id:

        return None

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
        event_data,
        bot_user_id=planer.bot.user.id
    )


# ============================================================
# BERECHTIGTE MITGLIEDER AUTOMATISCH HINZUFÜGEN
# ============================================================

async def add_eligible_thread_members(
    planer,
    channel,
    thread,
    event_data
):

    validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )

    added_count = 0
    skipped_count = 0
    failed_count = 0

    try:

        async for member in channel.guild.fetch_members(
            limit=None
        ):

            # Andere Bots werden nicht hinzugefügt.

            if member.bot:

                skipped_count += 1
                continue

            # Nur Mitglieder mit Zugriff auf den
            # jeweiligen Planungskanal hinzufügen.

            permissions = channel.permissions_for(
                member
            )

            if not permissions.view_channel:

                skipped_count += 1
                continue

            try:

                await thread.add_user(member)

                added_count += 1

            except discord.HTTPException:

                failed_count += 1

                logger.warning(
                    "Mitglied konnte nicht zum "
                    "Veranstaltungsthread hinzugefügt "
                    "werden | Mitglied: %s | Thread: %s",
                    member.id,
                    thread.id,
                    exc_info=True
                )

    except (
        discord.HTTPException,
        discord.ClientException
    ):

        logger.exception(
            "Servermitglieder konnten nicht vollständig "
            "abgerufen werden | Thread: %s",
            thread.id
        )

    logger.info(
        "Automatische Threadaufnahme abgeschlossen | "
        "Thread: %s | Hinzugefügt: %s | "
        "Übersprungen: %s | Fehler: %s",
        thread.id,
        added_count,
        skipped_count,
        failed_count
    )


# ============================================================
# BUTTON ZUR VERANSTALTUNGSÜBERSICHT
# ============================================================

def create_thread_reference_view(
    guild_id,
    event_data
):

    view = discord.ui.View(
        timeout=None
    )

    view.add_item(
        discord.ui.Button(
            label=THREAD_REFERENCE_BUTTON,
            style=discord.ButtonStyle.link,
            url=get_event_url(
                guild_id,
                event_data
            )
        )
    )

    return view


# ============================================================
# VORHANDENE VERLINKUNGSNACHRICHT ERKENNEN
# ============================================================

def is_thread_reference_message(
    planer,
    message,
    event_data
):

    if planer.bot.user is None:

        return False

    if message.author.id != planer.bot.user.id:

        return False

    if message.guild is None:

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


# ============================================================
# VERLINKUNGSNACHRICHT ERSTELLEN UND ANPINNEN
# ============================================================

async def ensure_thread_reference(
    planer,
    thread,
    event_data
):

    validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )

    message = await find_thread_reference_message(
        planer,
        thread,
        event_data
    )

    view = create_thread_reference_view(
        thread.guild.id,
        event_data
    )

    needs_update = False

    if message is not None:

        button_labels = [
            getattr(component, "label", None)
            for row in message.components
            for component in getattr(
                row,
                "children",
                []
            )
        ]

        needs_update = (
            message.content != THREAD_REFERENCE_TEXT
            or THREAD_REFERENCE_BUTTON not in button_labels
        )

    needs_write = (
        message is None
        or needs_update
        or not message.pinned
    )

    was_archived = thread.archived
    reopened = False

    try:

        if needs_write and thread.archived:

            thread = await thread.edit(
                archived=False,
                reason=(
                    "AOM-Verlinkung wiederherstellen"
                )
            )

            reopened = True

        if message is None:

            message = await thread.send(
                content=THREAD_REFERENCE_TEXT,
                view=view,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        elif needs_update:

            message = await message.edit(
                content=THREAD_REFERENCE_TEXT,
                view=view,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        event_data[
            "thread_reference_message_id"
        ] = message.id

        planer.save_events()

        if not message.pinned:

            await message.pin(
                reason=(
                    "Verlinkung zur "
                    "AOM-Veranstaltungsübersicht"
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


# ============================================================
# NICHT GESPEICHERTEN THREAD WIEDERFINDEN
# ============================================================

async def find_unregistered_event_thread(
    planer,
    channel,
    event_data
):

    expected_name = get_thread_name(event_data)

    candidates = {}

    active_threads = await channel.guild.active_threads()

    for thread in active_threads:

        if (
            thread.parent_id == channel.id
            and thread.type
            == discord.ChannelType.public_thread
            and thread.owner_id == planer.bot.user.id
            and thread.name == expected_name
        ):

            candidates[thread.id] = thread

    async for thread in channel.archived_threads(
        private=False,
        limit=None
    ):

        if (
            thread.type
            == discord.ChannelType.public_thread
            and thread.owner_id == planer.bot.user.id
            and thread.name == expected_name
        ):

            candidates[thread.id] = thread

    matching_threads = []

    for thread in candidates.values():

        reference = await find_thread_reference_message(
            planer,
            thread,
            event_data
        )

        if reference is not None:

            matching_threads.append(
                (thread, reference)
            )

    if len(matching_threads) > 1:

        raise ValueError(
            "Mehrere Threads wurden derselben "
            "Veranstaltung zugeordnet."
        )

    if not matching_threads:

        return None

    thread, reference = matching_threads[0]

    event_data["thread_id"] = thread.id

    event_data[
        "thread_reference_message_id"
    ] = reference.id

    return thread


# ============================================================
# EIGENSTÄNDIGEN ÖFFENTLICHEN THREAD ERSTELLEN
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

    newly_created = False

    if thread is None:

        event_data["thread_id"] = None

        event_data[
            "thread_reference_message_id"
        ] = None

        thread = await find_unregistered_event_thread(
            planer,
            channel,
            event_data
        )

    if thread is None:

        thread = await channel.create_thread(
            name=get_thread_name(
                event_data
            ),
            type=discord.ChannelType.public_thread,
            auto_archive_duration=(
                THREAD_AUTO_ARCHIVE_DURATION
            ),
            reason=(
                "Öffentlicher Chat für "
                "AOM-Veranstaltung"
            )
        )

        newly_created = True

    validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )

    event_data["guild_id"] = channel.guild.id
    event_data["thread_id"] = thread.id

    # Threadzuordnung dauerhaft speichern.

    planer.save_events()

    # Verlinkungsnachricht erstellen und anpinnen.

    await ensure_thread_reference(
        planer,
        thread,
        event_data
    )

    # Mitglieder ausschließlich bei der Erstellung
    # eines neuen Threads automatisch hinzufügen.
    #
    # Bereits bestehende Threads werden bei einem
    # Neustart nicht erneut mit Mitgliedern befüllt.

    if newly_created:

        await add_eligible_thread_members(
            planer,
            channel,
            thread,
            event_data
        )

    planer.save_events()

    logger.info(
        "Öffentlicher Veranstaltungsthread verfügbar | "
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

    if thread is None:

        channel = await get_thread_channel(
            planer,
            event_data
        )

        event_data["thread_id"] = None

        thread = await find_unregistered_event_thread(
            planer,
            channel,
            event_data
        )

    if thread is not None:

        validate_event_thread(
            thread,
            event_data,
            bot_user_id=planer.bot.user.id
        )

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
