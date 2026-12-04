
import logging

from datetime import datetime, timezone

import discord

from aom_embeds import create_event_layout

from aom_location_edit import (
    restore_location_message,
    delete_location_message
)

from aom_threads import (
    is_managed_event,
    get_event_chat,
    get_event_thread,
    restore_event_thread,
    delete_event_thread,
    build_event_overwrites,
    rename_event_chat
)

from aom_permissions import (
    LEGACY_CHANNEL_IDS,
    AUDIENCE_ROLES,
    SPIESS_ROLE_ID,
    is_spiess
)

from aom_forms import close_location_prompt
from aom_storage import AOMStorageError
from aom_delete_requests import expire_delete_request


logger = logging.getLogger(__name__)


# ============================================================
# GESPEICHERTE VERANSTALTUNG VALIDIEREN
# ============================================================

def validate_stored_event(planer, event_id, event_data):

    if event_data.get("event_id") != event_id:
        raise ValueError("Ungültige gespeicherte Event-ID.")

    if is_managed_event(event_data):

        if event_data.get("status") != "active":
            return False

        if event_data.get("audience_role_id") not in AUDIENCE_ROLES:
            raise ValueError("Ungültiger AOM-Personenkreis.")

        if not event_data.get("guild_id"):
            raise ValueError("Fehlende Discord-Server-ID.")

        if not event_data.get("chat_channel_id"):
            raise ValueError("Fehlende Veranstaltungskanal-ID.")

        if event_data["chat_channel_id"] in LEGACY_CHANNEL_IDS:
            raise ValueError(
                "Ein permanenter Planungskanal darf "
                "kein Veranstaltungskanal sein."
            )

        if not event_data.get("thread_id"):
            raise ValueError("Fehlende Planungsthread-ID.")

        if event_data.get("channel_id") != event_data["thread_id"]:
            raise ValueError(
                "Ungültige Planungsthread-Zuordnung."
            )

    elif event_data.get("channel_id") not in LEGACY_CHANNEL_IDS:
        raise ValueError("Alter Planungskanal nicht freigegeben.")

    if not event_data.get("message_id"):
        raise ValueError("Fehlende Veranstaltungsnachrichten-ID.")

    if event_data["channel_id"] not in planer.channel_ids:
        raise ValueError("Veranstaltungskanal nicht freigegeben.")

    return True


# ============================================================
# FEHLENDE DATENFELDER ERGÄNZEN
# ============================================================

def prepare_stored_event(event_data):

    event_data.setdefault("attendees", [])
    event_data.setdefault("declined", [])
    event_data.setdefault("date_votes", {})
    event_data.setdefault("wishes", {})
    event_data.setdefault("thread_id", None)
    event_data.setdefault("thread_reference_message_id", None)
    event_data.setdefault("location_pending", False)

    event_data["page"] = 0


# ============================================================
# PERSISTENTE VERANSTALTUNGSBUTTONS REGISTRIEREN
# ============================================================

def register_event_views(planer):

    registered = 0
    failed = 0

    for event_id, event_data in planer.events.items():

        try:

            if not validate_stored_event(
                planer,
                event_id,
                event_data
            ):
                continue

            prepare_stored_event(event_data)

            layout = create_event_layout(
                planer,
                event_data,
                page=0
            )

            planer.bot.add_view(
                layout,
                message_id=event_data["message_id"]
            )

        except (ValueError, TypeError, KeyError):

            failed += 1

            logger.exception(
                "Veranstaltungsbuttons konnten nicht "
                "registriert werden | Event: %s",
                event_id
            )

            continue

        registered += 1

        logger.info(
            "Veranstaltungsbuttons registriert | Event: %s",
            event_id
        )

    logger.info(
        "Button-Registrierung abgeschlossen | "
        "Erfolgreich: %s | Fehlgeschlagen: %s",
        registered,
        failed
    )


# ============================================================
# VERANSTALTUNGSNACHRICHT VALIDIEREN
# ============================================================

def validate_restore_message(planer, message, event_data):

    if (
        planer.bot.user is None
        or message.author.id != planer.bot.user.id
        or message.channel.id != event_data["channel_id"]
        or message.id != event_data["message_id"]
    ):
        raise ValueError("Ungültige Veranstaltungsnachricht.")

    if planer.is_start_message(message):
        raise ValueError(
            "Eine permanente Startnachricht darf "
            "nicht als Veranstaltung verwendet werden."
        )

    if is_managed_event(event_data):

        if not planer.is_event_message(
            message,
            event_data
        ):
            raise ValueError(
                "Die Planungsübersicht konnte "
                "nicht eindeutig zugeordnet werden."
            )

    return message


