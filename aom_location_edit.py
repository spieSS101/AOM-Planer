
import logging
from copy import deepcopy

import discord

from aom_location import (
    convert_location_url,
    LocationError
)

from aom_forms import MAX_LOCATION_URL_LENGTH
from aom_embeds import create_event_layout
from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


def can_edit_location(user, event_data):

    permissions = getattr(
        user,
        "guild_permissions",
        None
    )

    return (
        user.id == event_data["creator_id"]
        or (
            permissions is not None
            and permissions.administrator
        )
    )


async def get_event_channel(planer, event_data):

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


def is_location_message(
    planer,
    message,
    event_data
):

    if (
        planer.bot.user is None
        or message.author.id != planer.bot.user.id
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


async def open_location_modal(
    planer,
    interaction,
    event_id
):

    event_data = planer.events.get(event_id)

    if (
        event_data is None
        or interaction.channel_id
        not in planer.channel_ids
        or interaction.channel_id
        != event_data["channel_id"]
        or interaction.message is None
        or interaction.message.id
        != event_data.get("message_id")
    ):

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
            "Nur der Veranstaltungsersteller oder "
            "Administratoren können den Standortlink "
            "bearbeiten.",
            ephemeral=True
        )
        return

    await interaction.response.send_modal(
        AOMLocationEditModal(
            planer,
            event_id,
            interaction.user.id,
            event_data.get("location_url") or ""
        )
    )


class AOMLocationEditModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        user_id,
        current_url=""
    ):

        super().__init__(
            title="Standortlink bearbeiten",
            timeout=600
        )

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id
        self.current_url = current_url

        self.location_url = discord.ui.TextInput(
            label="Google Maps oder Apple Karten",
            placeholder=(
                "Kartenlink einfügen – "
                "leer lassen zum Entfernen"
            ),
            style=discord.TextStyle.paragraph,
            default=current_url or None,
            max_length=MAX_LOCATION_URL_LENGTH,
            required=False
        )

        self.add_item(self.location_url)

    def is_valid_interaction(
        self,
        interaction,
        event_data
    ):

        return (
            event_data is not None
            and interaction.user.id == self.user_id
            and interaction.channel_id
            in self.planer.channel_ids
            and interaction.channel_id
            == event_data["channel_id"]
            and can_edit_location(
                interaction.user,
                event_data
            )
        )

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

        url = self.location_url.value.strip()

        if len(url) > MAX_LOCATION_URL_LENGTH:

            await interaction.response.send_message(
                "Der Standortlink ist zu lang.",
                ephemeral=True
            )
            return

        await interaction.response.defer(
            ephemeral=True,
            thinking=True
        )

        if url:

            try:

                location_data = await convert_location_url(
                    url
                )

            except LocationError as error:

                await interaction.edit_original_response(
                    content=(
                        "**Standort konnte nicht "
                        "verarbeitet werden.**"
                        f"\n\n{error}"
                    )
                )
                return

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
                return

        else:

            location_data = {
                "original_url": None,
                "google_maps": None,
                "apple_maps": None,
                "latitude": None,
                "longitude": None
            }

        async with self.planer.event_lock:

            event_data = self.planer.events.get(
                self.event_id
            )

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
                return

            if (
                (event_data.get("location_url") or "")
                != self.current_url
            ):

                await interaction.edit_original_response(
                    content=(
                        "Der Standortlink wurde inzwischen "
                        "geändert. Bitte öffne die "
                        "Standortbearbeitung erneut."
                    )
                )
                return

            previous_data = deepcopy(event_data)

            event_data.update({
                "location_url": location_data["original_url"],
                "google_maps": location_data["google_maps"],
                "apple_maps": location_data["apple_maps"],
                "latitude": location_data["latitude"],
                "longitude": location_data["longitude"],
                "location_pending": False,
                "page": 0
            })

            try:

                layout = create_event_layout(
                    self.planer,
                    event_data,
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
                    or self.planer.is_start_message(message)
                ):

                    raise ValueError(
                        "Ungültige Veranstaltungsnachricht."
                    )

            except (
                discord.HTTPException,
                ValueError,
                TypeError,
                KeyError
            ):

                event_data.clear()
                event_data.update(previous_data)

                logger.exception(
                    "Standortänderung konnte nicht "
                    "vorbereitet werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "aktualisiert werden. "
                        "Der bisherige Standort bleibt erhalten."
                    )
                )
                return

            try:

                self.planer.save_events()

            except AOMStorageError:

                event_data.clear()
                event_data.update(previous_data)

                logger.exception(
                    "Standort konnte nicht gespeichert werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Standortänderung konnte nicht "
                        "dauerhaft gespeichert werden."
                    )
                )
                return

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
                event_data.update(previous_data)

                logger.exception(
                    "Veranstaltungsnachricht konnte "
                    "nicht aktualisiert werden."
                )

                try:

                    self.planer.save_events()

                except AOMStorageError:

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
                    return

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "aktualisiert werden. Die "
                        "Standortänderung wurde zurückgesetzt."
                    )
                )
                return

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
                        "konnte nicht entfernt werden."
                    )
                )
                return

        logger.info(
            "Standort %s | Event: %s | Nutzer: %s",
            "aktualisiert" if url else "entfernt",
            self.event_id,
            interaction.user.id
        )

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            logger.warning(
                "Temporäre Standortantwort konnte "
                "nicht entfernt werden."
            )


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


async def create_location_message(
    planer,
    event_data
):

    # Kompatibilität mit bisherigen Aufrufen.
    # Es werden keine neuen Standortnachrichten erstellt.

    await restore_location_message(
        planer,
        event_data
    )

    return None


def register_location_views(planer):

    # Standortbuttons sind jetzt Bestandteil
    # der persistenten Veranstaltungsansicht.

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
