
import logging

from copy import deepcopy
from datetime import datetime, timezone

import discord

from aom_embeds import (
    create_event_layout,
    get_interaction_event
)

from aom_forms import (
    MAX_EVENT_NAME_LENGTH,
    MAX_DESCRIPTION_LENGTH,
    MAX_DATE_LENGTH,
    MAX_DATES,
    MAX_TIME_LENGTH,
    MAX_LOCATION_LENGTH,
    sort_dates,
    close_location_prompt
)

from aom_dates import parse_date

from aom_permissions import can_edit_event

from aom_storage import AOMStorageError

from aom_threads import (
    is_managed_event,
    get_event_thread,
    get_thread_name,
    rename_event_chat
)

from aom_location_edit import get_event_channel


logger = logging.getLogger(__name__)


FIELD_LIMITS = {
    "name": MAX_EVENT_NAME_LENGTH,
    "description": MAX_DESCRIPTION_LENGTH,
    "time": MAX_TIME_LENGTH,
    "location": MAX_LOCATION_LENGTH
}


EDITABLE_FIELDS = (
    "name",
    "description",
    "dates",
    "time",
    "location"
)


MAP_FIELDS = (
    "location_url",
    "google_maps",
    "apple_maps",
    "latitude",
    "longitude"
)


# ============================================================
# AKTUELLE VERANSTALTUNGSDATEN
# ============================================================

def get_editable_data(event):

    return {
        "name": event.get("name") or "",
        "description": (
            event.get("description") or ""
        ),
        "dates": list(
            event.get("dates", [])
        ),
        "time": event.get("time") or "",
        "location": event.get("location") or ""
    }


# ============================================================
# TERMINVORSCHLÄGE VERARBEITEN
# ============================================================

def parse_event_dates(value, original_dates):

    lines = [
        line.strip()
        for line in value.splitlines()
        if line.strip()
    ]

    if not 1 <= len(lines) <= MAX_DATES:

        raise ValueError(
            f"Bitte gib 1 bis {MAX_DATES} Termine an, "
            "einen pro Zeile."
        )

    known = {
        date.casefold(): date
        for date in original_dates
    }

    dates = []

    seen = set()

    for line in lines:

        if len(line) > MAX_DATE_LENGTH:

            raise ValueError(
                "Ein Terminvorschlag darf maximal "
                f"{MAX_DATE_LENGTH} Zeichen enthalten."
            )

        date = known.get(
            line.casefold()
        )

        if date is None:

            date = parse_date(line)

        key = date.casefold()

        if key not in seen:

            seen.add(key)

            dates.append(date)

    return sort_dates(dates)


# ============================================================
# BESTEHENDE TERMINSTIMMEN ERHALTEN
# ============================================================

def preserve_date_votes(event, dates):

    previous = {}

    for date, voters in event.get(
        "date_votes", {}
    ).items():

        key = date.casefold()

        previous[key] = list(
            dict.fromkeys(
                previous.get(key, []) + voters
            )
        )

    return {
        date: list(
            previous.get(
                date.casefold(),
                []
            )
        )
        for date in dates
    }


# ============================================================
# EINGABEN VALIDIEREN
# ============================================================

def validate_data(data):

    if any(
        not data[field]
        for field in (
            "name",
            "description",
            "location"
        )
    ):

        raise ValueError(
            "Bitte fülle alle Pflichtfelder aus."
        )

    for field, limit in FIELD_LIMITS.items():

        if len(data[field]) > limit:

            raise ValueError(
                "Ein Eingabefeld überschreitet "
                f"die erlaubten {limit} Zeichen."
            )

    if not 1 <= len(data["dates"]) <= MAX_DATES:

        raise ValueError(
            f"Bitte gib 1 bis {MAX_DATES} Termine an."
        )

    if any(
        not date or len(date) > MAX_DATE_LENGTH
        for date in data["dates"]
    ):

        raise ValueError(
            "Ein Terminvorschlag ist ungültig oder zu lang."
        )


# ============================================================
# BERECHTIGUNGEN
# ============================================================

def can_edit_time(interaction, event_data):

    return can_edit_event(
        interaction.user,
        event_data
    )


# ============================================================
# BEARBEITUNGSFORMULAR
# ============================================================

class AOMEventEditModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        event_data
    ):

        super().__init__(
            title="Veranstaltung bearbeiten",
            timeout=600
        )

        self.planer = planer

        self.event_id = event_id

        self.user_id = user_id

        self.original = get_editable_data(
            event_data
        )

        self.original_maps = {
            key: event_data.get(key)
            for key in MAP_FIELDS
        }

        self.processing = False

        self.completed = False

        date_text = "\n".join(
            self.original["dates"]
        )

        self.date_limit = max(
            500,
            len(date_text)
        )

        # ====================================================
        # VERANSTALTUNGSNAME
        # ====================================================

        self.event_name = discord.ui.TextInput(
            label="Veranstaltungsname",
            default=self.original["name"],
            max_length=MAX_EVENT_NAME_LENGTH,
            required=True
        )

        # ====================================================
        # BESCHREIBUNG
        # ====================================================

        self.description = discord.ui.TextInput(
            label="Beschreibung",
            default=self.original["description"],
            placeholder="Was steht an?",
            style=discord.TextStyle.paragraph,
            max_length=MAX_DESCRIPTION_LENGTH,
            required=True
        )

        # ====================================================
        # TERMINVORSCHLÄGE
        # ====================================================

        self.dates = discord.ui.TextInput(
            label="Terminvorschläge",
            default=date_text,
            placeholder="Ein Datum pro Zeile!",
            style=discord.TextStyle.paragraph,
            max_length=self.date_limit,
            required=True
        )

        # ====================================================
        # UHRZEIT
        # ====================================================

        self.event_time = discord.ui.TextInput(
            label="Uhrzeit (optional)",
            default=self.original["time"] or None,
            placeholder="Kann auch leer bleiben",
            max_length=MAX_TIME_LENGTH,
            required=False
        )

        # ====================================================
        # VERANSTALTUNGSORT
        # ====================================================

        self.location = discord.ui.TextInput(
            label="Ort",
            default=self.original["location"],
            placeholder=(
                "Bei geändertem Treffpunkt wird "
                "der Kartenlink entfernt."
            ),
            max_length=MAX_LOCATION_LENGTH,
            required=True
        )

        for field in (
            self.event_name,
            self.description,
            self.dates,
            self.event_time,
            self.location
        ):

            self.add_item(field)

    # ========================================================
    # FORMULAR ABSENDEN
    # ========================================================

    async def on_submit(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Dieses Formular gehört einem anderen Nutzer.",
                ephemeral=True
            )

            return

        if (
            self.processing
            or self.completed
        ):

            await interaction.response.send_message(
                "Diese Änderung wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        # Auch nach dem Öffnen des Formulars
        # die aktuellen Zugriffsrechte überprüfen.

        event = get_interaction_event(
            self.planer,
            interaction,
            self.event_id,
            require_event_message=False
        )

        if (
            event is None
            or not can_edit_event(
                interaction.user,
                event
            )
        ):

            await interaction.response.send_message(
                "Diese Veranstaltung ist nicht mehr verfügbar "
                "oder du darfst sie nicht bearbeiten.",
                ephemeral=True
            )

            return

        try:

            raw = self.dates.value.strip()

            if len(raw) > self.date_limit:

                raise ValueError(
                    "Die Terminvorschläge sind zu lang."
                )

            if raw == "\n".join(
                self.original["dates"]
            ):

                dates = list(
                    self.original["dates"]
                )

            else:

                dates = parse_event_dates(
                    raw,
                    self.original["dates"]
                )

            data = {
                "name": (
                    self.event_name.value.strip()
                ),
                "description": (
                    self.description.value.strip()
                ),
                "dates": dates,
                "time": (
                    self.event_time.value.strip()
                ),
                "location": (
                    self.location.value.strip()
                )
            }

            validate_data(data)

        except ValueError as error:

            await interaction.response.send_message(
                str(error),
                ephemeral=True
            )

            return

        self.processing = True

        try:

            successful = await update_event(
                self.planer,
                interaction,
                self.event_id,
                self.original,
                data,
                self.original_maps
            )

            if successful:

                self.completed = True

                self.stop()

        except Exception:

            logger.exception(
                "Veranstaltungsbearbeitung fehlgeschlagen "
                "| Event: %s",
                self.event_id
            )

            error_message = (
                "Ein unerwarteter Fehler ist aufgetreten. "
                "Bitte prüfe die Veranstaltungsübersicht."
            )

            try:

                if interaction.response.is_done():

                    await interaction.edit_original_response(
                        content=error_message
                    )

                else:

                    await interaction.response.send_message(
                        error_message,
                        ephemeral=True
                    )

            except discord.HTTPException:

                pass

        finally:

            self.processing = False


# ============================================================
# BEARBEITUNGSFORMULAR ÖFFNEN
# ============================================================

async def open_event_edit_modal(
    planer,
    interaction,
    event_id
):

    event = get_interaction_event(
        planer,
        interaction,
        event_id,
        require_event_message=True
    )

    if event is None:

        await interaction.response.send_message(
            "Diese Veranstaltung ist nicht mehr verfügbar.",
            ephemeral=True
        )

        return

    if not can_edit_event(
        interaction.user,
        event
    ):

        await interaction.response.send_message(
            "Du darfst diese Veranstaltung nicht bearbeiten.",
            ephemeral=True
        )

        return

    await interaction.response.send_modal(
        AOMEventEditModal(
            planer,
            event_id,
            interaction.user.id,
            event
        )
    )


# ============================================================
# KOMPATIBILITÄT MIT BISHERIGEM UHRZEITBUTTON
# ============================================================

async def open_time_modal(
    planer,
    interaction,
    event_id
):

    await open_event_edit_modal(
        planer,
        interaction,
        event_id
    )


# ============================================================
# VERANSTALTUNGSCHAT UMBENENNEN
# ============================================================

async def rename_event_thread(
    planer,
    event
):

    # Neue Veranstaltungen:
    #
    # Der Veranstaltungs-TC wird umbenannt.
    # Der Planungsthread behält seinen festen Namen.

    if is_managed_event(event):

        return await rename_event_chat(
            planer,
            event
        )

    # Alte Veranstaltungen:
    #
    # Der bisherige Chat-Thread trägt weiterhin
    # den Namen der Veranstaltung.

    thread = await get_event_thread(
        planer,
        event
    )

    if thread is None:

        return False

    name = get_thread_name(event)

    if thread.name == name:

        return True

    was_archived = thread.archived

    if was_archived:

        thread = await thread.edit(
            archived=False,
            reason=(
                "AOM-Veranstaltungsname geändert"
            )
        )

    try:

        thread = await thread.edit(
            name=name,
            reason=(
                "AOM-Veranstaltungsname geändert"
            )
        )

    finally:

        if was_archived:

            await thread.edit(
                archived=True,
                reason=(
                    "AOM: Archivstatus wiederherstellen"
                )
            )

    return True


# ============================================================
# TEMPORÄRE ANTWORT ENTFERNEN
# ============================================================

async def remove_response(interaction):

    try:

        await interaction.delete_original_response()

    except discord.NotFound:

        pass

    except discord.HTTPException:

        logger.warning(
            "Temporäre Bearbeitungsantwort "
            "konnte nicht entfernt werden."
        )


# ============================================================
# VERANSTALTUNG AKTUALISIEREN
# ============================================================

async def update_event(
    planer,
    interaction,
    event_id,
    original,
    new_data,
    original_maps
):

    from aom_cleanup import get_expiration_date

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    warnings = []

    async with planer.event_lock:

        # ====================================================
        # VERANSTALTUNG UND ZUGRIFF ÜBERPRÜFEN
        # ====================================================

        event = get_interaction_event(
            planer,
            interaction,
            event_id,
            require_event_message=False
        )

        if event is None:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung ist "
                    "nicht mehr verfügbar."
                )
            )

            return False

        if not can_edit_event(
            interaction.user,
            event
        ):

            await interaction.edit_original_response(
                content=(
                    "Du darfst diese Veranstaltung "
                    "nicht bearbeiten."
                )
            )

            return False

        if (
            event.get("delete_request") or {}
        ).get("status") == "processing":

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung wird gerade gelöscht."
                )
            )

            return False

        # ====================================================
        # GEÄNDERTE FELDER ERMITTELN
        # ====================================================

        current = get_editable_data(event)

        changed = [
            key
            for key in EDITABLE_FIELDS
            if new_data[key] != original[key]
        ]

        # Zeitgleich vorgenommene Änderungen schützen.

        if any(
            current[key] != original[key]
            and current[key] != new_data[key]
            for key in changed
        ):

            await interaction.edit_original_response(
                content=(
                    "Die Veranstaltung wurde inzwischen "
                    "bearbeitet. Bitte öffne das Formular erneut."
                )
            )

            return False

        changed = [
            key
            for key in changed
            if current[key] != new_data[key]
        ]

        if not changed:

            await remove_response(interaction)

            return True

        # ====================================================
        # ZEITGLEICH GEÄNDERTE KARTENLINKS SCHÜTZEN
        # ====================================================

        if (
            "location" in changed
            and any(
                event.get(key) != original_maps.get(key)
                for key in MAP_FIELDS
            )
        ):

            await interaction.edit_original_response(
                content=(
                    "Der Kartenlink wurde inzwischen geändert. "
                    "Bitte öffne das Formular erneut."
                )
            )

            return False

        # ====================================================
        # NEUE VERANSTALTUNGSDATEN VORBEREITEN
        # ====================================================

        previous = deepcopy(event)

        updated = deepcopy(event)

        for key in changed:

            updated[key] = deepcopy(
                new_data[key]
            )

        # ====================================================
        # TERMINSTIMMEN ERHALTEN
        # ====================================================

        # Unveränderte Termine behalten ihre Stimmen.
        # Neue Termine beginnen bei null Stimmen.
        # Entfernte Termine verlieren ihre Stimmen.

        if "dates" in changed:

            updated["date_votes"] = preserve_date_votes(
                event,
                updated["dates"]
            )

        # ====================================================
        # VERALTETE KARTENLINKS ENTFERNEN
        # ====================================================

        if "location" in changed:

            updated.update({
                key: None
                for key in MAP_FIELDS
            })

            updated["location_pending"] = False

        updated["page"] = 0

        # ====================================================
        # NEUE DATEN UND LAYOUT PRÜFEN
        # ====================================================

        try:

            validate_data(
                get_editable_data(updated)
            )

            if (
                "dates" in changed
                and get_expiration_date(updated)
                <= datetime.now(timezone.utc)
            ):

                raise ValueError(
                    "Die neuen Termine würden zur sofortigen "
                    "automatischen Löschung führen."
                )

            layout = create_event_layout(
                planer,
                updated,
                page=0
            )

        except (
            ValueError,
            TypeError,
            KeyError
        ) as error:

            await interaction.edit_original_response(
                content=(
                    "Die Änderung ist nicht möglich.\n\n"
                    f"{error}"
                )
            )

            return False

        # ====================================================
        # PLANUNGSÜBERSICHT ABRUFEN
        # ====================================================

        try:

            channel = await get_event_channel(
                planer,
                event
            )

            message = await channel.fetch_message(
                event["message_id"]
            )

            if (
                planer.bot.user is None
                or message.author.id != planer.bot.user.id
                or message.channel.id != channel.id
                or message.channel.id != event["channel_id"]
                or message.id != event["message_id"]
                or planer.is_start_message(message)
            ):

                raise ValueError(
                    "Ungültige Veranstaltungsnachricht."
                )

            # Bei neuen Veranstaltungen zusätzlich
            # die eindeutige Event-Zuordnung überprüfen.

            if (
                is_managed_event(event)
                and not planer.is_event_message(
                    message,
                    event
                )
            ):

                raise ValueError(
                    "Die Planungsübersicht konnte "
                    "nicht eindeutig identifiziert werden."
                )

        except (
            discord.HTTPException,
            ValueError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Veranstaltungsnachricht konnte "
                "nicht geladen werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Übersicht konnte nicht geladen werden. "
                    "Die Angaben bleiben unverändert."
                )
            )

            return False

        # ====================================================
        # NEUE ANGABEN DAUERHAFT SPEICHERN
        # ====================================================

        event.clear()

        event.update(updated)

        try:

            planer.save_events()

        except AOMStorageError:

            event.clear()

            event.update(previous)

            logger.exception(
                "Veranstaltungsänderung konnte "
                "nicht gespeichert werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Änderungen konnten "
                    "nicht gespeichert werden."
                )
            )

            return False

        # ====================================================
        # PLANUNGSÜBERSICHT AKTUALISIEREN
        # ====================================================

        try:

            await message.edit(
                view=layout,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        except (
            discord.HTTPException,
            ValueError
        ):

            event.clear()

            event.update(previous)

            try:

                planer.save_events()

            except AOMStorageError:

                # Zuletzt erfolgreich gespeicherte
                # Daten wieder in den Arbeitsspeicher
                # übernehmen.

                event.clear()

                event.update(updated)

                logger.exception(
                    "Zurücksetzen der Veranstaltungsänderung "
                    "fehlgeschlagen."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Übersicht konnte nicht aktualisiert "
                        "werden. Auch das Zurücksetzen der "
                        "gespeicherten Daten ist fehlgeschlagen."
                    )
                )

                return False

            logger.exception(
                "Veranstaltungsübersicht konnte "
                "nicht aktualisiert werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Übersicht konnte nicht aktualisiert "
                    "werden. Die vorherigen Angaben wurden "
                    "wiederhergestellt."
                )
            )

            return False

        # ====================================================
        # ALTE PRIVATE STANDORTABFRAGE SCHLIESSEN
        # ====================================================

        if "location" in changed:

            try:

                await close_location_prompt(
                    planer,
                    event_id
                )

            except discord.HTTPException:

                logger.exception(
                    "Alte Standortabfrage konnte "
                    "nicht geschlossen werden."
                )

                warnings.append(
                    "Die alte Standortabfrage konnte "
                    "nicht geschlossen werden."
                )

        # ====================================================
        # VERANSTALTUNGSCHAT UMBENENNEN
        # ====================================================

        if "name" in changed:

            should_rename = (
                is_managed_event(event)
                or bool(event.get("thread_id"))
            )

            if should_rename:

                try:

                    renamed = await rename_event_thread(
                        planer,
                        event
                    )

                    if not renamed:

                        warnings.append(
                            "Der zugehörige Veranstaltungschat "
                            "konnte nicht umbenannt werden."
                        )

                except (
                    discord.HTTPException,
                    discord.ClientException,
                    ValueError,
                    TypeError,
                    KeyError
                ):

                    logger.exception(
                        "Veranstaltungschat konnte nicht "
                        "umbenannt werden | Event: %s",
                        event_id
                    )

                    warnings.append(
                        "Der Veranstaltungschat konnte "
                        "nicht vollständig aktualisiert werden."
                    )

        # ====================================================
        # ÄNDERUNGEN PROTOKOLLIEREN
        # ====================================================

        logger.info(
            "Veranstaltung bearbeitet | "
            "Event: %s | Nutzer: %s | Felder: %s",
            event_id,
            interaction.user.id,
            ", ".join(changed)
        )

    # ========================================================
    # INTERAKTION ABSCHLIESSEN
    # ========================================================

    if warnings:

        await interaction.edit_original_response(
            content=(
                "Die Veranstaltung wurde gespeichert.\n\n"
                + "\n".join(warnings)
            )
        )

    else:

        # Keine zusätzliche Erfolgsnachricht.

        await remove_response(interaction)

    return True


# ============================================================
# KOMPATIBILITÄT MIT ALTER UHRZEITFUNKTION
# ============================================================

async def update_event_time(
    planer,
    interaction,
    event_id,
    new_time
):

    event = get_interaction_event(
        planer,
        interaction,
        event_id,
        require_event_message=False
    )

    if (
        event is None
        or not can_edit_event(
            interaction.user,
            event
        )
    ):

        await interaction.response.send_message(
            "Diese Veranstaltung ist nicht verfügbar "
            "oder du darfst sie nicht bearbeiten.",
            ephemeral=True
        )

        return False

    original = get_editable_data(event)

    data = deepcopy(original)

    data["time"] = new_time.strip()

    maps = {
        key: event.get(key)
        for key in MAP_FIELDS
    }

    return await update_event(
        planer,
        interaction,
        event_id,
        original,
        data,
        maps
    )