# ============================================================
# STANDORTABFRAGE SCHLIESSEN
# ============================================================

async def close_restored_location_prompt(planer, event_id):

    try:

        await close_location_prompt(
            planer,
            event_id
        )

    except discord.HTTPException:

        logger.warning(
            "Standortabfrage konnte nicht "
            "geschlossen werden | Event: %s",
            event_id
        )


# ============================================================
# NICHT MEHR EXISTIERENDE VERANSTALTUNG ENTFERNEN
# ============================================================

async def remove_missing_event(planer, event_id, event_data):

    if planer.events.get(event_id) is not event_data:
        return False

    await close_restored_location_prompt(
        planer,
        event_id
    )

    removed = planer.events.pop(event_id)

    try:

        planer.save_events()

    except AOMStorageError:

        planer.events[event_id] = removed

        logger.exception(
            "Nicht mehr vorhandene Veranstaltung "
            "konnte nicht aus der Speicherdatei "
            "entfernt werden | Event: %s",
            event_id
        )

        return False

    try:

        await expire_delete_request(
            planer,
            event_data
        )

    except Exception:

        logger.exception(
            "Offene Löschanfragen konnten "
            "nicht geschlossen werden | Event: %s",
            event_id
        )

    logger.info(
        "Nicht mehr vorhandene Veranstaltung "
        "aus dem Speicher entfernt | Event: %s",
        event_id
    )

    return True


# ============================================================
# VERWAISTE VERANSTALTUNGEN BEREINIGEN
# ============================================================

async def cleanup_missing_event(planer, event_id, event_data):

    if planer.events.get(event_id) is not event_data:
        return False

    if is_managed_event(event_data):

        try:

            channel = await get_event_chat(
                planer,
                event_data
            )

        except (
            discord.HTTPException,
            ValueError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Veranstaltungskanal konnte nicht "
                "überprüft werden | Event: %s",
                event_id
            )

            return False

        # Solange der TC existiert, dürfen der Chatverlauf
        # und die gespeicherten Daten nicht gelöscht werden.

        if channel is not None:

            logger.warning(
                "Veranstaltungs-TC weiterhin vorhanden. "
                "Automatische Löschung verweigert "
                "| Event: %s",
                event_id
            )

            return False

        return await remove_missing_event(
            planer,
            event_id,
            event_data
        )

    try:

        await delete_event_thread(
            planer,
            event_data
        )

        await delete_location_message(
            planer,
            event_data
        )

    except (
        discord.HTTPException,
        discord.ClientException,
        ValueError,
        TypeError,
        KeyError
    ):

        logger.exception(
            "Verwaiste alte Veranstaltung konnte "
            "nicht vollständig bereinigt werden "
            "| Event: %s",
            event_id
        )

        return False

    return await remove_missing_event(
        planer,
        event_id,
        event_data
    )


# ============================================================
# KANALBERECHTIGUNGEN WIEDERHERSTELLEN
# ============================================================

async def restore_chat_permissions(channel, event_data):

    expected_overwrites = build_event_overwrites(
        channel.guild,
        event_data["audience_role_id"]
    )

    if channel.overwrites == expected_overwrites:
        return channel

    channel = await channel.edit(
        overwrites=expected_overwrites,
        reason=(
            "AOM-Veranstaltungsberechtigungen "
            "wiederherstellen"
        )
    )

    logger.info(
        "Veranstaltungsberechtigungen "
        "wiederhergestellt | Kanal: %s",
        channel.id
    )

    return channel


# ============================================================
# FEHLENDE PLANUNGSÜBERSICHT WIEDERHERSTELLEN
# ============================================================

async def restore_missing_overview(
    planer,
    thread,
    event_data
):

    message = await planer.find_event_message(
        thread,
        event_data
    )

    layout = create_event_layout(
        planer,
        event_data,
        page=0
    )

    if message is None:

        message = await thread.send(
            view=layout,
            silent=True,
            allowed_mentions=discord.AllowedMentions.none()
        )

    else:

        await message.edit(
            view=layout,
            allowed_mentions=discord.AllowedMentions.none()
        )

    previous_message_id = event_data.get("message_id")

    event_data["message_id"] = message.id

    try:

        planer.save_events()

    except AOMStorageError:

        event_data["message_id"] = previous_message_id

        raise

    planer.bot.add_view(
        layout,
        message_id=message.id
    )

    logger.info(
        "Fehlende Planungsübersicht wiederhergestellt "
        "| Event: %s | Nachricht: %s",
        event_data["event_id"],
        message.id
    )

    return message


