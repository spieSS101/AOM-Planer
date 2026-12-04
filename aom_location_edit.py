
import logging
from copy import deepcopy

import discord

from aom_location import (
    convert_location_url,
    LocationError
)

from aom_forms import (
    MAX_LOCATION_URL_LENGTH,
    MAX_LOCATION_LENGTH,
    MAX_TIME_LENGTH,
    close_location_prompt,
    is_location_prompt_context
)

from aom_embeds import (
    create_event_layout,
    get_interaction_event
)

from aom_storage import AOMStorageError

from aom_permissions import can_edit_event

from aom_threads import (
    is_managed_event,
    activate_planning_thread
)


logger = logging.getLogger(__name__)


MAP_FIELDS = (
    "location_url",
    "google_maps",
    "apple_maps",
    "latitude",
    "longitude"
)


# ============================================================
# BERECHTIGUNGEN
# ============================================================

def can_edit_location(user, event_data):

    return can_edit_event(
        user,
        event_data
    )


# ============================================================
# KANAL DER PLANUNGSÜBERSICHT ABRUFEN
# ============================================================

async def get_event_channel(planer, event_data):

    channel_id = event_data["channel_id"]

    if channel_id not in planer.channel_ids:

        raise ValueError(
            "Veranstaltungskanal nicht freigegeben."
        )

    # Neue Veranstaltungen:
    # Die Übersicht befindet sich im Planungsthread.

    if is_managed_event(event_data):

        if event_data.get("status") != "active":

            raise ValueError(
                "Diese Veranstaltung ist nicht aktiv."
            )

        if channel_id != event_data.get("thread_id"):

            raise ValueError(
                "Ungültige Planungsthread-ID."
            )

        thread = await activate_planning_thread(
            planer,
            event_data
        )

        if thread is None:

            raise ValueError(
                "Der Planungsthread existiert nicht mehr."
            )

        if thread.id != channel_id:

            raise ValueError(
                "Ungültige Threadzuordnung."
            )

        return thread

    # Alte Veranstaltungen:
    # Die Übersicht befindet sich weiterhin im alten TC.

    channel = planer.bot.get_channel(channel_id)

    if channel is None:

        channel = await planer.bot.fetch_channel(
            channel_id
        )

    if not isinstance(
        channel,
        discord.TextChannel
    ):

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
# ALTE STANDORTNACHRICHT IDENTIFIZIEREN
# ============================================================

def is_location_message(
    planer,
    message,
    event_data
):

    if (
        planer.bot.user is None
        or message.author.id != planer.bot.user.id
        or message.channel.id != event_data["channel_id"]
        or planer.is_start_message(message)
        or message.id == event_data.get("message_id")
    ):

        return False

    expected_custom_id = (
        f'aom:location:{event_data["event_id"]}'
    )

    return any(
        getattr(component, "custom_id", None)
        == expected_custom_id
        for row in message.components
        for component in getattr(row, "children", [])
    )


# ============================================================
# STANDORTBEARBEITUNG AUS DER ÜBERSICHT ÖFFNEN
# ============================================================

async def open_location_modal(
    planer,
    interaction,
    event_id
):

    event_data = get_interaction_event(
        planer,
        interaction,
        event_id,
        require_event_message=True
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung ist nicht mehr verfügbar.",
            ephemeral=True
        )

        return

    if not can_edit_location(
        interaction.user,
        event_data
    ):

        await interaction.response.send_message(
            "Du hast keine Berechtigung, "
            "den Standort dieser Veranstaltung zu bearbeiten.",
            ephemeral=True
        )

        return

    await interaction.response.send_modal(
        AOMLocationEditModal(
            planer=planer,
            event_id=event_id,
            user_id=interaction.user.id,
            current_location=(
                event_data.get("location") or ""
            ),
            current_time=(
                event_data.get("time") or ""
            ),
            current_url=(
                event_data.get("location_url") or ""
            ),
            current_maps={
                key: event_data.get(key)
                for key in MAP_FIELDS
            }
        )
    )


# ============================================================
# PRIVATE STANDORTABFRAGE IM STARTING POINT
# ============================================================

