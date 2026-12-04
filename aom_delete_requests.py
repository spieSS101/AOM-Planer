
import logging
import uuid

from datetime import datetime, timezone

import discord

from aom_permissions import (
    SPIESS_ROLE_ID,
    can_request_event_deletion,
    can_decide_delete_request
)

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


# ============================================================
# DARSTELLUNG DER LÖSCHANFRAGE
# ============================================================

def create_request_embed(event_data, request, status="pending"):

    colors = {
        "pending": discord.Color.orange(),
        "approved": discord.Color.green(),
        "rejected": discord.Color.red(),
        "expired": discord.Color.dark_grey()
    }

    titles = {
        "pending": "🗑️ Löschanfrage",
        "approved": "✓ Löschung genehmigt",
        "rejected": "✕ Löschung abgelehnt",
        "expired": "Löschanfrage nicht mehr gültig"
    }

    embed = discord.Embed(
        title=titles[status],
        color=colors[status]
    )

    embed.add_field(
        name="Veranstaltung",
        value=discord.utils.escape_markdown(
            event_data["name"]
        ),
        inline=False
    )

    embed.add_field(
        name="Beantragt von",
        value=f'<@{request["requester_id"]}>',
        inline=False
    )

    embed.add_field(
        name="Kanal",
        value=f'<#{event_data["channel_id"]}>',
        inline=False
    )

    if request.get("decided_by"):

        embed.add_field(
            name="Entschieden von",
            value=f'<@{request["decided_by"]}>',
            inline=False
        )

    return embed


def get_event_url(event_data):

    return (
        "https://discord.com/channels/"
        f'{event_data["guild_id"]}/'
        f'{event_data["channel_id"]}/'
        f'{event_data["message_id"]}'
    )


# ============================================================
# PERSISTENTE GENEHMIGUNGSBUTTONS
# ============================================================

class AOMDeleteRequestView(discord.ui.View):

    def __init__(
        self,
        planer,
        event_id,
        event_data,
        request_id
    ):

        super().__init__(timeout=None)

        self.planer = planer
        self.event_id = event_id
        self.request_id = request_id

        approve = discord.ui.Button(
            label="Genehmigen",
            emoji="✓",
            style=discord.ButtonStyle.success,
            custom_id=f"aom:delete:approve:{request_id}"
        )

        reject = discord.ui.Button(
            label="Ablehnen",
            emoji="✕",
            style=discord.ButtonStyle.danger,
            custom_id=f"aom:delete:reject:{request_id}"
        )

        open_event = discord.ui.Button(
            label="Veranstaltung öffnen",
            url=get_event_url(event_data)
        )

        approve.callback = self.approve_request
        reject.callback = self.reject_request

        self.add_item(approve)
        self.add_item(reject)
        self.add_item(open_event)

    async def approve_request(self, interaction):

        await decide_delete_request(
            self.planer,
            interaction,
            self.event_id,
            self.request_id,
            approve=True
        )

    async def reject_request(self, interaction):

        await decide_delete_request(
            self.planer,
            interaction,
            self.event_id,
            self.request_id,
            approve=False
        )


# ============================================================
# SERVER UND MITGLIEDER ERMITTELN
# ============================================================

async def get_request_guild(planer, event_data):

    guild_id = event_data.get("guild_id")

    if guild_id is None:

        raise ValueError(
            "Der Discord-Server konnte nicht ermittelt werden."
        )

    guild = planer.bot.get_guild(guild_id)

    if guild is None:

        raise ValueError(
            "Der Discord-Server ist nicht verfügbar."
        )

    return guild


async def get_request_member(guild, user_id):

    try:

        return await guild.fetch_member(user_id)

    except discord.NotFound:

        return None


async def collect_request_recipients(guild, event_data):

    recipients = set()

    creator = await get_request_member(
        guild,
        event_data["creator_id"]
    )

    if creator is not None and not creator.bot:

        recipients.add(creator.id)

    async for member in guild.fetch_members(limit=None):

        if member.bot:

            continue

        if any(
            role.id == SPIESS_ROLE_ID
            for role in member.roles
        ):

            recipients.add(member.id)

    return sorted(recipients)


# ============================================================
# LÖSCHANFRAGE ERSTELLEN UND VERSENDEN
# ============================================================

