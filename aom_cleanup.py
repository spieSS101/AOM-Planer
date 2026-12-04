
import logging

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import discord
from discord.ext import tasks

from aom_storage import AOMStorageError
from aom_location_edit import delete_location_message
from aom_threads import delete_event_thread
from aom_forms import close_location_prompt
from aom_delete_requests import expire_delete_request


logger = logging.getLogger(__name__)

BERLIN_TIMEZONE = ZoneInfo("Europe/Berlin")

FALLBACK_DAYS = 21


def get_creation_date(event_data):

    created_at = event_data.get("created_at")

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

    # Kompatibilität mit älteren Veranstaltungen

    message_id = event_data.get("message_id")

    if message_id:

        return discord.utils.snowflake_time(
            int(message_id)
        )

    raise ValueError(
        "Erstellungszeitpunkt konnte nicht ermittelt werden."
    )


def get_expiration_date(event_data):

    valid_dates = []

    unknown_dates = False

    for value in event_data.get("dates", []):

        try:

            parsed_date = datetime.strptime(
                value,
                "%d.%m.%Y"
            )

            valid_dates.append(parsed_date)

        except (ValueError, TypeError):

            unknown_dates = True

    # Freitext oder keine erkennbaren Termine:
    # Löschung nach 21 Tagen

    if unknown_dates or not valid_dates:

        return (
            get_creation_date(event_data)
            + timedelta(days=FALLBACK_DAYS)
        )

    # Alle Termine sind eindeutig erkennbar:
    # Löschung 48 Stunden nach Ende des letzten Tages

    latest_date = max(valid_dates)

    end_of_day = (
        latest_date + timedelta(days=1)
    ).replace(tzinfo=BERLIN_TIMEZONE)

    return (
        end_of_day.astimezone(timezone.utc)
        + timedelta(hours=48)
    )


class AOMCleanup:

    def __init__(self, planer):

        self.planer = planer

    def start(self):

        if not self.cleanup_loop.is_running():

            self.cleanup_loop.start()

            logger.info(
                "Automatische Veranstaltungsbereinigung gestartet."
            )

    def stop(self):

        if self.cleanup_loop.is_running():

            self.cleanup_loop.cancel()

    @tasks.loop(minutes=1)
    async def cleanup_loop(self):

        await self.cleanup_expired_events()

    @cleanup_loop.before_loop
    async def before_cleanup(self):

        await self.planer.bot.wait_until_ready()

    async def cleanup_expired_events(self):

        if not self.planer.initialized:

            return

        async with self.planer.event_lock:

            now = datetime.now(timezone.utc)

            for event_id, event_data in list(
                self.planer.events.items()
            ):

                try:

                    expiration_date = get_expiration_date(
                        event_data
                    )

                    if now < expiration_date:

                        continue

                    request = event_data.get(
                        "delete_request"
                    )

                    if (
                        request
                        and request.get("status")
                        == "processing"
                    ):

                        # Eine genehmigte Löschanfrage
                        # wird bereits verarbeitet.

                        continue

                    await self.delete_expired_event(
                        event_id,
                        event_data
                    )

                except Exception:

                    logger.exception(
                        "Fehler bei der automatischen "
                        "Veranstaltungsbereinigung: %s",
                        event_id
                    )

    async def delete_expired_event(
        self,
        event_id,
        event_data
    ):

        if (
            event_data["channel_id"]
            not in self.planer.channel_ids
        ):

            logger.warning(
                "Automatische Löschung verweigert: "
                "Kanal nicht freigegeben | Event: %s",
                event_id
            )

            return

        message = None

        # ====================================================
        # VERANSTALTUNGSNACHRICHT ÜBERPRÜFEN
        # ====================================================

        try:

            channel = self.planer.bot.get_channel(
                event_data["channel_id"]
            )

            if channel is None:

                channel = await self.planer.bot.fetch_channel(
                    event_data["channel_id"]
                )

            if not isinstance(
                channel, discord.TextChannel
            ):

                logger.warning(
                    "Ungültiger Veranstaltungskanal: %s",
                    event_id
                )

                return

            message = await channel.fetch_message(
                event_data["message_id"]
            )

            if (
                self.planer.bot.user is None
                or message.author.id
                != self.planer.bot.user.id
            ):

                logger.warning(
                    "Automatische Löschung verweigert: "
                    "Nachricht gehört nicht zum AOM Planer."
                )

                return

            if self.planer.is_start_message(message):

                logger.warning(
                    "Automatische Löschung verweigert: "
                    "Permanente Startnachricht erkannt."
                )

                return

        except discord.NotFound:

            message = None

            logger.info(
                "Abgelaufene Veranstaltungsnachricht "
                "existiert bereits nicht mehr: %s",
                event_id
            )

        except discord.HTTPException:

            logger.exception(
                "Abgelaufene Veranstaltung konnte "
                "nicht geladen werden: %s",
                event_id
            )

            return

        # ====================================================
        # ZUGEHÖRIGEN THREAD VOLLSTÄNDIG LÖSCHEN
        # ====================================================

        try:

            await delete_event_thread(
                self.planer,
                event_data
            )

        except (
            discord.HTTPException,
            ValueError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Zugehöriger Veranstaltungsthread "
                "konnte nicht gelöscht werden | Event: %s",
                event_id
            )

            # Die Veranstaltung bleibt gespeichert.
            # Beim nächsten Durchlauf wird die
            # Threadlöschung erneut versucht.

            return

        # ====================================================
        # ALTE STANDORTNACHRICHT ENTFERNEN
        # ====================================================

        try:

            await delete_location_message(
                self.planer,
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
                "Zugehörige Standortnachricht konnte "
                "nicht gelöscht werden | Event: %s",
                event_id
            )

            return

        # ====================================================
        # ÖFFENTLICHE VERANSTALTUNGSNACHRICHT LÖSCHEN
        # ====================================================

        if message is not None:

            try:

                await message.delete()

            except discord.NotFound:

                pass

            except discord.HTTPException:

                logger.exception(
                    "Abgelaufene Veranstaltungsnachricht "
                    "konnte nicht gelöscht werden: %s",
                    event_id
                )

                return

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
                "nicht geschlossen werden | Event: %s",
                event_id
            )

        # ====================================================
        # VERANSTALTUNGSDATEN DAUERHAFT ENTFERNEN
        # ====================================================

        del self.planer.events[event_id]

        try:

            self.planer.save_events()

        except AOMStorageError:

            self.planer.events[event_id] = event_data

            logger.exception(
                "Automatische Löschung konnte "
                "nicht gespeichert werden: %s",
                event_id
            )

            return

        # ====================================================
        # OFFENE LÖSCHANFRAGEN SCHLIESSEN
        # ====================================================

        try:

            await expire_delete_request(
                self.planer,
                event_data
            )

        except Exception:

            logger.exception(
                "Offene Löschanfragen konnten "
                "nicht geschlossen werden | Event: %s",
                event_id
            )

        logger.info(
            "Veranstaltung inklusive Thread, "
            "Threadnachrichten und zugehöriger "
            "Standortnachricht automatisch gelöscht: "
            "%s | ID: %s",
            event_data["name"],
            event_id
        )