async def open_location_prompt_modal(
    planer,
    interaction,
    event_id,
    parent_view
):

    event_data = planer.events.get(event_id)

    if not is_location_prompt_context(
        planer,
        interaction,
        event_data,
        parent_view
    ):

        await interaction.response.send_message(
            "Diese Standortabfrage ist "
            "nicht mehr verfügbar.",
            ephemeral=True
        )

        return

    if not can_edit_location(
        interaction.user,
        event_data
    ):

        await interaction.response.send_message(
            "Du darfst diese Veranstaltung "
            "nicht mehr bearbeiten.",
            ephemeral=True
        )

        return

    if event_data.get("location_url"):

        await interaction.response.defer()

        await close_location_prompt(
            planer,
            event_id
        )

        return

    await interaction.response.send_modal(
        AOMLocationEditModal(
            planer=planer,
            event_id=event_id,
            user_id=interaction.user.id,
            current_location=(
                event_data.get("location") or ""
            ),
            current_time=(
                event_data.get("time") or ""
            ),
            current_url="",
            current_maps={
                key: event_data.get(key)
                for key in MAP_FIELDS
            },
            link_only=True,
            parent_view=parent_view
        )
    )


# ============================================================
# STANDORTFORMULAR
# ============================================================

class AOMLocationEditModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        current_location="",
        current_time="",
        current_url="",
        link_only=False,
        parent_view=None,
        current_maps=None
    ):

        super().__init__(
            title=(
                "Standortlink hinzufügen"
                if link_only
                else "Standort bearbeiten"
            ),
            timeout=600
        )

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id

        self.current_location = current_location
        self.current_time = current_time
        self.current_url = current_url

        self.current_maps = current_maps

        self.link_only = link_only
        self.parent_view = parent_view

        self.processing = False
        self.completed = False

        if not self.link_only:

            self.location = discord.ui.TextInput(
                label="Ort",
                placeholder="Adresse oder Treffpunkt",
                default=current_location or None,
                max_length=MAX_LOCATION_LENGTH,
                required=True
            )

            self.add_item(self.location)

            self.event_time = discord.ui.TextInput(
                label="Uhrzeit (optional)",
                placeholder="Kann auch leer bleiben",
                default=current_time or None,
                max_length=MAX_TIME_LENGTH,
                required=False
            )

            self.add_item(self.event_time)

        self.location_url = discord.ui.TextInput(
            label="Kartenlink",
            placeholder=(
                "Google Maps oder Apple Karten"
                if link_only
                else (
                    "Google Maps oder Apple Karten – "
                    "leer lassen, um die Links zu entfernen."
                )
            ),
            style=discord.TextStyle.paragraph,
            default=current_url or None,
            max_length=MAX_LOCATION_URL_LENGTH,
            required=link_only
        )

        self.add_item(self.location_url)

    # ========================================================
    # INTERAKTION VALIDIEREN
    # ========================================================

    def is_valid_interaction(
        self,
        interaction,
        event_data
    ):

        if (
            event_data is None
            or interaction.user.id != self.user_id
            or not can_edit_location(
                interaction.user,
                event_data
            )
        ):

            return False

        if self.link_only:

            # Das private Formular wurde im Starting Point
            # geöffnet und nicht im Planungsthread.

            return is_location_prompt_context(
                self.planer,
                interaction,
                event_data,
                self.parent_view
            )

        # Reguläre Standortbearbeitung aus der
        # Planungsübersicht.

        return get_interaction_event(
            self.planer,
            interaction,
            self.event_id,
            require_event_message=False
        ) is event_data

    # ========================================================
    # FORMULAR ABSENDEN
    # ========================================================

    async def on_submit(self, interaction):

        event_data = self.planer.events.get(
            self.event_id
        )

        if not self.is_valid_interaction(
            interaction,
            event_data
        ):

            await interaction.response.send_message(
                "Diese Standortbearbeitung ist "
                "nicht mehr verfügbar.",
                ephemeral=True
            )

            return

        if self.processing or self.completed:

            await interaction.response.send_message(
                "Diese Standortänderung wird "
                "bereits verarbeitet.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            successful = await self.process_submission(
                interaction
            )

            if successful:

                self.completed = True

                self.stop()

        except Exception:

            logger.exception(
                "Unerwarteter Fehler bei der "
                "Standortbearbeitung | Event: %s",
                self.event_id
            )

            error_message = (
                "Die Standortbearbeitung konnte nicht "
                "vollständig abgeschlossen werden.\n\n"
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

    # ========================================================
    # FORMULAREINGABEN VERARBEITEN
    # ========================================================

    async def process_submission(
        self,
        interaction
    ):

        url = self.location_url.value.strip()

        if len(url) > MAX_LOCATION_URL_LENGTH:

            await interaction.response.send_message(
                "Der Standortlink ist zu lang.",
                ephemeral=True
            )

            return False

        if self.link_only and not url:

            await interaction.response.send_message(
                "Bitte gib einen gültigen "
                "Standortlink ein.",
                ephemeral=True
            )

            return False

        new_location = None
        new_time = None

        if not self.link_only:

            new_location = self.location.value.strip()

            new_time = self.event_time.value.strip()

            if not new_location:

                await interaction.response.send_message(
                    "Bitte gib einen Veranstaltungsort an.",
                    ephemeral=True
                )

                return False

            if len(new_location) > MAX_LOCATION_LENGTH:

                await interaction.response.send_message(
                    "Der Veranstaltungsort ist zu lang.",
                    ephemeral=True
                )

                return False

            if len(new_time) > MAX_TIME_LENGTH:

                await interaction.response.send_message(
                    "Die Uhrzeitangabe ist zu lang.",
                    ephemeral=True
                )

                return False

        location_changed = (
            not self.link_only
            and new_location != self.current_location
        )

        time_changed = (
            not self.link_only
            and new_time != self.current_time
        )

        url_changed = (
            url != self.current_url
        )

        # Wird der Ort geändert, ohne einen neuen
        # Kartenlink anzugeben, wird der alte Link entfernt.
        #
        # Damit verweist die Übersicht nicht versehentlich
        # auf den vorherigen Treffpunkt.

        if (
            location_changed
            and not url_changed
            and url
        ):

            url = ""

            url_changed = True

        await interaction.response.defer(
            ephemeral=True,
            thinking=True
        )

        location_data = None

        # ====================================================
        # GOOGLE MAPS UND APPLE KARTEN VERARBEITEN
        # ====================================================

        if url_changed:

            if url:

                try:

                    location_data = (
                        await convert_location_url(url)
                    )

                except LocationError as error:

                    await interaction.edit_original_response(
                        content=(
                            "**Standort konnte nicht "
                            "verarbeitet werden.**"
                            f"\n\n{error}"
                        )
                    )

                    return False

                except Exception:

                    logger.exception(
                        "Unerwarteter Fehler bei "
                        "der Standortverarbeitung."
                    )

                    await interaction.edit_original_response(
                        content=(
                            "Der Kartenlink konnte nicht "
                            "verarbeitet werden. "
                            "Bitte versuche es erneut."
                        )
                    )

                    return False

            else:

                location_data = {
                    "original_url": None,
                    "google_maps": None,
                    "apple_maps": None,
                    "latitude": None,
                    "longitude": None
                }

        # ====================================================
        # VERANSTALTUNG AKTUALISIEREN
        # ====================================================

        async with self.planer.event_lock:

            event_data = self.planer.events.get(
                self.event_id
            )

            # Berechtigungen nach der Verarbeitung
            # des Kartenlinks erneut überprüfen.

            if not self.is_valid_interaction(
                interaction,
                event_data
            ):

                await interaction.edit_original_response(
                    content=(
                        "Diese Veranstaltung ist "
                        "nicht mehr verfügbar."
                    )
                )

                return False

            # ================================================
            # GLEICHZEITIGE ÄNDERUNGEN SCHÜTZEN
            # ================================================

            current_url = (
                event_data.get("location_url") or ""
            )

            current_location = (
                event_data.get("location") or ""
            )

            current_time = (
                event_data.get("time") or ""
            )

            if (
                url_changed
                and current_url != self.current_url
            ):

                await interaction.edit_original_response(
                    content=(
                        "Der Standortlink wurde inzwischen "
                        "geändert. Bitte öffne die "
                        "Standortbearbeitung erneut."
                    )
                )

                return False

            if (
                (location_changed or url_changed)
                and current_location != self.current_location
            ):

                await interaction.edit_original_response(
                    content=(
                        "Der Veranstaltungsort wurde inzwischen "
                        "geändert. Bitte öffne die "
                        "Standortbearbeitung erneut."
                    )
                )

                return False

            if (
                time_changed
                and current_time != self.current_time
            ):

                await interaction.edit_original_response(
                    content=(
                        "Die Uhrzeit wurde inzwischen "
                        "geändert. Bitte öffne die "
                        "Standortbearbeitung erneut."
                    )
                )

                return False

            if (
                (location_changed or url_changed)
                and self.current_maps is not None
                and any(
                    event_data.get(key)
                    != self.current_maps.get(key)
                    for key in MAP_FIELDS
                )
            ):

                await interaction.edit_original_response(
                    content=(
                        "Die Kartendaten wurden inzwischen "
                        "geändert. Bitte öffne die "
                        "Standortbearbeitung erneut."
                    )
                )

                return False

            # ================================================
            # KEINE ÄNDERUNGEN VORGENOMMEN
            # ================================================

            if not (
                location_changed
                or time_changed
                or url_changed
            ):

                if event_data.get("location_url"):

                    await close_location_prompt(
                        self.planer,
                        self.event_id
                    )

                await remove_temporary_response(
                    interaction
                )

                return True

            previous_data = deepcopy(
                event_data
            )

            updated_data = deepcopy(
                event_data
            )

            if location_changed:

                updated_data["location"] = (
                    new_location
                )

            if time_changed:

                updated_data["time"] = (
                    new_time
                )

            if url_changed:

                updated_data.update({
                    "location_url": (
                        location_data["original_url"]
                    ),
                    "google_maps": (
                        location_data["google_maps"]
                    ),
                    "apple_maps": (
                        location_data["apple_maps"]
                    ),
                    "latitude": (
                        location_data["latitude"]
                    ),
                    "longitude": (
                        location_data["longitude"]
                    )
                })

            updated_data["location_pending"] = False

            updated_data["page"] = 0

            # ================================================
            # PLANUNGSÜBERSICHT VORBEREITEN
            # ================================================

            try:

                layout = create_event_layout(
                    self.planer,
                    updated_data,
                    page=0
                )

                channel = await get_event_channel(
                    self.planer,
                    event_data
                )

                message = await channel.fetch_message(
                    event_data["message_id"]
                )

                if (
                    self.planer.bot.user is None
                    or message.author.id
                    != self.planer.bot.user.id
                    or message.channel.id
                    != event_data["channel_id"]
                    or message.id
                    != event_data["message_id"]
                    or self.planer.is_start_message(message)
                ):

                    raise ValueError(
                        "Ungültige Veranstaltungsnachricht."
                    )

                if (
                    is_managed_event(event_data)
                    and not self.planer.is_event_message(
                        message,
                        event_data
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
                    "Standortänderung konnte nicht "
                    "vorbereitet werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "aktualisiert werden. "
                        "Die bisherigen Angaben bleiben erhalten."
                    )
                )

                return False

            # ================================================
            # ÄNDERUNGEN DAUERHAFT SPEICHERN
            # ================================================

            event_data.clear()

            event_data.update(
                updated_data
            )

            try:

                self.planer.save_events()

            except AOMStorageError:

                event_data.clear()

                event_data.update(
                    previous_data
                )

                logger.exception(
                    "Standort konnte nicht gespeichert werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Standortänderung konnte nicht "
                        "dauerhaft gespeichert werden."
                    )
                )

                return False

            # ================================================
            # ÖFFENTLICHE PLANUNGSÜBERSICHT AKTUALISIEREN
            # ================================================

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

                event_data.clear()

                event_data.update(
                    previous_data
                )

                logger.exception(
                    "Veranstaltungsnachricht konnte "
                    "nicht aktualisiert werden."
                )

                try:

                    self.planer.save_events()

                except AOMStorageError:

                    # Die zuletzt erfolgreich gespeicherten
                    # Daten wieder in den Arbeitsspeicher
                    # übernehmen.

                    event_data.clear()

                    event_data.update(
                        updated_data
                    )

                    logger.exception(
                        "Standortänderung konnte nicht "
                        "dauerhaft zurückgesetzt werden."
                    )

                    await interaction.edit_original_response(
                        content=(
                            "Die Veranstaltung konnte nicht "
                            "aktualisiert werden. Auch das "
                            "Zurücksetzen der gespeicherten "
                            "Änderung ist fehlgeschlagen."
                        )
                    )

                    return False

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "aktualisiert werden. Die "
                        "Standortänderung wurde zurückgesetzt."
                    )
                )

                return False

            # ================================================
            # PRIVATE STANDORTABFRAGE SCHLIESSEN
            # ================================================

            if (
                event_data.get("location_url")
                or location_changed
            ):

                await close_location_prompt(
                    self.planer,
                    self.event_id
                )

            # ================================================
            # ALTE STANDORTNACHRICHTEN BEREINIGEN
            # ================================================

            if event_data.get("location_message_id"):

                try:

                    await delete_location_message(
                        self.planer,
                        event_data
                    )

                    self.planer.save_events()

                except (
                    discord.HTTPException,
                    AOMStorageError,
                    ValueError
                ):

                    logger.exception(
                        "Alte Standortnachricht konnte "
                        "nicht vollständig entfernt werden."
                    )

                    await interaction.edit_original_response(
                        content=(
                            "Die Standortänderung wurde gespeichert, "
                            "aber eine alte Standortnachricht "
                            "konnte nicht vollständig entfernt werden."
                        )
                    )

                    return True

        logger.info(
            "Standort aktualisiert | Event: %s | Nutzer: %s "
            "| Ort geändert: %s | Uhrzeit geändert: %s "
            "| Kartenlink geändert: %s",
            self.event_id,
            interaction.user.id,
            location_changed,
            time_changed,
            url_changed
        )

        # Keine zusätzliche Erfolgsnachricht.

        await remove_temporary_response(
            interaction
        )

        return True


