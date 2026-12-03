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


def create_location_embed(event_data):

    event_name = discord.utils.escape_markdown(
        event_data["name"]
    )

    return discord.Embed(
        title="📍 Standortlink hinzufügen",
        description=(
            f"**Veranstaltung: {event_name}**\n\n"
            "Für diese Veranstaltung wurde noch kein "
            "Standortlink hinterlegt.\n\n"
            "Du kannst einen Link von Google Maps "
            "oder Apple Karten hinzufügen."
        ),
        color=discord.Color.blue()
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


class AOMLocationEditButton(discord.ui.Button):

    def __init__(self, planer, event_id):

        super().__init__(
            label="Link hinzufügen",
            emoji="📍",
            style=discord.ButtonStyle.primary,
            custom_id=f"aom:location:{event_id}"
        )

        self.planer = planer
        self.event_id = event_id

    async def callback(self, interaction):

        event_data = self.planer.events.get(
            self.event_id
        )

        if event_data is None:

            await interaction.response.send_message(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )
            return

        if (
            interaction.channel_id
            not in self.planer.channel_ids
            or interaction.channel_id
            != event_data["channel_id"]
            or interaction.message is None
            or interaction.message.id
            != event_data.get("location_message_id")
        ):

            await interaction.response.send_message(
                "Diese Standortanfrage ist ungültig.",
                ephemeral=True
            )
            return

        if not can_edit_location(
            interaction.user,
            event_data
        ):

            await interaction.response.send_message(
                "Nur der Veranstaltungsersteller oder "
                "Administratoren können den "
                "Standortlink hinzufügen.",
                ephemeral=True
            )
            return

        if event_data.get("location_url"):

            await interaction.response.send_message(
                "Für diese Veranstaltung wurde bereits "
                "ein Standortlink hinterlegt.",
                ephemeral=True
            )
            return

        await interaction.response.send_modal(
            AOMLocationEditModal(
                self.planer,
                self.event_id,
                interaction.user.id
            )
        )


class AOMLocationEditView(discord.ui.View):

    def __init__(self, planer, event_id):

        super().__init__(timeout=None)

        self.add_item(
            AOMLocationEditButton(
                planer,
                event_id
            )
        )


class AOMLocationEditModal(discord.ui.Modal):

    def __init__(
        self,
        planer,
        event_id,
        user_id
    ):

        super().__init__(
            title="Standortlink hinzufügen",
            timeout=600
        )

        self.planer = planer
        self.event_id = event_id
        self.user_id = user_id

    location_url = discord.ui.TextInput(
        label="Google Maps oder Apple Karten",
        placeholder=(
            "https://maps.app.goo.gl/... "
            "oder https://maps.apple.com/..."
        ),
        style=discord.TextStyle.paragraph,
        max_length=MAX_LOCATION_URL_LENGTH,
        required=True
    )

    async def on_submit(self, interaction):

        event_data = self.planer.events.get(
            self.event_id
        )

        if (
            event_data is None
            or interaction.user.id != self.user_id
            or interaction.channel_id
            not in self.planer.channel_ids
            or interaction.channel_id
            != event_data["channel_id"]
            or not can_edit_location(
                interaction.user,
                event_data
            )
        ):

            await interaction.response.send_message(
                "Diese Standortanfrage ist nicht mehr verfügbar.",
                ephemeral=True
            )
            return

        if event_data.get("location_url"):

            await interaction.response.send_message(
                "Es wurde bereits ein Standortlink hinterlegt.",
                ephemeral=True
            )
            return

        url = self.location_url.value.strip()

        if (
            not url
            or len(url) > MAX_LOCATION_URL_LENGTH
        ):

            await interaction.response.send_message(
                "Bitte gib einen gültigen Standortlink ein.",
                ephemeral=True
            )
            return

        await interaction.response.defer(
            ephemeral=True,
            thinking=True
        )

        try:

            location_data = await convert_location_url(
                url
            )

        except LocationError as error:

            await interaction.edit_original_response(
                content=(
                    "**Standort konnte nicht verarbeitet werden.**"
                    f"\n\n{error}"
                )
            )
            return

        async with self.planer.event_lock:

            event_data = self.planer.events.get(
                self.event_id
            )

            if (
                event_data is None
                or interaction.channel_id
                not in self.planer.channel_ids
                or interaction.channel_id
                != event_data["channel_id"]
                or not can_edit_location(
                    interaction.user,
                    event_data
                )
            ):

                await interaction.edit_original_response(
                    content=(
                        "Diese Veranstaltung ist "
                        "nicht mehr verfügbar."
                    )
                )
                return

            if event_data.get("location_url"):

                await interaction.edit_original_response(
                    content=(
                        "Es wurde bereits ein "
                        "Standortlink hinterlegt."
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

            except ValueError as error:

                event_data.clear()

                event_data.update(
                    previous_data
                )

                logger.warning(
                    "Standort wegen Layoutlimit abgelehnt | "
                    "Event: %s | Grund: %s",
                    self.event_id,
                    error
                )

                await interaction.edit_original_response(
                    content=(
                        "Der Standortlink konnte nicht "
                        "hinzugefügt werden.\n\n"
                        f"{error}\n\n"
                        "Bitte versuche es mit einem "
                        "kürzeren Kartenlink oder entferne "
                        "nicht mehr benötigte Wünsche."
                    )
                )
                return

            try:

                channel = await get_event_channel(
                    self.planer,
                    event_data
                )

                message = await channel.fetch_message(
                    event_data["message_id"]
                )

                if (
                    message.author.id
                    != self.planer.bot.user.id
                    or self.planer.is_start_message(message)
                ):

                    raise ValueError(
                        "Ungültige Veranstaltungsnachricht."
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
                    "nicht geladen werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Die Veranstaltung konnte nicht "
                        "geladen werden. Der Standortlink "
                        "wurde nicht gespeichert."
                    )
                )
                return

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
                        "Der Standortlink konnte nicht "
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

                event_data.update(
                    previous_data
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

                logger.exception(
                    "Veranstaltungsnachricht konnte "
                    "nicht aktualisiert werden."
                )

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
                    "Standortanfrage konnte nicht "
                    "vollständig entfernt werden."
                )

                await interaction.edit_original_response(
                    content=(
                        "Der Standort wurde gespeichert, "
                        "aber die zusätzliche Standortanfrage "
                        "konnte nicht vollständig entfernt werden."
                    )
                )
                return

        logger.info(
            "Standort nachträglich hinzugefügt | "
            "Event: %s | Nutzer: %s",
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


async def create_location_message(
    planer,
    event_data
):

    if event_data.get("location_url"):

        return

    if not event_data.get("location_pending"):

        return

    channel = await get_event_channel(
        planer,
        event_data
    )

    existing_id = event_data.get(
        "location_message_id"
    )

    if existing_id:

        try:

            message = await channel.fetch_message(
                existing_id
            )

            if not is_location_message(
                planer,
                message,
                event_data
            ):

                raise ValueError(
                    "Ungültige Standortnachricht."
                )

            await message.edit(
                embed=create_location_embed(event_data),
                view=AOMLocationEditView(
                    planer,
                    event_data["event_id"]
                ),
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

            return message

        except discord.NotFound:

            event_data.pop(
                "location_message_id",
                None
            )

    message = await channel.send(
        embed=create_location_embed(event_data),
        view=AOMLocationEditView(
            planer,
            event_data["event_id"]
        ),
        allowed_mentions=(
            discord.AllowedMentions.none()
        )
    )

    event_data["location_message_id"] = message.id

    try:

        planer.save_events()

    except AOMStorageError:

        event_data.pop(
            "location_message_id",
            None
        )

        try:

            await message.delete()

        except discord.HTTPException:

            logger.exception(
                "Nicht gespeicherte Standortnachricht "
                "konnte nicht entfernt werden."
            )

        raise

    return message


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


def register_location_views(planer):

    for event_id, event_data in planer.events.items():

        if (
            event_data.get("channel_id")
            not in planer.channel_ids
        ):

            continue

        message_id = event_data.get(
            "location_message_id"
        )

        if (
            message_id
            and event_data.get("location_pending")
            and not event_data.get("location_url")
        ):

            try:

                planer.bot.add_view(
                    AOMLocationEditView(
                        planer,
                        event_id
                    ),
                    message_id=message_id
                )

            except (
                ValueError,
                TypeError,
                KeyError
            ):

                logger.exception(
                    "Standortbutton konnte nicht "
                    "registriert werden | Event: %s",
                    event_id
                )


async def restore_location_message(
    planer,
    event_data
):

    if event_data.get("location_url"):

        await delete_location_message(
            planer,
            event_data
        )

        return

    if event_data.get("location_pending"):

        await create_location_message(
            planer,
            event_data
        )
