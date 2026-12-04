
import logging
import re

import discord

from aom_storage import AOMStorageError

from aom_permissions import (
    AUDIENCE_ROLES,
    EVENT_CATEGORY_ID,
    LEGACY_CHANNEL_IDS,
    SPIESS_ROLE_ID,
    can_join_planning_thread
)


logger = logging.getLogger(__name__)

THREAD_AUTO_ARCHIVE_DURATION = 10080
MAX_THREAD_NAME_LENGTH = 100

PLANNING_THREAD_NAME = "📋 Planungsübersicht"

THREAD_REFERENCE_TEXT = (
    "Hier ist Platz für gemeinsame Absprachen, "
    "Ideen und offene Fragen."
)

THREAD_REFERENCE_BUTTON = "Zurück zur Übersicht"


# ============================================================
# VERANSTALTUNGSSTRUKTUR
# ============================================================

def is_managed_event(event_data):
    return "audience_role_id" in event_data


def get_channel_marker(event_data):
    return f'AOM | Event-ID: {event_data["event_id"]}'


def get_chat_name(event_data):
    name = str(
        event_data.get("name") or "Veranstaltung"
    ).strip().lower()

    name = re.sub(r"\s+", "-", name)
    name = re.sub(r"[^\w-]", "-", name)
    name = re.sub(r"-+", "-", name).strip("-_")

    return (name or "veranstaltung")[:100]


def get_thread_name(event_data):
    if is_managed_event(event_data):
        return PLANNING_THREAD_NAME

    name = str(
        event_data.get("name") or "Veranstaltung"
    ).strip()

    return (name or "Veranstaltung")[:MAX_THREAD_NAME_LENGTH]


# ============================================================
# VERLINKUNGEN
# ============================================================

def get_event_url(guild_id, event_data):
    return (
        f"https://discord.com/channels/{guild_id}/"
        f'{event_data["channel_id"]}/'
        f'{event_data["message_id"]}'
    )


def get_thread_url(event_data):
    guild_id = event_data.get("guild_id")

    if is_managed_event(event_data):
        channel_id = event_data.get("chat_channel_id")
    else:
        channel_id = event_data.get("thread_id")

    if not guild_id or not channel_id:
        return None

    return f"https://discord.com/channels/{guild_id}/{channel_id}"


def get_planning_thread_url(event_data):
    guild_id = event_data.get("guild_id")
    thread_id = event_data.get("thread_id")

    if not guild_id or not thread_id:
        return None

    return f"https://discord.com/channels/{guild_id}/{thread_id}"


# ============================================================
# DISCORD-KANÄLE ABRUFEN
# ============================================================

async def fetch_channel(planer, channel_id):
    if not channel_id:
        return None

    try:
        return await planer.bot.fetch_channel(int(channel_id))

    except discord.NotFound:
        return None


async def get_event_category(planer, guild):
    category = await fetch_channel(
        planer,
        EVENT_CATEGORY_ID
    )

    if not isinstance(category, discord.CategoryChannel):
        raise ValueError(
            "Die AOM-Veranstaltungskategorie "
            "konnte nicht gefunden werden."
        )

    if category.guild.id != guild.id:
        raise ValueError(
            "Die Veranstaltungskategorie befindet "
            "sich auf einem anderen Discord-Server."
        )

    return category


# ============================================================
# KANALBERECHTIGUNGEN INKLUSIVE SPIESS
# ============================================================