# ============================================================
# SPIESS IN BESTEHENDE PLANUNGSTHREADS AUFNEHMEN
# ============================================================

async def sync_spiess_members(channel, thread):

    if channel.guild.get_role(SPIESS_ROLE_ID) is None:
        raise ValueError("Spieß-Rolle fehlt.")

    # Tatsächliche Thread-Mitglieder abrufen.
    # Nicht ausschließlich auf den lokalen Cache vertrauen.

    existing_ids = {
        member.id
        for member in await thread.fetch_members()
    }

    failures = []

    async for member in channel.guild.fetch_members(
        limit=None
    ):

        if member.bot:
            continue

        if not is_spiess(member):
            continue

        # Bereits vorhandene Mitglieder nicht
        # erneut zum Planungsthread hinzufügen.

        if member.id in existing_ids:
            continue

        try:

            await thread.add_user(member)

            existing_ids.add(member.id)

            logger.info(
                "Spieß zum Planungsthread hinzugefügt "
                "| Mitglied: %s | Thread: %s",
                member.id,
                thread.id
            )

        except discord.HTTPException:

            failures.append(member.id)

            logger.exception(
                "Spieß-Aufnahme fehlgeschlagen "
                "| Mitglied: %s | Thread: %s",
                member.id,
                thread.id
            )

    if failures:

        raise ValueError(
            f"{len(failures)} Spieß-Mitglieder "
            "konnten nicht aufgenommen werden."
        )


# ============================================================
# VERANSTALTUNG WIEDERHERSTELLEN
# ============================================================

async def restore_managed_event(
    planer,
    event_id,
    event_data
):

    channel = await get_event_chat(
        planer,
        event_data
    )

    if channel is None:

        logger.warning(
            "Veranstaltungs-TC existiert "
            "nicht mehr | Event: %s",
            event_id
        )

        removed = await remove_missing_event(
            planer,
            event_id,
            event_data
        )

        return "removed" if removed else "failed"

    # Neue Kanalberechtigungen einschließlich Spieß.

    channel = await restore_chat_permissions(
        channel,
        event_data
    )

    thread = await get_event_thread(
        planer,
        event_data
    )

    if thread is None:

        logger.error(
            "Planungsthread fehlt. "
            "Veranstaltungs-TC und gespeicherte Daten "
            "bleiben erhalten | Event: %s",
            event_id
        )

        return "failed"

    if thread.id != event_data["channel_id"]:
        raise ValueError(
            "Ungültige Planungsthread-Zuordnung."
        )

    if thread.parent_id != channel.id:
        raise ValueError(
            "Ungültiger übergeordneter Veranstaltungskanal."
        )

    if thread.archived:

        thread = await thread.edit(
            archived=False,
            reason=(
                "Aktive AOM-Veranstaltung wiederherstellen"
            )
        )

    try:

        message = await thread.fetch_message(
            event_data["message_id"]
        )

    except discord.NotFound:

        message = await restore_missing_overview(
            planer,
            thread,
            event_data
        )

    validate_restore_message(
        planer,
        message,
        event_data
    )

    layout = create_event_layout(
        planer,
        event_data,
        page=0
    )

    await message.edit(
        view=layout,
        allowed_mentions=discord.AllowedMentions.none()
    )

    planer.bot.add_view(
        layout,
        message_id=message.id
    )

    # Veranstaltungsnamen synchronisieren.

    try:

        await rename_event_chat(
            planer,
            event_data
        )

    except (
        discord.HTTPException,
        ValueError,
        TypeError,
        KeyError
    ):

        logger.warning(
            "Veranstaltungsname konnte nicht "
            "mit dem TC synchronisiert werden "
            "| Event: %s",
            event_id,
            exc_info=True
        )

    # Fehlende Spieß-Mitglieder nachträglich aufnehmen.

    await sync_spiess_members(
        channel,
        thread
    )

    event_data["location_pending"] = False

    logger.info(
        "Veranstaltung wiederhergestellt | "
        "Name: %s | Event: %s | TC: %s | Thread: %s",
        event_data["name"],
        event_id,
        channel.id,
        thread.id
    )

    return "restored"


# ============================================================
# ALTE VERANSTALTUNG WIEDERHERSTELLEN
# ============================================================

