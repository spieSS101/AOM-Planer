
import logging

from datetime import datetime, timezone

import discord

from aom_embeds import create_event_layout

from aom_location_edit import (
    restore_location_message,
    delete_location_message
)

from aom_threads import (
    restore_event_thread,
    delete_event_thread
)

from aom_forms import close_location_prompt

from aom_storage import AOMStorageError

from aom_delete_requests import expire_delete_request


logger = logging.getLogger(__name__)


# ============================================================
# PERMANENTE VERANSTALTUNGSBUTTONS REGISTRIEREN
# ============================================================

def register_event_views(planer):

    registered = 0

    failed = 0

    for event_id, event_data in planer.events.items():

        try:

            if (
                event_data["channel_id"]
                not in planer.channel_ids
            ):

                logger.warning(
                    "Registrierung verweigert: "
                    "Kanal nicht freigegeben | Event: %s",
                    event_id
                )

                continue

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
            "Veranstaltungsbuttons registriert: %s",
            event_id
        )

    logger.info(
        "Registrierung abgeschlossen | "
        "Erfolgreich: %s | "
        "Fehlgeschlagen: %s",
        registered,
        failed
    )


# ============================================================
# VERWAISTE VERANSTALTUNGEN BEREINIGEN
# ============================================================

async def cleanup_missing_event(
    planer,
    event_id,
    event_data
):

    # Die öffentliche Veranstaltungsnachricht
    # existiert nicht mehr.
    #
    # Der zugehörige Thread und alte
    # Standortnachrichten müssen ebenfalls
    # vollständig entfernt werden.

    try:

        await delete_event_thread(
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
            "Verbliebener Veranstaltungsthread "
            "konnte nicht entfernt werden | Event: %s",
            event_id
        )

        return False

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
        ValueError,
        TypeError,
        KeyError
    ):

        logger.exception(
            "Verbliebene Standortnachricht "
            "konnte nicht entfernt werden | Event: %s",
            event_id
        )

        return False

    try:

        await close_location_prompt(
            planer,
            event_id
        )

    except discord.HTTPException:

        logger.warning(
            "Private Standortabfrage konnte "
            "nicht geschlossen werden | Event: %s",
            event_id
        )

    logger.info(
        "Verwaiste Veranstaltung inklusive "
        "zugehörigem Thread bereinigt | Event: %s",
        event_id
    )

    return True


# ============================================================
# BESTEHENDE VERANSTALTUNGEN WIEDERHERSTELLEN
# ============================================================