def build_event_overwrites(guild, role_id, existing_channel=None):

    if role_id not in AUDIENCE_ROLES:
        raise ValueError(
            "Ungültiger AOM-Personenkreis."
        )

    audience_role = guild.get_role(role_id)

    if audience_role is None:
        raise ValueError(
            "Die ausgewählte AOM-Rolle "
            "existiert nicht mehr."
        )

    spiess_role = guild.get_role(SPIESS_ROLE_ID)

    if spiess_role is None:
        raise ValueError(
            "Die Spieß-Rolle existiert nicht mehr."
        )

    bot_member = guild.me

    if bot_member is None:
        raise ValueError(
            "Der AOM Planer konnte auf dem "
            "Discord-Server nicht gefunden werden."
        )

    overwrites = {

        # Alle anderen Mitglieder ausschließen.

        guild.default_role: discord.PermissionOverwrite(
            view_channel=False,
            send_messages=False,
            send_messages_in_threads=False,
            create_public_threads=False,
            create_private_threads=False,
            manage_threads=False,
            manage_channels=False,
            manage_roles=False,
            manage_webhooks=False
        ),

        # Ausgewählter Personenkreis.

        audience_role: discord.PermissionOverwrite(
            view_channel=True,
            read_message_history=True,
            send_messages=True,
            send_messages_in_threads=False,
            create_public_threads=False,
            create_private_threads=False,
            manage_threads=False,
            manage_channels=False,
            manage_roles=False,
            manage_webhooks=False,
            attach_files=True,
            embed_links=True,
            add_reactions=True,
            use_application_commands=True
        ),

        # Spieß erhält unabhängig vom ausgewählten
        # Personenkreis immer Zugriff.

        spiess_role: discord.PermissionOverwrite(
            view_channel=True,
            read_message_history=True,
            send_messages=True,
            send_messages_in_threads=False,
            create_public_threads=False,
            create_private_threads=False,
            attach_files=True,
            embed_links=True,
            add_reactions=True,
            use_application_commands=True
        ),

        # AOM Planer.

        bot_member: discord.PermissionOverwrite(
            view_channel=True,
            read_message_history=True,
            send_messages=True,
            send_messages_in_threads=True,
            create_public_threads=True,
            manage_threads=True,
            manage_channels=True,
            manage_roles=True,
            manage_messages=True,
            embed_links=True,
            attach_files=True
        )
    }

    # Individuelle Freigaben und Sperren bleiben bei der
    # Wiederherstellung erhalten. Rollen-Overwrites bleiben
    # weiterhin auf die festgelegten AOM-Rollen begrenzt.
    if existing_channel is not None:
        if existing_channel.guild.id != guild.id:
            raise ValueError("Ungültiger Server für Kanalberechtigungen.")

        for target, overwrite in existing_channel.overwrites.items():
            is_member_target = (
                isinstance(target, discord.Member)
                or (
                    isinstance(target, discord.Object)
                    and target.type in (discord.abc.User, discord.Member, discord.User)
                )
            )
            if is_member_target and target.id != bot_member.id:
                overwrites[target] = overwrite

    return overwrites


# ============================================================
# VERANSTALTUNGS-TC VALIDIEREN
# ============================================================

def validate_event_chat(channel, event_data):

    if not isinstance(channel, discord.TextChannel):
        raise ValueError(
            "Der Veranstaltungskanal ist kein Textchannel."
        )

    if channel.id in LEGACY_CHANNEL_IDS:
        raise ValueError(
            "Ein permanenter Planungskanal darf "
            "nicht als Veranstaltungskanal verwendet werden."
        )

    if channel.category_id != EVENT_CATEGORY_ID:
        raise ValueError(
            "Der Veranstaltungskanal befindet sich "
            "nicht in der AOM-Kategorie."
        )

    if channel.guild.id != event_data.get("guild_id"):
        raise ValueError(
            "Der Veranstaltungskanal gehört "
            "zu einem anderen Discord-Server."
        )

    expected_id = event_data.get("chat_channel_id")

    if expected_id and channel.id != expected_id:
        raise ValueError(
            "Ungültige Veranstaltungskanal-ID."
        )

    if channel.topic != get_channel_marker(event_data):
        raise ValueError(
            "Der Veranstaltungskanal konnte "
            "nicht eindeutig zugeordnet werden."
        )

    return channel


# ============================================================
# VERANSTALTUNGS-TC ABRUFEN
# ============================================================

async def get_event_chat(planer, event_data):

    if not is_managed_event(event_data):
        return await get_thread_channel(planer, event_data)

    channel_id = event_data.get("chat_channel_id")

    if channel_id:

        channel = await fetch_channel(planer, channel_id)

        if channel is None:
            return None

        return validate_event_chat(channel, event_data)

    guild = planer.bot.get_guild(
        event_data.get("guild_id")
    )

    if guild is None:
        raise ValueError(
            "Der Discord-Server ist nicht verfügbar."
        )

    # Keine Verwendung von guild.fetch_channels().
    # Dadurch wird der Fehler mit unbekannten
    # Discord-Kanaltypen vermieden.

    channels = guild.text_channels

    matches = [
        channel
        for channel in channels
        if (
            isinstance(channel, discord.TextChannel)
            and channel.category_id == EVENT_CATEGORY_ID
            and channel.topic == get_channel_marker(event_data)
        )
    ]

    if len(matches) > 1:
        raise ValueError(
            "Mehrere Textchannels wurden derselben "
            "Veranstaltung zugeordnet."
        )

    if not matches:
        return None

    return validate_event_chat(matches[0], event_data)