# ============================================================
# TEMPORÄRE INTERAKTIONSANTWORT ENTFERNEN
# ============================================================

async def remove_temporary_response(interaction):

    try:

        await interaction.delete_original_response()

    except discord.NotFound:

        pass

    except discord.HTTPException:

        logger.warning(
            "Temporäre Standortantwort konnte "
            "nicht entfernt werden."
        )


# ============================================================
# ALTE STANDORTNACHRICHT LÖSCHEN
# ============================================================

async def delete_location_message(
    planer,
    event_data
):

    message_id = event_data.get(
        "location_message_id"
    )

    if not message_id:

        return

    if message_id == event_data.get("message_id"):

        raise ValueError(
            "Standortnachricht entspricht "
            "der Veranstaltungsnachricht."
        )

    try:

        channel = await get_event_channel(
            planer,
            event_data
        )

        message = await channel.fetch_message(
            message_id
        )

        if not is_location_message(
            planer,
            message,
            event_data
        ):

            raise ValueError(
                "Löschung der Standortnachricht verweigert."
            )

        await message.delete()

    except discord.NotFound:

        pass

    event_data.pop(
        "location_message_id",
        None
    )


# ============================================================
# KOMPATIBILITÄT MIT ALTER STANDORTVERWALTUNG
# ============================================================

async def create_location_message(
    planer,
    event_data
):

    # Es werden keine zusätzlichen öffentlichen
    # Standortnachrichten mehr erstellt.

    await restore_location_message(
        planer,
        event_data
    )

    return None


def register_location_views(planer):

    # Standortbuttons sind bereits Bestandteil
    # der persistenten Planungsübersicht.

    return


async def restore_location_message(
    planer,
    event_data
):

    had_message = bool(
        event_data.get("location_message_id")
    )

    was_pending = bool(
        event_data.get("location_pending")
    )

    await delete_location_message(
        planer,
        event_data
    )

    event_data["location_pending"] = False

    if had_message or was_pending:

        planer.save_events()

        logger.info(
            "Alte Standortverwaltung entfernt | Event: %s",
            event_data["event_id"]
        )
