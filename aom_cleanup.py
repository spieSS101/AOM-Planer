 

import logging

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import discord
from discord.ext import tasks

from aom_storage import AOMStorageError

from aom_forms import close_location_prompt

from aom_threads import is_managed_event

from aom_delete_requests import expire_delete_request


logger = logging.getLogger(__name__)


BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")

FALLBACK_DAYS = 21


# ============================================================
# ERSTELLUNGSZEITPUNKT ERMITTELN
# ============================================================

def get_creation_date(event_data):

    created_at = event_data.get(
        "created_at"
    )

    if created_at:

        creation_date = datetime.fromisoformat(
            created_at
        )

        if creation_date.tzinfo is None:

            creation_date = creation_date.replace(
                tzinfo=timezone.utc
            )

        return creation_date.astimezone(
            timezone.utc
        )

    # Kompatibilität mit älteren Veranstaltungen.

    message_id = event_data.get(
        "message_id"
    )

    if message_id:

        return discord.utils.snowflake_time(
            int(message_id)
        )

    raise ValueError(
        "Erstellungszeitpunkt konnte nicht ermittelt werden."
    )


# ============================================================
# AUTOMATISCHEN LÖSCHZEITPUNKT BERECHNEN
# ============================================================

def get_expiration_date(event_data):

    valid_dates = []

    unknown_dates = False

    for value in event_data.get(
        "dates", []
    ):

        try:

            parsed_date = datetime.strptime(
                value,
                "%d.%m.%Y"
            )

            valid_dates.append(
                parsed_date
            )

        except (
            ValueError,
            TypeError
        ):

            unknown_dates = True

    # ========================================================
    # FREITEXT ODER NICHT ERKENNBARE TERMINE
    # ========================================================

    # Sobald mindestens ein Termin nicht eindeutig
    # erkannt wird, gilt die Löschfrist von 21 Tagen.

    if unknown_dates or not valid_dates:

        return (
            get_creation_date(event_data)
            + timedelta(days=FALLBACK_DAYS)
        )

    # ========================================================
    # EINDEUTIG ERKENNBARE TERMINE
    # ========================================================

    # Löschung 48 Stunden nach Ablauf
    # des spätesten vorgeschlagenen Tages.

    latest_date = max(
        valid_dates
    )

    end_of_day = (
        latest_date + timedelta(days=1)
    ).replace(
        tzinfo=BERLIN_TIMEZONE
    )

    return (
        end_of_day.astimezone(timezone.utc)
        + timedelta(hours=48)
    )


# ============================================================
# AUTOMATISCHE VERANSTALTUNGSBEREINIGUNG
# ============================================================