# ============================================================
# VERANSTALTUNGS-TC ERSTELLEN
# ============================================================

async def ensure_event_chat(planer, guild, event_data):

    if not is_managed_event(event_data):
        raise ValueError(
            "Diese Veranstaltung verwendet "
            "noch die alte Kanalstruktur."
        )

    if guild.id != event_data.get("guild_id"):
        raise ValueError("Ungültiger Discord-Server.")

    category = await get_event_category(planer, guild)

    channel = await get_event_chat(planer, event_data)

    overwrites = build_event_overwrites(
        guild,
        event_data["audience_role_id"],
        existing_channel=channel
    )

    if channel is None:

        channel = await guild.create_text_channel(
            name=get_chat_name(event_data),
            category=category,
            topic=get_channel_marker(event_data),
            overwrites=overwrites,
            reason="Neuer AOM-Veranstaltungskanal"
        )

        event_data["chat_channel_id"] = channel.id
        planer.save_events()

    else:

        event_data["chat_channel_id"] = channel.id
        planer.save_events()

        if channel.overwrites != overwrites:

            channel = await channel.edit(
                overwrites=overwrites,
                reason=(
                    "AOM-Veranstaltungsberechtigungen "
                    "wiederherstellen"
                )
            )

    validate_event_chat(channel, event_data)

    logger.info(
        "Veranstaltungs-TC verfügbar | "
        "Event: %s | Kanal: %s | Rolle: %s",
        event_data["event_id"],
        channel.id,
        event_data["audience_role_id"]
    )

    return channel


# ============================================================
# ÜBERGEORDNETEN THREAD-KANAL ABRUFEN
# ============================================================

async def get_thread_channel(planer, event_data):

    if is_managed_event(event_data):

        channel = await get_event_chat(planer, event_data)

        if channel is None:
            raise ValueError(
                "Der Veranstaltungskanal existiert nicht mehr."
            )

        return channel

    channel_id = event_data["channel_id"]

    if channel_id not in LEGACY_CHANNEL_IDS:
        raise ValueError(
            "Alter Veranstaltungskanal nicht freigegeben."
        )

    channel = await fetch_channel(planer, channel_id)

    if channel is None:
        raise ValueError(
            "Der Veranstaltungskanal existiert nicht mehr."
        )

    if not isinstance(channel, discord.TextChannel):
        raise ValueError(
            "Ungültiger Veranstaltungskanal."
        )

    guild_id = event_data.get("guild_id")

    if guild_id is not None and channel.guild.id != guild_id:
        raise ValueError("Ungültiger Discord-Server.")

    return channel


# ============================================================
# THREAD VALIDIEREN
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
        raise ValueError("Ungültiger Thread-Typ.")

    if is_managed_event(event_data):
        expected_parent = event_data.get("chat_channel_id")
    else:
        expected_parent = event_data["channel_id"]

    if thread.parent_id != expected_parent:
        raise ValueError(
            "Der Thread befindet sich nicht im "
            "zugehörigen Veranstaltungskanal."
        )

    guild_id = event_data.get("guild_id")

    if guild_id is not None and thread.guild.id != guild_id:
        raise ValueError(
            "Der Thread gehört zu einem anderen Server."
        )

    expected_thread_id = event_data.get("thread_id")

    if (
        expected_thread_id is not None
        and thread.id != expected_thread_id
    ):
        raise ValueError("Ungültige Threadzuordnung.")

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

async def get_event_thread(planer, event_data):

    if planer.bot.user is None:
        raise ValueError(
            "Der AOM Planer ist noch nicht angemeldet."
        )

    if is_managed_event(event_data):

        thread_id = event_data.get("thread_id")

        if not thread_id:
            return None

        channel = await get_event_chat(planer, event_data)

        if channel is None:
            return None

    else:

        if event_data["channel_id"] not in LEGACY_CHANNEL_IDS:
            raise ValueError(
                "Alter Veranstaltungskanal nicht freigegeben."
            )

        thread_id = (
            event_data.get("thread_id")
            or event_data.get("message_id")
        )

    if not thread_id:
        return None

    thread = await fetch_channel(planer, thread_id)

    if thread is None:
        return None

    return validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )


# ============================================================
# PERSONENKREIS UND SPIESS ZUM THREAD HINZUFÜGEN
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
    failed_members = []

    async for member in channel.guild.fetch_members(
        limit=None
    ):

        if member.bot:
            skipped_count += 1
            continue

        if is_managed_event(event_data):

            # Ausgewählte AOM-Gruppe ODER Spieß.
            # Jedes Mitglied wird nur einmal geprüft.

            if not can_join_planning_thread(
                member,
                event_data,
                channel
            ):
                skipped_count += 1
                continue

        if not channel.permissions_for(member).view_channel:
            skipped_count += 1
            continue

        try:

            await thread.add_user(member)

            added_count += 1

        except discord.HTTPException:

            failed_members.append(member.id)

            logger.warning(
                "Mitglied konnte nicht zum Thread "
                "hinzugefügt werden | Mitglied: %s | "
                "Thread: %s",
                member.id,
                thread.id,
                exc_info=True
            )

    logger.info(
        "Threadaufnahme abgeschlossen | "
        "Thread: %s | Hinzugefügt: %s | "
        "Übersprungen: %s | Fehler: %s",
        thread.id,
        added_count,
        skipped_count,
        len(failed_members)
    )

    return failed_members


# ============================================================
# FEHLENDE MITGLIEDER IN BESTEHENDEN PLANUNGSTHREADS ERGÄNZEN
# ============================================================

async def sync_planning_thread_members(planer, channel, thread, event_data, members=None):
    validate_event_chat(channel, event_data)
    validate_event_thread(thread, event_data, bot_user_id=planer.bot.user.id)

    if not is_managed_event(event_data) or event_data.get("status") != "active":
        return []

    if members is None:
        members = [member async for member in channel.guild.fetch_members(limit=None)]

    eligible = {
        member.id: member for member in members
        if can_join_planning_thread(member, event_data, channel)
    }
    if not eligible:
        return []

    existing_ids = {member.id for member in await thread.fetch_members()}
    missing = [member for member_id, member in eligible.items() if member_id not in existing_ids]
    if not missing:
        return []

    if thread.archived:
        thread = await thread.edit(archived=False, reason="AOM-Planungsthread für neue Mitglieder aktivieren")

    failures = []
    for member in missing:
        try:
            # Kurz vor der Aufnahme die aktuellen Rollen und den
            # tatsächlichen Kanalzugriff nochmals überprüfen.
            current_member = await channel.guild.fetch_member(member.id)
            current_channel = await get_event_chat(planer, event_data)
            if current_channel is None:
                break
            if not can_join_planning_thread(current_member, event_data, current_channel):
                continue
            await thread.add_user(current_member)
            logger.info("AOM-Threadaufnahme | Mitglied: %s | Thread: %s", member.id, thread.id)
        except discord.NotFound:
            # Mitglied/Kanal ist zwischenzeitlich verschwunden.
            continue
        except discord.HTTPException:
            failures.append(member.id)
            logger.exception("AOM-Threadaufnahme fehlgeschlagen | Mitglied: %s | Thread: %s", member.id, thread.id)
    return failures


# ============================================================
# PLANUNGSTHREAD WIEDERFINDEN
# ============================================================

async def find_planning_thread(
    planer,
    channel,
    event_data
):

    candidates = {}

    active_threads = await channel.guild.active_threads()

    for thread in active_threads:

        if (
            thread.parent_id == channel.id
            and thread.type == discord.ChannelType.public_thread
            and thread.owner_id == planer.bot.user.id
            and thread.name == PLANNING_THREAD_NAME
        ):
            candidates[thread.id] = thread

    async for thread in channel.archived_threads(
        private=False,
        limit=None
    ):

        if (
            thread.parent_id == channel.id
            and thread.type == discord.ChannelType.public_thread
            and thread.owner_id == planer.bot.user.id
            and thread.name == PLANNING_THREAD_NAME
        ):
            candidates[thread.id] = thread

    if len(candidates) > 1:
        raise ValueError(
            "Mehrere Planungsthreads wurden "
            "derselben Veranstaltung zugeordnet."
        )

    if not candidates:
        return None

    thread = next(iter(candidates.values()))

    return validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )


# ============================================================
# PLANUNGSTHREAD ERSTELLEN
# ============================================================