async def restore_legacy_event(
    planer,
    event_id,
    event_data
):

    channel_id = event_data["channel_id"]

    if channel_id not in LEGACY_CHANNEL_IDS:
        raise ValueError(
            "Alter Planungskanal nicht freigegeben."
        )

    channel = planer.bot.get_channel(channel_id)

    if channel is None:

        channel = await planer.bot.fetch_channel(
            channel_id
        )

    if not isinstance(channel, discord.TextChannel):
        raise ValueError(
            "Ungültiger alter Veranstaltungskanal."
        )

    stored_guild_id = event_data.get("guild_id")

    if (
        stored_guild_id is not None
        and stored_guild_id != channel.guild.id
    ):
        raise ValueError("Ungültiger Discord-Server.")

    event_data["guild_id"] = channel.guild.id

    try:

        message = await channel.fetch_message(
            event_data["message_id"]
        )

    except discord.NotFound:

        logger.warning(
            "Alte Veranstaltungsnachricht fehlt "
            "| Event: %s",
            event_id
        )

        removed = await cleanup_missing_event(
            planer,
            event_id,
            event_data
        )

        return "removed" if removed else "failed"

    validate_restore_message(
        planer,
        message,
        event_data
    )

    thread = await restore_event_thread(
        planer,
        event_data,
        message=message
    )

    if thread is None:

        logger.warning(
            "Alter Veranstaltungsthread konnte "
            "nicht vollständig wiederhergestellt werden "
            "| Event: %s",
            event_id
        )

    layout = create_event_layout(
        planer,
        event_data,
        page=0
    )

    await message.edit(
        view=layout,
        allowed_mentions=discord.AllowedMentions.none()
    )

    planer.bot.add_view(
        layout,
        message_id=message.id
    )

    try:

        await restore_location_message(
            planer,
            event_data
        )

    except (
        discord.HTTPException,
        AOMStorageError,
        ValueError,
        TypeError,
        KeyError
    ):

        logger.exception(
            "Alte Standortnachricht konnte "
            "nicht vollständig entfernt werden "
            "| Event: %s",
            event_id
        )

    logger.info(
        "Alte Veranstaltung wiederhergestellt "
        "| Name: %s | Event: %s",
        event_data["name"],
        event_id
    )

    return "restored"


# ============================================================
# ALLE VERANSTALTUNGEN WIEDERHERSTELLEN
# ============================================================

async def restore_events(planer):

    from aom_cleanup import get_expiration_date

    async with planer.event_lock:

        restored_events = 0
        failed_events = 0
        removed_events = 0
        expired_events = 0
        incomplete_events = 0

        now = datetime.now(timezone.utc)

        for event_id, event_data in list(
            planer.events.items()
        ):

            try:

                if planer.events.get(event_id) is not event_data:
                    continue

                # Unvollständige Erstellungen werden
                # bereits vom zentralen Bot behandelt.

                if (
                    is_managed_event(event_data)
                    and event_data.get("status") == "creating"
                ):

                    incomplete_events += 1

                    continue

                if not validate_stored_event(
                    planer,
                    event_id,
                    event_data
                ):

                    failed_events += 1

                    continue

                prepare_stored_event(event_data)

                expiration_date = get_expiration_date(
                    event_data
                )

                # Abgelaufene Veranstaltungen nicht
                # erneut aktivieren oder Mitglieder einladen.

                if now >= expiration_date:

                    expired_events += 1

                    logger.info(
                        "Veranstaltung bereits abgelaufen. "
                        "Automatische Bereinigung folgt "
                        "| Event: %s",
                        event_id
                    )

                    continue

                if is_managed_event(event_data):

                    result = await restore_managed_event(
                        planer,
                        event_id,
                        event_data
                    )

                else:

                    result = await restore_legacy_event(
                        planer,
                        event_id,
                        event_data
                    )

                if result == "restored":

                    restored_events += 1

                elif result == "removed":

                    removed_events += 1

                else:

                    failed_events += 1

            except Exception:

                failed_events += 1

                logger.exception(
                    "Veranstaltung konnte nicht "
                    "vollständig wiederhergestellt werden "
                    "| Event: %s",
                    event_id
                )

                # Ein Fehler darf nicht zur Löschung
                # vorhandener Veranstaltungsdaten führen.

                continue

        try:

            planer.save_events()

        except AOMStorageError:

            logger.exception(
                "Wiederhergestellte Veranstaltungen "
                "konnten nicht gespeichert werden."
            )

            raise

        logger.info(
            "Wiederherstellung abgeschlossen | "
            "Gespeicherte Veranstaltungen: %s | "
            "Wiederhergestellt: %s | "
            "Fehlgeschlagen: %s | "
            "Entfernt: %s | "
            "Abgelaufen: %s | "
            "Unvollständig: %s",
            len(planer.events),
            restored_events,
            failed_events,
            removed_events,
            expired_events,
            incomplete_events
        )