async def create_delete_request(
    planer,
    interaction,
    event_id
):

    if not interaction.response.is_done():

        await interaction.response.defer(
            ephemeral=True,
            thinking=True
        )

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if (
            event_data is None
            or interaction.channel_id
            != event_data["channel_id"]
            or event_data["channel_id"]
            not in planer.channel_ids
        ):

            await interaction.edit_original_response(
                content="Diese Veranstaltung existiert nicht mehr."
            )

            return False

        if not can_request_event_deletion(
            interaction.user,
            event_data
        ):

            await interaction.edit_original_response(
                content="Du darfst keine Löschanfrage stellen."
            )

            return False

        existing_request = event_data.get(
            "delete_request"
        )

        if (
            existing_request
            and existing_request.get("status")
            in ("pending", "processing")
        ):

            await interaction.edit_original_response(
                content=(
                    "Für diese Veranstaltung existiert "
                    "bereits eine offene Löschanfrage."
                )
            )

            return False

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

            recipients = await collect_request_recipients(
                guild,
                event_data
            )

        except (
            discord.HTTPException,
            ValueError
        ):

            logger.exception(
                "Empfänger der Löschanfrage konnten "
                "nicht ermittelt werden."
            )

            await interaction.edit_original_response(
                content=(
                    "Die Empfänger der Löschanfrage "
                    "konnten nicht ermittelt werden."
                )
            )

            return False

        if not recipients:

            await interaction.edit_original_response(
                content=(
                    "Es sind keine berechtigten "
                    "Empfänger verfügbar."
                )
            )

            return False

        request = {
            "request_id": uuid.uuid4().hex,
            "requester_id": interaction.user.id,
            "created_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "status": "pending",
            "decided_by": None,
            "recipient_ids": recipients,
            "messages": []
        }

        event_data["delete_request"] = request

        try:

            planer.save_events()

        except AOMStorageError:

            if existing_request is None:

                event_data.pop(
                    "delete_request",
                    None
                )

            else:

                event_data["delete_request"] = (
                    existing_request
                )

            await interaction.edit_original_response(
                content=(
                    "Die Löschanfrage konnte nicht "
                    "gespeichert werden."
                )
            )

            return False

        failed = 0

        for user_id in recipients:

            try:

                user = planer.bot.get_user(user_id)

                if user is None:

                    user = await planer.bot.fetch_user(
                        user_id
                    )

                view = AOMDeleteRequestView(
                    planer,
                    event_id,
                    event_data,
                    request["request_id"]
                )

                message = await user.send(
                    embed=create_request_embed(
                        event_data,
                        request
                    ),
                    view=view,
                    allowed_mentions=(
                        discord.AllowedMentions.none()
                    )
                )

                request["messages"].append({
                    "user_id": user_id,
                    "channel_id": message.channel.id,
                    "message_id": message.id
                })

                try:

                    planer.save_events()

                except AOMStorageError:

                    request["messages"].pop()

                    try:

                        await message.delete()

                    except discord.HTTPException:

                        logger.exception(
                            "Ungespeicherte Löschanfrage "
                            "konnte nicht entfernt werden."
                        )

                    failed += 1

            except discord.HTTPException:

                failed += 1

                logger.warning(
                    "Löschanfrage konnte nicht zugestellt "
                    "werden | Nutzer: %s",
                    user_id
                )

        if not request["messages"]:

            event_data.pop(
                "delete_request",
                None
            )

            try:

                planer.save_events()

            except AOMStorageError:

                event_data["delete_request"] = request

                logger.exception(
                    "Fehlgeschlagene Löschanfrage konnte "
                    "nicht aus dem Speicher entfernt werden."
                )

            await interaction.edit_original_response(
                content=(
                    "Die Löschanfrage konnte niemandem "
                    "zugestellt werden."
                )
            )

            return False

        logger.info(
            "Löschanfrage erstellt | Event: %s "
            "| Antragsteller: %s | Zugestellt: %s "
            "| Fehlgeschlagen: %s",
            event_id,
            interaction.user.id,
            len(request["messages"]),
            failed
        )

    if failed:

        await interaction.edit_original_response(
            content=(
                "Die Löschanfrage konnte nicht allen "
                "Empfängern zugestellt werden."
            )
        )

    else:

        try:

            await interaction.delete_original_response()

        except discord.HTTPException:

            pass

    return True


# ============================================================
# ALLE DIREKTNACHRICHTEN AKTUALISIEREN
# ============================================================

