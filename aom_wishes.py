
import logging
import uuid

from copy import deepcopy
from datetime import datetime, timezone

import discord

from aom_embeds import (
    WISH_CATEGORIES,
    MAX_SELECT_OPTIONS,
    create_event_layout,
    get_interaction_event
)

from aom_storage import AOMStorageError

from aom_threads import is_managed_event


logger = logging.getLogger(__name__)


MAX_WISH_LENGTH = 80

# Ein Dropdown-Platz bleibt für das
# Zurücknehmen der eigenen Stimmen reserviert.

MAX_WISH_OPTIONS = MAX_SELECT_OPTIONS - 1

MAX_MESSAGE_TEXT = 4000

MAX_MESSAGE_COMPONENTS = 40


# ============================================================
# DISCORD-KOMPONENTENLIMIT
# ============================================================

def validate_layout_limits(layout):

    if layout.total_children_count > MAX_MESSAGE_COMPONENTS:

        raise ValueError(
            "Das Komponentenlimit dieser Veranstaltung "
            "wurde erreicht."
        )

    total_text_length = sum(
        len(item.content)
        for item in layout.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    )

    if total_text_length > MAX_MESSAGE_TEXT:

        raise ValueError(
            "Das Textlimit dieser Veranstaltung "
            "wurde erreicht. Bitte entferne zuerst "
            "einen bestehenden Wunsch."
        )


# ============================================================
# FORMULAR ZUM HINZUFÜGEN EINES WUNSCHES
# ============================================================

class AOMWishModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        category,
        user_id
    ):

        super().__init__(
            title=(
                f"Wunsch hinzufügen – "
                f"{WISH_CATEGORIES[category]}"
            )[:45],
            timeout=600
        )

        self.planer = planer

        self.event_id = event_id

        self.category = category

        self.user_id = user_id

        self.processing = False

        self.completed = False

    wish_name = discord.ui.TextInput(
        label="Was wünschst du dir?",
        placeholder="Gib deinen Wunsch ein",
        min_length=1,
        max_length=MAX_WISH_LENGTH,
        required=True
    )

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
                "Dieser Wunsch wird bereits verarbeitet.",
                ephemeral=True
            )

            return

        # Zugriff auf die Veranstaltung erneut prüfen.
        #
        # Das Formular darf nicht verwendet werden,
        # wenn der Nutzer inzwischen seine AOM-Rolle
        # verloren hat oder die Veranstaltung gelöscht wurde.

        event_data = get_interaction_event(
            self.planer,
            interaction,
            self.event_id,
            require_event_message=False
        )

        if event_data is None:

            await interaction.response.send_message(
                "Diese Veranstaltung ist nicht mehr verfügbar "
                "oder du besitzt keine Zugriffsberechtigung.",
                ephemeral=True
            )

            return

        name = " ".join(
            self.wish_name.value.strip().split()
        )

        if not name or len(name) > MAX_WISH_LENGTH:

            await interaction.response.send_message(
                f"Ein Wunsch muss zwischen 1 und "
                f"{MAX_WISH_LENGTH} Zeichen enthalten.",
                ephemeral=True
            )

            return

        self.processing = True

        try:

            successful = await add_wish(
                self.planer,
                interaction,
                self.event_id,
                self.category,
                name
            )

            if successful:

                self.completed = True

                self.stop()

        except Exception:

            logger.exception(
                "Wunsch konnte nicht vollständig "
                "verarbeitet werden | Event: %s",
                self.event_id
            )

            error_message = (
                "Beim Hinzufügen des Wunsches ist "
                "ein unerwarteter Fehler aufgetreten.\n\n"
                "Bitte prüfe die Planungsübersicht, "
                "bevor du den Wunsch erneut hinzufügst."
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
# WUNSCHFORMULAR ÖFFNEN
# ============================================================

async def open_wish_modal(
    planer,
    interaction,
    event_id,
    category
):

    # ========================================================
    # VERANSTALTUNG UND PERSONENKREIS ÜBERPRÜFEN
    # ========================================================

    event_data = get_interaction_event(
        planer,
        interaction,
        event_id,
        require_event_message=True
    )

    if event_data is None:

        await interaction.response.send_message(
            "Diese Veranstaltung ist nicht mehr verfügbar "
            "oder du besitzt keine Zugriffsberechtigung.",
            ephemeral=True
        )

        return

    # ========================================================
    # WUNSCHKATEGORIE ÜBERPRÜFEN
    # ========================================================

    if category not in WISH_CATEGORIES:

        await interaction.response.send_message(
            "Diese Wunschkategorie ist ungültig.",
            ephemeral=True
        )

        return

    wishes = event_data.get(
        "wishes", {}
    ).get(category, [])

    # ========================================================
    # ANZAHL DER WÜNSCHE ÜBERPRÜFEN
    # ========================================================

    if len(wishes) >= MAX_WISH_OPTIONS:

        await interaction.response.send_message(
            f"Diese Kategorie hat ihr Limit von "
            f"{MAX_WISH_OPTIONS} Wünschen erreicht.\n\n"
            "Es können keine weiteren Wünsche "
            "hinzugefügt werden, bis ein bestehender "
            "Wunsch entfernt wurde.",
            ephemeral=True
        )

        return

    # ========================================================
    # FORMULAR ANZEIGEN
    # ========================================================

    await interaction.response.send_modal(
        AOMWishModal(
            planer,
            event_id,
            category,
            interaction.user.id
        )
    )


# ============================================================
# PLANUNGSÜBERSICHT ABRUFEN
# ============================================================

async def get_wish_message(
    planer,
    event_data
):

    from aom_location_edit import (
        get_event_channel
    )

    # Bei neuen Veranstaltungen wird der
    # Planungsthread geladen.
    #
    # Bei alten Veranstaltungen wird weiterhin
    # der bisherige Planungskanal verwendet.
    #
    # Archivierte Planungsthreads werden bei
    # Bedarf automatisch wieder aktiviert.

    channel = await get_event_channel(
        planer,
        event_data
    )

    message = await channel.fetch_message(
        event_data["message_id"]
    )

    if (
        planer.bot.user is None
        or message.author.id != planer.bot.user.id
        or message.channel.id != event_data["channel_id"]
        or message.id != event_data["message_id"]
        or planer.is_start_message(message)
    ):

        raise ValueError(
            "Ungültige Veranstaltungsnachricht."
        )

    # Bei neuen Veranstaltungen zusätzlich
    # die eindeutige Event-Zuordnung überprüfen.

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
# WUNSCH HINZUFÜGEN
# ============================================================

async def add_wish(
    planer,
    interaction,
    event_id,
    category,
    name
):

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    async with planer.event_lock:

        # ====================================================
        # VERANSTALTUNG UND ZUGRIFF ÜBERPRÜFEN
        # ====================================================

        event_data = get_interaction_event(
            planer,
            interaction,
            event_id,
            require_event_message=False
        )

        if event_data is None:

            await interaction.edit_original_response(
                content=(
                    "Diese Veranstaltung ist nicht mehr "
                    "verfügbar oder du besitzt keine "
                    "Zugriffsberechtigung."
                )
            )

            return False

        # ====================================================
        # WUNSCHKATEGORIE VALIDIEREN
        # ====================================================

        if category not in WISH_CATEGORIES:

            await interaction.edit_original_response(
                content=(
                    "Diese Wunschkategorie ist ungültig."
                )
            )

            return False

        # ====================================================
        # WUNSCHTEXT VALIDIEREN
        # ====================================================

        name = " ".join(
            name.strip().split()
        )

        if not name or len(name) > MAX_WISH_LENGTH:

            await interaction.edit_original_response(
                content=(
                    f"Ein Wunsch muss zwischen 1 und "
                    f"{MAX_WISH_LENGTH} Zeichen enthalten."
                )
            )

            return False

        # ====================================================
        # ANZAHL DER WÜNSCHE ERNEUT ÜBERPRÜFEN
        # ====================================================

        existing_wishes = event_data.get(
            "wishes", {}
        ).get(category, [])

        if len(existing_wishes) >= MAX_WISH_OPTIONS:

            await interaction.edit_original_response(
                content=(
                    f"Diese Kategorie hat ihr Limit von "
                    f"{MAX_WISH_OPTIONS} Wünschen erreicht.\n\n"
                    "Bitte entferne zuerst einen "
                    "bestehenden Wunsch."
                )
            )

            return False

        # ====================================================
        # BISHERIGE VERANSTALTUNGSDATEN SICHERN
        # ====================================================

        previous_data = deepcopy(
            event_data
        )

        updated_data = deepcopy(
            event_data
        )

        wishes = updated_data.setdefault(
            "wishes", {}
        ).setdefault(
            category,
            []
        )

        # ====================================================
        # KI-DUPLIKATERKENNUNG
        # ====================================================

        # Die KI-gestützte Duplikaterkennung wird
        # später an dieser Stelle integriert.
        #
        # Aktuell wird jeder Wunsch separat hinzugefügt.

        # ====================================================
        # NEUEN WUNSCH ERSTELLEN
        # ====================================================

        wish = {

            "wish_id": uuid.uuid4().hex,

            "name": name,

            "creator_id": interaction.user.id,

            "created_at": datetime.now(
                timezone.utc
            ).isoformat(),

            # Der Ersteller stimmt automatisch
            # für seinen eigenen Wunsch.

            "votes": [
                interaction.user.id
            ]
        }

        wishes.append(wish)

        updated_data["page"] = 0

        # ====================================================
        # NEUES LAYOUT ERSTELLEN UND VALIDIEREN
        # ====================================================

        try:

            layout = create_event_layout(
                planer,
                updated_data,
                page=0
            )

            validate_layout_limits(
                layout
            )

        except (
            ValueError,
            TypeError,
            KeyError
        ) as error:

            logger.warning(
                "Wunsch wegen Layoutfehler abgelehnt | "
                "Event: %s | Grund: %s",
                event_id,
                error
            )

            await interaction.edit_original_response(
                content=(
                    "Der Wunsch konnte nicht "
                    "hinzugefügt werden.\n\n"
                    f"{error}"
                )
            )

            return False

        # ====================================================
        # PLANUNGSÜBERSICHT ABRUFEN
        # ====================================================

        try:

            message = await get_wish_message(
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
                "Planungsübersicht konnte nicht "
                "geladen werden | Event: %s",
                event_id
            )

            await interaction.edit_original_response(
                content=(
                    "Die Planungsübersicht konnte nicht "
                    "geladen werden. Dein Wunsch "
                    "wurde nicht gespeichert."
                )
            )

            return False

        # ====================================================
        # WUNSCH DAUERHAFT SPEICHERN
        # ====================================================

        event_data.clear()

        event_data.update(
            updated_data
        )

        try:

            planer.save_events()

        except (
            AOMStorageError,
            ValueError
        ):

            event_data.clear()

            event_data.update(
                previous_data
            )

            logger.exception(
                "Wunsch konnte nicht gespeichert werden "
                "| Event: %s",
                event_id
            )

            await interaction.edit_original_response(
                content=(
                    "Dein Wunsch konnte nicht dauerhaft "
                    "gespeichert werden."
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

            logger.exception(
                "Gespeicherter Wunsch konnte "
                "in Discord nicht angezeigt werden "
                "| Event: %s",
                event_id
            )

            await interaction.edit_original_response(
                content=(
                    "Dein Wunsch wurde gespeichert, "
                    "aber die Planungsübersicht konnte "
                    "nicht aktualisiert werden."
                )
            )

            # Der Wunsch wurde bereits gespeichert.
            # Eine erneute Verarbeitung desselben
            # Formulars muss verhindert werden.

            return True

        # ====================================================
        # WUNSCH PROTOKOLLIEREN
        # ====================================================

        logger.info(
            "Wunsch hinzugefügt und gespeichert | "
            "Wunsch: %s | "
            "Kategorie: %s | "
            "Event: %s | "
            "Nutzer: %s | "
            "Personenkreis: %s",
            name,
            category,
            event_id,
            interaction.user.id,
            event_data.get(
                "audience_role_id",
                "legacy"
            )
        )

    # ========================================================
    # TEMPORÄRE ANTWORT ENTFERNEN
    # ========================================================

    # Keine zusätzliche Erfolgsnachricht.

    try:

        await interaction.delete_original_response()

    except discord.NotFound:

        pass

    except discord.HTTPException:

        logger.warning(
            "Temporäre Antwort konnte nicht "
            "entfernt werden."
        )

    return True