async def ensure_planning_thread(
    planer,
    channel,
    event_data
):

    validate_event_chat(channel, event_data)

    thread = await get_event_thread(planer, event_data)

    if thread is None:

        event_data["thread_id"] = None

        thread = await find_planning_thread(
            planer,
            channel,
            event_data
        )

    if thread is None:

        thread = await channel.create_thread(
            name=PLANNING_THREAD_NAME,
            type=discord.ChannelType.public_thread,
            auto_archive_duration=THREAD_AUTO_ARCHIVE_DURATION,
            reason="Planungsübersicht für AOM-Veranstaltung"
        )

        event_data["thread_members_initialized"] = False

    validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )

    event_data["thread_id"] = thread.id
    event_data["channel_id"] = thread.id

    planer.save_events()

    if thread.archived:

        thread = await thread.edit(
            archived=False,
            reason="AOM-Planungsthread aktivieren"
        )

    # Mitglieder vor der Planungsübersicht hinzufügen.

    if not event_data.get("thread_members_initialized", False):

        failed_members = await add_eligible_thread_members(
            planer,
            channel,
            thread,
            event_data
        )

        event_data["thread_member_failures"] = failed_members

        event_data["thread_members_initialized"] = (
            not failed_members
        )

        planer.save_events()

        if failed_members:
            raise ValueError(
                f"{len(failed_members)} Mitglieder "
                "konnten nicht zum Planungsthread "
                "hinzugefügt werden."
            )

    logger.info(
        "Planungsthread vorbereitet | "
        "Event: %s | Thread: %s",
        event_data["event_id"],
        thread.id
    )

    return thread


# ============================================================
# VERANSTALTUNGSSTRUKTUR VORBEREITEN
# ============================================================

async def prepare_event_space(
    planer,
    guild,
    event_data
):

    if planer.bot.user is None:
        raise ValueError(
            "Der AOM Planer ist noch nicht angemeldet."
        )

    event_id = event_data["event_id"]

    if planer.events.get(event_id) is not event_data:
        raise ValueError(
            "Die Veranstaltung muss vor der "
            "Kanalerstellung gespeichert werden."
        )

    if event_data.get("status") != "creating":
        raise ValueError(
            "Die Veranstaltung befindet sich nicht "
            "im Erstellungsprozess."
        )

    if event_data.get("message_id"):
        raise ValueError(
            "Die Veranstaltungsübersicht existiert bereits."
        )

    channel = await ensure_event_chat(
        planer,
        guild,
        event_data
    )

    thread = await ensure_planning_thread(
        planer,
        channel,
        event_data
    )

    return channel, thread


# ============================================================
# VERANSTALTUNGS-TC UMBENENNEN
# ============================================================

async def rename_event_chat(planer, event_data):

    if not is_managed_event(event_data):
        return False

    channel = await get_event_chat(planer, event_data)

    if channel is None:
        return False

    new_name = get_chat_name(event_data)

    if channel.name != new_name:

        await channel.edit(
            name=new_name,
            reason="AOM-Veranstaltungsname geändert"
        )

    return True


# ============================================================
# PLANUNGSTHREAD AKTIVIEREN
# ============================================================

async def activate_planning_thread(planer, event_data):

    if not is_managed_event(event_data):
        return None

    thread = await get_event_thread(planer, event_data)

    if thread is None:
        return None

    if thread.archived:

        thread = await thread.edit(
            archived=False,
            reason="Aktive AOM-Veranstaltung"
        )

    return thread


# ============================================================
# VERANSTALTUNGSSTRUKTUR LÖSCHEN
# ============================================================

async def delete_event_space(planer, event_data):

    if not is_managed_event(event_data):
        raise ValueError(
            "Alte Planungskanäle dürfen nicht "
            "vollständig gelöscht werden."
        )

    channel = await get_event_chat(planer, event_data)

    if channel is None:
        return True

    validate_event_chat(channel, event_data)

    try:

        await channel.delete(
            reason=(
                "AOM-Veranstaltung beendet "
                "oder gelöscht"
            )
        )

    except discord.NotFound:
        pass

    logger.info(
        "Veranstaltungsstruktur gelöscht | "
        "Event: %s | Kanal: %s",
        event_data["event_id"],
        channel.id
    )

    return True


# ============================================================
# KOMPATIBILITÄT MIT ALTEN VERANSTALTUNGEN
# ============================================================