class AOMCleanup:

    def __init__(self, planer):

        self.planer = planer

    # ========================================================
    # HINTERGRUNDPROZESS STARTEN
    # ========================================================

    def start(self):

        if not self.cleanup_loop.is_running():

            self.cleanup_loop.start()

            logger.info(
                "Automatische Veranstaltungsbereinigung "
                "gestartet."
            )

    # ========================================================
    # HINTERGRUNDPROZESS BEENDEN
    # ========================================================

    def stop(self):

        if self.cleanup_loop.is_running():

            self.cleanup_loop.cancel()

    # ========================================================
    # AUTOMATISCHE ÜBERPRÜFUNG
    # ========================================================

    @tasks.loop(minutes=1)
    async def cleanup_loop(self):

        await self.cleanup_expired_events()

    @cleanup_loop.before_loop
    async def before_cleanup(self):

        await self.planer.bot.wait_until_ready()

    # ========================================================
    # ABGELAUFENE VERANSTALTUNGEN ERMITTELN
    # ========================================================

    async def cleanup_expired_events(self):

        if not self.planer.initialized:

            return

        if not self.planer.bot.is_ready():

            return

        async with self.planer.event_lock:

            now = datetime.now(
                timezone.utc
            )

            for event_id, event_data in list(
                self.planer.events.items()
            ):

                try:

                    # Sicherstellen, dass weiterhin
                    # derselbe Datensatz verarbeitet wird.

                    if self.planer.events.get(
                        event_id
                    ) is not event_data:

                        continue

                    expiration_date = get_expiration_date(
                        event_data
                    )

                    # Solange die Veranstaltung nicht
                    # abgelaufen ist, passiert nichts.

                    if now < expiration_date:

                        continue

                    # ========================================
                    # LAUFENDE LÖSCHANFRAGEN BERÜCKSICHTIGEN
                    # ========================================

                    request = (
                        event_data.get("delete_request")
                        or {}
                    )

                    if request.get("status") == "processing":

                        # Eine genehmigte Löschanfrage
                        # wird bereits verarbeitet.

                        continue

                    # ========================================
                    # UNVOLLSTÄNDIGE VERANSTALTUNGEN
                    # ========================================

                    if is_managed_event(event_data):

                        status = event_data.get(
                            "status"
                        )

                        if status == "creating":

                            await self.planer.rollback_event_creation(
                                event_data
                            )

                            continue

                        if status != "active":

                            logger.warning(
                                "Automatische Löschung verweigert "
                                "| Unbekannter Status: %s "
                                "| Event: %s",
                                status,
                                event_id
                            )

                            continue

                    # ========================================
                    # ABGELAUFENE VERANSTALTUNG LÖSCHEN
                    # ========================================

                    await self.delete_expired_event(
                        event_id,
                        event_data
                    )

                except Exception:

                    # Ein Fehler bei einer Veranstaltung
                    # darf nicht verhindern, dass andere
                    # Veranstaltungen verarbeitet werden.

                    logger.exception(
                        "Fehler bei der automatischen "
                        "Veranstaltungsbereinigung | Event: %s",
                        event_id
                    )

    # ========================================================
    # ABGELAUFENE VERANSTALTUNG LÖSCHEN
    # ========================================================

    async def delete_expired_event(
        self,
        event_id,
        event_data
    ):

        # Die Löschfunktionen werden erst hier importiert,
        # um gegenseitige Modulabhängigkeiten zu vermeiden.

        from aom_management import (
            delete_managed_event_space,
            delete_legacy_event_space
        )

        # Diese Funktion wird innerhalb
        # des Event-Locks ausgeführt.

        if self.planer.events.get(
            event_id
        ) is not event_data:

            return False

        if event_data.get("event_id") != event_id:

            logger.warning(
                "Automatische Löschung verweigert "
                "| Ungültige Event-ID: %s",
                event_id
            )

            return False

        # ====================================================
        # VERANSTALTUNGSSTRUKTUR LÖSCHEN
        # ====================================================

        try:

            if is_managed_event(event_data):

                if event_data.get("status") != "active":

                    raise ValueError(
                        "Die Veranstaltung ist nicht aktiv."
                    )

                # Neue Kanalstruktur:
                #
                # Der gesamte Veranstaltungs-TC wird
                # inklusive aller Threads und sämtlicher
                # Chatnachrichten gelöscht.
                #
                # Die Löschfunktion überprüft vorher:
                #
                # - Discord-Server
                # - Kategorie
                # - Gespeicherte Kanal-ID
                # - Eindeutige Event-ID im Kanalthema
                # - Schutz permanenter Planungskanäle

                await delete_managed_event_space(
                    self.planer,
                    event_data
                )

            else:

                # Alte Kanalstruktur:
                #
                # Nur die Veranstaltungsnachricht,
                # der zugehörige Chat-Thread und alte
                # Standortnachrichten werden gelöscht.
                #
                # Der gemeinsame Planungskanal
                # bleibt vollständig erhalten.

                await delete_legacy_event_space(
                    self.planer,
                    event_data
                )

        except ValueError as error:

            logger.warning(
                "Automatische Löschung verweigert "
                "| Event: %s | Grund: %s",
                event_id,
                error
            )

            return False

        except (
            discord.HTTPException,
            discord.ClientException,
            AOMStorageError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Abgelaufene Veranstaltung konnte "
                "nicht vollständig gelöscht werden "
                "| Event: %s",
                event_id
            )

            # Die Veranstaltung bleibt gespeichert.
            # Beim nächsten Durchlauf wird die
            # Löschung erneut versucht.

            return False

        # ====================================================
        # PRIVATE STANDORTABFRAGE SCHLIESSEN
        # ====================================================

        try:

            await close_location_prompt(
                self.planer,
                event_id
            )

        except discord.HTTPException:

            logger.warning(
                "Private Standortabfrage konnte "
                "nicht geschlossen werden "
                "| Event: %s",
                event_id
            )

        # ====================================================
        # VERANSTALTUNG AUS SPEICHERDATEI ENTFERNEN
        # ====================================================

        del self.planer.events[event_id]

        try:

            self.planer.save_events()

        except AOMStorageError:

            # Falls die Speicherung fehlschlägt,
            # bleibt der Datensatz für einen weiteren
            # Bereinigungsversuch erhalten.

            self.planer.events[event_id] = (
                event_data
            )

            logger.exception(
                "Automatische Veranstaltungslöschung "
                "konnte nicht gespeichert werden "
                "| Event: %s",
                event_id
            )

            return False

        # ====================================================
        # OFFENE LÖSCHANFRAGEN UNGÜLTIG MACHEN
        # ====================================================

        try:

            await expire_delete_request(
                self.planer,
                event_data
            )

        except Exception:

            logger.exception(
                "Offene Löschanfragen konnten "
                "nicht geschlossen werden "
                "| Event: %s",
                event_id
            )

        # ====================================================
        # AUTOMATISCHE LÖSCHUNG PROTOKOLLIEREN
        # ====================================================

        logger.info(
            "Veranstaltung automatisch gelöscht | "
            "Name: %s | Event: %s | "
            "Neue Kanalstruktur: %s",
            event_data.get("name"),
            event_id,
            is_managed_event(event_data)
        )

        return True