async def update_request_messages(
    planer,
    event_data,
    request,
    status
):

    embed = create_request_embed(
        event_data,
        request,
        status
    )

    for reference in request.get("messages", []):

        try:

            channel = planer.bot.get_channel(
                reference["channel_id"]
            )

            if channel is None:

                channel = await planer.bot.fetch_channel(
                    reference["channel_id"]
                )

            message = await channel.fetch_message(
                reference["message_id"]
            )

            if (
                planer.bot.user is None
                or message.author.id
                != planer.bot.user.id
            ):

                continue

            await message.edit(
                embed=embed,
                view=None,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        except discord.NotFound:

            continue

        except discord.HTTPException:

            logger.warning(
                "Löschanfrage konnte nicht aktualisiert "
                "werden | Nachricht: %s",
                reference["message_id"]
            )


# ============================================================
# LÖSCHANFRAGE GENEHMIGEN ODER ABLEHNEN
# ============================================================

async def decide_delete_request(
    planer,
    interaction,
    event_id,
    request_id,
    approve
):

    await interaction.response.defer()

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if event_data is None:

            await interaction.followup.send(
                "Diese Veranstaltung existiert nicht mehr.",
                ephemeral=True
            )

            return

        request = event_data.get("delete_request")

        if (
            request is None
            or request.get("request_id") != request_id
            or request.get("status") != "pending"
        ):

            await interaction.followup.send(
                "Diese Löschanfrage ist nicht mehr offen.",
                ephemeral=True
            )

            return

        valid_message = any(
            reference["user_id"] == interaction.user.id
            and interaction.message is not None
            and reference["message_id"]
            == interaction.message.id
            and reference["channel_id"]
            == interaction.channel_id
            for reference in request.get("messages", [])
        )

        if not valid_message:

            await interaction.followup.send(
                "Diese Löschanfrage ist nicht für dich bestimmt.",
                ephemeral=True
            )

            return

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

            member = await get_request_member(
                guild,
                interaction.user.id
            )

        except (
            discord.HTTPException,
            ValueError
        ):

            await interaction.followup.send(
                "Deine Berechtigungen konnten nicht geprüft werden.",
                ephemeral=True
            )

            return

        if (
            member is None
            or not can_decide_delete_request(
                member,
                event_data
            )
        ):

            await interaction.followup.send(
                "Du darfst diese Löschanfrage nicht entscheiden.",
                ephemeral=True
            )

            return

        request["status"] = (
            "processing" if approve else "rejected"
        )

        request["decided_by"] = interaction.user.id

        request["decided_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        try:

            planer.save_events()

        except AOMStorageError:

            request["status"] = "pending"
            request["decided_by"] = None
            request.pop("decided_at", None)

            await interaction.followup.send(
                "Die Entscheidung konnte nicht gespeichert werden.",
                ephemeral=True
            )

            return

        if not approve:

            await update_request_messages(
                planer,
                event_data,
                request,
                "rejected"
            )

            logger.info(
                "Löschanfrage abgelehnt | Event: %s "
                "| Nutzer: %s",
                event_id,
                interaction.user.id
            )

            return

    # Die eigentliche Löschung erfolgt außerhalb
    # des Locks, da die Verwaltungsfunktion
    # ihren eigenen Event-Lock verwendet.

    from aom_management import delete_approved_event

    try:

        success = await delete_approved_event(
            planer,
            interaction,
            event_id,
            request_id
        )

    except Exception:

        success = False

        logger.exception(
            "Genehmigte Veranstaltung konnte "
            "nicht gelöscht werden."
        )

    async with planer.event_lock:

        current_event = planer.events.get(event_id)

        if success:

            request["status"] = "approved"

            await update_request_messages(
                planer,
                event_data,
                request,
                "approved"
            )

        elif current_event is not None:

            current_request = current_event.get(
                "delete_request"
            )

            if (
                current_request
                and current_request.get("request_id")
                == request_id
            ):

                current_request["status"] = "pending"
                current_request["decided_by"] = None
                current_request.pop("decided_at", None)

                try:

                    planer.save_events()

                except AOMStorageError:

                    logger.exception(
                        "Löschanfrage konnte nicht "
                        "zurückgesetzt werden."
                    )

            await interaction.followup.send(
                "Die Löschung konnte nicht abgeschlossen "
                "werden. Bitte versuche es erneut.",
                ephemeral=True
            )

        else:

            await update_request_messages(
                planer,
                event_data,
                request,
                "expired"
            )


# ============================================================
# OFFENE ANFRAGEN NACH BOT-NEUSTART REGISTRIEREN
# ============================================================

def register_delete_request_views(planer):

    changed = False

    for event_id, event_data in planer.events.items():

        if event_data.get("channel_id") not in planer.channel_ids:

            continue

        request = event_data.get("delete_request")

        if not request:

            continue

        if request.get("status") == "processing":

            request["status"] = "pending"
            request["decided_by"] = None
            request.pop("decided_at", None)

            changed = True

        if request.get("status") != "pending":

            continue

        if not request.get("messages"):

            event_data.pop("delete_request", None)

            changed = True

            continue

        for reference in request["messages"]:

            try:

                view = AOMDeleteRequestView(
                    planer,
                    event_id,
                    event_data,
                    request["request_id"]
                )

                planer.bot.add_view(
                    view,
                    message_id=reference["message_id"]
                )

            except (
                ValueError,
                TypeError,
                KeyError
            ):

                logger.exception(
                    "Löschanfrage konnte nicht "
                    "wiederhergestellt werden."
                )

    if changed:

        try:

            planer.save_events()

        except AOMStorageError:

            logger.exception(
                "Wiederhergestellte Löschanfragen "
                "konnten nicht gespeichert werden."
            )


# ============================================================
# OFFENE ANFRAGEN BEI ANDERWEITIGER LÖSCHUNG SCHLIESSEN
# ============================================================

async def expire_delete_request(planer, event_data):

    request = event_data.get("delete_request")

    if not request:

        return

    if request.get("status") not in (
        "pending",
        "processing"
    ):

        return

    await update_request_messages(
        planer,
        event_data,
        request,
        "expired"
    )