def create_thread_reference_view(guild_id, event_data):

    view = discord.ui.View(timeout=None)

    view.add_item(
        discord.ui.Button(
            label=THREAD_REFERENCE_BUTTON,
            style=discord.ButtonStyle.link,
            url=get_event_url(guild_id, event_data)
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

    if message.guild is None:
        return False

    expected_url = get_event_url(
        message.guild.id,
        event_data
    )

    return any(
        getattr(component, "url", None) == expected_url
        for row in message.components
        for component in getattr(row, "children", [])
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

            message = await thread.fetch_message(reference_id)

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

    if is_managed_event(event_data):
        return None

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
            for component in getattr(row, "children", [])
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
                reason="Alte AOM-Verlinkung wiederherstellen"
            )

            reopened = True

        if message is None:

            message = await thread.send(
                content=THREAD_REFERENCE_TEXT,
                view=view,
                silent=True,
                allowed_mentions=discord.AllowedMentions.none()
            )

        elif needs_update:

            message = await message.edit(
                content=THREAD_REFERENCE_TEXT,
                view=view,
                allowed_mentions=discord.AllowedMentions.none()
            )

        event_data["thread_reference_message_id"] = message.id

        planer.save_events()

        if not message.pinned:

            await message.pin(
                reason=(
                    "Verlinkung zur alten "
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
                    "wiederhergestellt werden | Thread: %s",
                    thread.id
                )


# ============================================================
# ALTEN THREAD WIEDERFINDEN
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
            and thread.type == discord.ChannelType.public_thread
            and thread.owner_id == planer.bot.user.id
            and thread.name == expected_name
        ):
            candidates[thread.id] = thread

    async for thread in channel.archived_threads(
        private=False,
        limit=None
    ):

        if (
            thread.parent_id == channel.id
            and thread.type == discord.ChannelType.public_thread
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
            matching_threads.append((thread, reference))

    if len(matching_threads) > 1:
        raise ValueError(
            "Mehrere Threads wurden derselben "
            "Veranstaltung zugeordnet."
        )

    if not matching_threads:
        return None

    thread, reference = matching_threads[0]

    event_data["thread_id"] = thread.id

    event_data["thread_reference_message_id"] = reference.id

    return thread


# ============================================================
# BESTEHENDE VERANSTALTUNGSTHREADS
# ============================================================

async def ensure_event_thread(
    planer,
    event_data,
    message=None
):

    if is_managed_event(event_data):

        return await activate_planning_thread(
            planer,
            event_data
        )

    channel = await get_thread_channel(planer, event_data)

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

    thread = await get_event_thread(planer, event_data)

    newly_created = False

    if thread is None:

        event_data["thread_id"] = None

        event_data["thread_reference_message_id"] = None

        thread = await find_unregistered_event_thread(
            planer,
            channel,
            event_data
        )

    if thread is None:

        thread = await channel.create_thread(
            name=get_thread_name(event_data),
            type=discord.ChannelType.public_thread,
            auto_archive_duration=THREAD_AUTO_ARCHIVE_DURATION,
            reason="Alter AOM-Veranstaltungschat"
        )

        newly_created = True

    validate_event_thread(
        thread,
        event_data,
        bot_user_id=planer.bot.user.id
    )

    event_data["guild_id"] = channel.guild.id
    event_data["thread_id"] = thread.id

    planer.save_events()

    await ensure_thread_reference(
        planer,
        thread,
        event_data
    )

    if newly_created:

        await add_eligible_thread_members(
            planer,
            channel,
            thread,
            event_data
        )

    planer.save_events()

    return thread


# ============================================================
# THREAD NACH BOT-NEUSTART WIEDERHERSTELLEN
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
        discord.ClientException,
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
# VERANSTALTUNGSTHREAD LÖSCHEN
# ============================================================

async def delete_event_thread(planer, event_data):

    if is_managed_event(event_data):

        return await delete_event_space(
            planer,
            event_data
        )

    thread = await get_event_thread(planer, event_data)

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
                reason="Alte AOM-Veranstaltung gelöscht"
            )

        except discord.NotFound:
            pass

        logger.info(
            "Veranstaltungsthread gelöscht | "
            "Event: %s | Thread: %s",
            event_data["event_id"],
            thread.id
        )

    event_data.pop("thread_id", None)

    event_data.pop(
        "thread_reference_message_id",
        None
    )

    return True