async def restore_events(planer):

    # Lokaler Import verhindert zirkuläre Importe
    # zwischen den Verwaltungsmodulen.

    from aom_cleanup import get_expiration_date

    async with planer.event_lock:

        removed_events = []

        restored_events = 0

        failed_events = 0

        failed_locations = 0

        restored_threads = 0

        failed_threads = 0

        expired_events = 0

        now = datetime.now(timezone.utc)

        for event_id, event_data in list(
            planer.events.items()
        ):

            try:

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

                event_data.setdefault(
                    "attendees", []
                )

                event_data.setdefault(
                    "declined", []
                )

                event_data.setdefault(
                    "thread_id",
                    None
                )

                event_data.setdefault(
                    "thread_reference_message_id",
                    None
                )

                event_data["page"] = 0

                channel = planer.bot.get_channel(
                    event_data["channel_id"]
                )

                if channel is None:

                    channel = await planer.bot.fetch_channel(
                        event_data["channel_id"]
                    )

                if not isinstance(
                    channel,
                    discord.TextChannel
                ):

                    raise ValueError(
                        "Ungültiger Veranstaltungskanal."
                    )

                event_data["guild_id"] = (
                    channel.guild.id
                )

            except (
                discord.HTTPException,
                ValueError,
                TypeError,
                KeyError
            ):

                failed_events += 1

                logger.exception(
                    "Veranstaltungskanal konnte "
                    "nicht geladen werden: %s",
                    event_id
                )

                # Bei Kanalfehlern bleiben sämtliche
                # Veranstaltungsdaten erhalten.

                continue

            # =================================================
            # HAUPTNACHRICHT LADEN
            # =================================================

            try:

                message = await channel.fetch_message(
                    event_data["message_id"]
                )

                if (
                    planer.bot.user is None
                    or message.author.id
                    != planer.bot.user.id
                    or planer.is_start_message(message)
                ):

                    raise ValueError(
                        "Ungültige Veranstaltungsnachricht."
                    )

            except discord.NotFound:

                logger.warning(
                    "Veranstaltungsnachricht existiert "
                    "nicht mehr: %s",
                    event_id
                )

                cleanup_successful = (
                    await cleanup_missing_event(
                        planer,
                        event_id,
                        event_data
                    )
                )

                if cleanup_successful:

                    removed_events.append(
                        event_id
                    )

                else:

                    failed_events += 1

                continue

            except (
                discord.HTTPException,
                ValueError,
                TypeError,
                KeyError
            ):

                failed_events += 1

                logger.exception(
                    "Veranstaltungsnachricht konnte "
                    "nicht geladen werden: %s",
                    event_id
                )

                continue

            # =================================================
            # ABLAUFDATUM ÜBERPRÜFEN
            # =================================================

            try:

                expiration_date = get_expiration_date(
                    event_data
                )

            except (
                ValueError,
                TypeError,
                KeyError,
                OverflowError
            ):

                failed_events += 1

                logger.exception(
                    "Ablaufdatum konnte nicht "
                    "ermittelt werden | Event: %s",
                    event_id
                )

                continue

            if now >= expiration_date:

                expired_events += 1

                logger.info(
                    "Veranstaltung bereits abgelaufen. "
                    "Kein neuer Thread wird erstellt "
                    "| Event: %s",
                    event_id
                )

                # Die automatische Bereinigung
                # übernimmt die vollständige Löschung
                # nach Abschluss der Initialisierung.

                continue

            # =================================================
            # VERANSTALTUNGSTHREAD WIEDERHERSTELLEN
            # =================================================

            try:

                thread = await restore_event_thread(
                    planer,
                    event_data,
                    message=message
                )

                if thread is None:

                    failed_threads += 1

                    logger.warning(
                        "Veranstaltungsthread konnte "
                        "nicht vollständig wiederhergestellt "
                        "werden | Event: %s",
                        event_id
                    )

                else:

                    restored_threads += 1

                    logger.info(
                        "Veranstaltungsthread verfügbar "
                        "| Event: %s | Thread: %s",
                        event_id,
                        thread.id
                    )

            except (
                discord.HTTPException,
                AOMStorageError,
                ValueError,
                TypeError,
                KeyError
            ):

                failed_threads += 1

                logger.exception(
                    "Fehler bei der Wiederherstellung "
                    "des Veranstaltungsthreads "
                    "| Event: %s",
                    event_id
                )

            # Auch bei einem Threadfehler wird
            # versucht, die Veranstaltung selbst
            # vollständig wiederherzustellen.

            # =================================================
            # NEUES LAYOUT ERSTELLEN UND ANZEIGEN
            # =================================================

            try:

                layout = create_event_layout(
                    planer,
                    event_data,
                    page=0
                )

                await message.edit(
                    view=layout,
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

                restored_events += 1

                logger.info(
                    "Veranstaltung erfolgreich "
                    "wiederhergestellt: %s",
                    event_data["name"]
                )

            except (
                discord.HTTPException,
                ValueError,
                TypeError,
                KeyError
            ):

                failed_events += 1

                logger.exception(
                    "Veranstaltung konnte nicht auf "
                    "das neue Layout aktualisiert werden: %s",
                    event_id
                )

                # Wichtig:
                # Bei einem Layoutfehler bleiben sowohl
                # die Veranstaltungsdaten als auch die
                # bisherige Standortnachricht erhalten.
                #
                # Ein bereits erstellter Thread wird
                # ebenfalls nicht gelöscht.

                continue

            # =================================================
            # ALTE STANDORTNACHRICHT ENTFERNEN
            # =================================================

            # Dieser Abschnitt wird ausschließlich
            # nach erfolgreicher Aktualisierung der
            # öffentlichen Hauptnachricht ausgeführt.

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

                failed_locations += 1

                logger.exception(
                    "Alte Standortnachricht konnte "
                    "nicht vollständig entfernt werden: %s",
                    event_id
                )

        # =====================================================
        # NICHT MEHR EXISTIERENDE EVENTS ENTFERNEN
        # =====================================================

        removed_data = {}

        for event_id in removed_events:

            if event_id in planer.events:

                removed_data[event_id] = (
                    planer.events.pop(event_id)
                )

        # =====================================================
        # VERANSTALTUNGSDATEN SPEICHERN
        # =====================================================

        try:

            planer.save_events()

        except (AOMStorageError, ValueError):

            planer.events.update(
                removed_data
            )

            logger.exception(
                "Wiederhergestellte Veranstaltungen "
                "konnten nicht gespeichert werden."
            )

            raise

        # =====================================================
        # OFFENE LÖSCHANFRAGEN ENTFERNTER EVENTS SCHLIESSEN
        # =====================================================

        for event_id, event_data in removed_data.items():

            try:

                await expire_delete_request(
                    planer,
                    event_data
                )

            except Exception:

                logger.exception(
                    "Offene Löschanfragen konnten "
                    "bei der Wiederherstellung nicht "
                    "geschlossen werden | Event: %s",
                    event_id
                )

        logger.info(
            "Wiederherstellung abgeschlossen | "
            "Gespeicherte Veranstaltungen: %s | "
            "Wiederhergestellt: %s | "
            "Fehlgeschlagen: %s | "
            "Entfernt: %s | "
            "Standortfehler: %s | "
            "Verfügbare Threads: %s | "
            "Threadfehler: %s | "
            "Abgelaufene Veranstaltungen: %s",
            len(planer.events),
            restored_events,
            failed_events,
            len(removed_data),
            failed_locations,
            restored_threads,
            failed_threads,
            expired_events
        )
