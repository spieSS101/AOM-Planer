
import logging
import uuid

from datetime import datetime, timezone

import discord

from aom_permissions import (
    can_request_event_deletion,
    can_decide_delete_request
)

from aom_embeds import get_interaction_event

from aom_threads import (
    is_managed_event,
    get_event_chat
)

from aom_storage import AOMStorageError


logger = logging.getLogger(__name__)


# ============================================================
# DARSTELLUNG DER LÖSCHANFRAGE
# ============================================================

def create_request_embed(
    event_data,
    request,
    status="pending"
):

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

    channel_id = (
        event_data.get("chat_channel_id")
        or event_data["channel_id"]
    )

    embed.add_field(
        name="Kanal",
        value=f"<#{channel_id}>",
        inline=False
    )

    if request.get("decided_by"):

        embed.add_field(
            name="Entschieden von",
            value=f'<@{request["decided_by"]}>',
            inline=False
        )

    return embed


# ============================================================
# LINK ZUR PLANUNGSÜBERSICHT
# ============================================================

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
            style=discord.ButtonStyle.link,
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


# ============================================================
# GENEHMIGUNGSBERECHTIGTE EMPFÄNGER ERMITTELN
# ============================================================

async def collect_request_recipients(
    guild,
    event_data,
    channel=None
):

    recipients = set()

    async for member in guild.fetch_members(
        limit=None
    ):

        if member.bot:

            continue

        # Ersteller oder Spieß.
        #
        # Bei neuen Veranstaltungen wird dabei
        # zusätzlich der Personenkreis geprüft.

        if not can_decide_delete_request(
            member,
            event_data
        ):

            continue

        if (
            channel is not None
            and not channel.permissions_for(
                member
            ).view_channel
        ):

            continue

        recipients.add(member.id)

    return sorted(recipients)


# ============================================================
# VERANSTALTUNGSSTATUS PRÜFEN
# ============================================================

def is_valid_request_event(
    planer,
    event_data
):

    if event_data is None:

        return False

    if event_data.get("channel_id") not in planer.channel_ids:

        return False

    if not event_data.get("message_id"):

        return False

    if is_managed_event(event_data):

        if event_data.get("status") != "active":

            return False

        if (
            event_data.get("channel_id")
            != event_data.get("thread_id")
        ):

            return False

    return True


# ============================================================
# URSPRÜNGLICHE DIREKTNACHRICHT VALIDIEREN
# ============================================================

def is_valid_request_interaction(
    planer,
    interaction,
    request
):

    if interaction.guild is not None:

        return False

    message = interaction.message

    if (
        message is None
        or planer.bot.user is None
        or message.author.id != planer.bot.user.id
    ):

        return False

    if interaction.user.id not in request.get(
        "recipient_ids", []
    ):

        return False

    return any(
        reference["user_id"] == interaction.user.id
        and reference["message_id"] == message.id
        and reference["channel_id"] == interaction.channel_id
        for reference in request.get("messages", [])
    )


# ============================================================
# PRIVATE FEHLERMELDUNG
# ============================================================

async def send_private_error(
    interaction,
    content
):

    try:

        if interaction.response.is_done():

            await interaction.followup.send(
                content,
                ephemeral=True,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

        else:

            await interaction.response.send_message(
                content,
                ephemeral=True,
                allowed_mentions=(
                    discord.AllowedMentions.none()
                )
            )

    except discord.HTTPException:

        logger.warning(
            "Private Löschfehlermeldung konnte "
            "nicht zugestellt werden."
        )


# ============================================================
# LÖSCHANFRAGE ERSTELLEN
# ============================================================

async def create_delete_request(
    planer,
    interaction,
    event_id
):

    if not interaction.response.is_done():

        await interaction.response.defer(
            thinking=False
        )

    async with planer.event_lock:

        event_data = get_interaction_event(
            planer,
            interaction,
            event_id,
            require_event_message=False
        )

        if not is_valid_request_event(
            planer,
            event_data
        ):

            await send_private_error(
                interaction,
                "Diese Veranstaltung ist nicht mehr verfügbar."
            )

            return False

        if not can_request_event_deletion(
            interaction.user,
            event_data
        ):

            await send_private_error(
                interaction,
                "Du darfst keine Löschanfrage stellen."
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

            await send_private_error(
                interaction,
                "Für diese Veranstaltung existiert "
                "bereits eine offene Löschanfrage."
            )

            return False

        # ====================================================
        # SERVER UND PERSONENKREIS ÜBERPRÜFEN
        # ====================================================

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

            requester = await get_request_member(
                guild,
                interaction.user.id
            )

            if (
                requester is None
                or not can_request_event_deletion(
                    requester,
                    event_data
                )
            ):

                await send_private_error(
                    interaction,
                    "Du darfst keine Löschanfrage mehr stellen."
                )

                return False

            channel = None

            if is_managed_event(event_data):

                channel = await get_event_chat(
                    planer,
                    event_data
                )

                if channel is None:

                    raise ValueError(
                        "Der Veranstaltungskanal existiert nicht mehr."
                    )

                if not channel.permissions_for(
                    requester
                ).view_channel:

                    raise ValueError(
                        "Kein Zugriff auf die Veranstaltung."
                    )

            recipients = await collect_request_recipients(
                guild,
                event_data,
                channel
            )

        except (
            discord.HTTPException,
            discord.ClientException,
            ValueError,
            TypeError,
            KeyError
        ):

            logger.exception(
                "Empfänger der Löschanfrage konnten "
                "nicht ermittelt werden."
            )

            await send_private_error(
                interaction,
                "Die Empfänger der Löschanfrage "
                "konnten nicht ermittelt werden."
            )

            return False

        if not recipients:

            await send_private_error(
                interaction,
                "Es sind keine genehmigungsberechtigten "
                "Empfänger verfügbar."
            )

            return False

        # ====================================================
        # LÖSCHANFRAGE VORBEREITEN
        # ====================================================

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

            await send_private_error(
                interaction,
                "Die Löschanfrage konnte nicht gespeichert werden."
            )

            return False

        # ====================================================
        # LÖSCHANFRAGEN PER DM VERSENDEN
        # ====================================================

        failed = 0

        for user_id in recipients:

            try:

                # Berechtigung vor dem Versand
                # erneut überprüfen.

                member = await get_request_member(
                    guild,
                    user_id
                )

                if (
                    member is None
                    or member.bot
                    or not can_decide_delete_request(
                        member,
                        event_data
                    )
                ):

                    failed += 1

                    continue

                if (
                    channel is not None
                    and not channel.permissions_for(
                        member
                    ).view_channel
                ):

                    failed += 1

                    continue

                view = AOMDeleteRequestView(
                    planer,
                    event_id,
                    event_data,
                    request["request_id"]
                )

                message = await member.send(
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

                # Jede erfolgreich versendete
                # Direktnachricht dauerhaft speichern.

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

        # ====================================================
        # KEINE ERFOLGREICHE ZUSTELLUNG
        # ====================================================

        if not request["messages"]:

            if existing_request is None:

                event_data.pop(
                    "delete_request",
                    None
                )

            else:

                event_data["delete_request"] = (
                    existing_request
                )

            try:

                planer.save_events()

            except AOMStorageError:

                event_data["delete_request"] = request

                logger.exception(
                    "Fehlgeschlagene Löschanfrage konnte "
                    "nicht aus dem Speicher entfernt werden."
                )

            await send_private_error(
                interaction,
                "Die Löschanfrage konnte niemandem "
                "zugestellt werden."
            )

            return False

        logger.info(
            "Löschanfrage erstellt | "
            "Event: %s | Antragsteller: %s | "
            "Personenkreis: %s | Zugestellt: %s | "
            "Fehlgeschlagen: %s",
            event_id,
            interaction.user.id,
            event_data.get(
                "audience_role_id",
                "legacy"
            ),
            len(request["messages"]),
            failed
        )

    # Nur bei Zustellungsproblemen wird eine
    # zusätzliche private Meldung angezeigt.

    if failed:

        await send_private_error(
            interaction,
            "Die Löschanfrage konnte nicht allen "
            "berechtigten Empfängern zugestellt werden."
        )

    return True


# ============================================================
# DIREKTNACHRICHTEN AKTUALISIEREN
# ============================================================

async def update_request_messages(
    planer,
    event_data,
    request,
    status
):

    guild = None

    if is_managed_event(event_data):

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

        except ValueError:

            logger.warning(
                "Server für Löschanfrage nicht verfügbar."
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

            if not isinstance(
                channel,
                discord.DMChannel
            ):

                continue

            if (
                channel.recipient is None
                or channel.recipient.id != reference["user_id"]
            ):

                continue

            message = await channel.fetch_message(
                reference["message_id"]
            )

            if (
                planer.bot.user is None
                or message.author.id
                != planer.bot.user.id
            ):

                continue

            expected_ids = {
                f'aom:delete:approve:{request["request_id"]}',
                f'aom:delete:reject:{request["request_id"]}'
            }

            component_ids = {
                getattr(component, "custom_id", None)
                for row in message.components
                for component in getattr(row, "children", [])
            }

            if not expected_ids.intersection(
                component_ids
            ):

                continue

            permitted = True

            if is_managed_event(event_data):

                permitted = False

                if guild is not None:

                    try:

                        member = await get_request_member(
                            guild,
                            reference["user_id"]
                        )

                        permitted = (
                            member is not None
                            and can_decide_delete_request(
                                member,
                                event_data
                            )
                        )

                    except discord.HTTPException:

                        logger.warning(
                            "Empfängerberechtigung konnte "
                            "nicht erneut geprüft werden."
                        )

            if permitted:

                embed = create_request_embed(
                    event_data,
                    request,
                    status
                )

            else:

                # Keine aktualisierten Veranstaltungsdaten
                # an inzwischen unberechtigte Nutzer senden.

                embed = discord.Embed(
                    title="Löschanfrage nicht mehr verfügbar",
                    color=discord.Color.dark_grey()
                )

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

    await interaction.response.defer(
        thinking=False
    )

    async with planer.event_lock:

        event_data = planer.events.get(event_id)

        if not is_valid_request_event(
            planer,
            event_data
        ):

            await send_private_error(
                interaction,
                "Diese Veranstaltung ist nicht mehr verfügbar."
            )

            return

        request = event_data.get(
            "delete_request"
        )

        if (
            request is None
            or request.get("request_id") != request_id
            or request.get("status") != "pending"
        ):

            await send_private_error(
                interaction,
                "Diese Löschanfrage ist nicht mehr offen."
            )

            return

        # ====================================================
        # DIREKTNACHRICHT ÜBERPRÜFEN
        # ====================================================

        if not is_valid_request_interaction(
            planer,
            interaction,
            request
        ):

            await send_private_error(
                interaction,
                "Diese Löschanfrage ist nicht für dich bestimmt."
            )

            return

        # ====================================================
        # AKTUELLE GENEHMIGUNGSRECHTE ÜBERPRÜFEN
        # ====================================================

        try:

            guild = await get_request_guild(
                planer,
                event_data
            )

            member = await get_request_member(
                guild,
                interaction.user.id
            )

            if (
                member is None
                or not can_decide_delete_request(
                    member,
                    event_data
                )
            ):

                await send_private_error(
                    interaction,
                    "Du darfst diese Löschanfrage "
                    "nicht entscheiden."
                )

                return

            if is_managed_event(event_data):

                channel = await get_event_chat(
                    planer,
                    event_data
                )

                if channel is None:

                    raise ValueError(
                        "Veranstaltungskanal nicht verfügbar."
                    )

                if not channel.permissions_for(
                    member
                ).view_channel:

                    await send_private_error(
                        interaction,
                        "Du besitzt keinen Zugriff mehr "
                        "auf diese Veranstaltung."
                    )

                    return

        except (
            discord.HTTPException,
            discord.ClientException,
            ValueError,
            TypeError,
            KeyError
        ):

            await send_private_error(
                interaction,
                "Deine Berechtigungen konnten "
                "nicht überprüft werden."
            )

            return

        # ====================================================
        # ENTSCHEIDUNG DAUERHAFT SPEICHERN
        # ====================================================

        request["status"] = (
            "processing"
            if approve
            else "rejected"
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

            request.pop(
                "decided_at",
                None
            )

            await send_private_error(
                interaction,
                "Die Entscheidung konnte nicht "
                "gespeichert werden."
            )

            return

        # ====================================================
        # LÖSCHANFRAGE ABGELEHNT
        # ====================================================

        if not approve:

            await update_request_messages(
                planer,
                event_data,
                request,
                "rejected"
            )

            logger.info(
                "Löschanfrage abgelehnt | "
                "Event: %s | Nutzer: %s",
                event_id,
                interaction.user.id
            )

            return

    # ========================================================
    # GENEHMIGTE VERANSTALTUNG LÖSCHEN
    # ========================================================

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

        current_event = planer.events.get(
            event_id
        )

        # ====================================================
        # LÖSCHUNG ERFOLGREICH
        # ====================================================

        if success:

            request["status"] = "approved"

            await update_request_messages(
                planer,
                event_data,
                request,
                "approved"
            )

            logger.info(
                "Löschanfrage genehmigt und ausgeführt | "
                "Event: %s | Nutzer: %s",
                event_id,
                interaction.user.id
            )

        # ====================================================
        # LÖSCHUNG FEHLGESCHLAGEN
        # ====================================================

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

                current_request.pop(
                    "decided_at",
                    None
                )

                try:

                    planer.save_events()

                except AOMStorageError:

                    logger.exception(
                        "Löschanfrage konnte nicht "
                        "zurückgesetzt werden."
                    )

            await send_private_error(
                interaction,
                "Die Löschung konnte nicht abgeschlossen "
                "werden. Bitte überprüfe die Veranstaltung."
            )

        # ====================================================
        # VERANSTALTUNG EXISTIERT NICHT MEHR
        # ====================================================

        else:

            await update_request_messages(
                planer,
                event_data,
                request,
                "expired"
            )


# ============================================================
# LÖSCHANFRAGEN NACH BOT-NEUSTART REGISTRIEREN
# ============================================================

def register_delete_request_views(planer):

    changed = False

    registered = 0

    for event_id, event_data in planer.events.items():

        if not is_valid_request_event(
            planer,
            event_data
        ):

            continue

        request = event_data.get(
            "delete_request"
        )

        if not request:

            continue

        # Eine beim Neustart unterbrochene
        # Löschanfrage erneut freigeben.

        if request.get("status") == "processing":

            request["status"] = "pending"

            request["decided_by"] = None

            request.pop(
                "decided_at",
                None
            )

            changed = True

        if request.get("status") != "pending":

            continue

        if not request.get("messages"):

            event_data.pop(
                "delete_request",
                None
            )

            changed = True

            continue

        # Kompatibilität mit älteren Datensätzen.

        if not request.get("recipient_ids"):

            request["recipient_ids"] = sorted({
                reference["user_id"]
                for reference in request["messages"]
            })

            changed = True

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

                registered += 1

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

    logger.info(
        "Persistente Löschanfragen registriert: %s",
        registered
    )


# ============================================================
# OFFENE LÖSCHANFRAGEN UNGÜLTIG MACHEN
# ============================================================

async def expire_delete_request(
    planer,
    event_data
):

    request = event_data.get(
        "delete_request"
    )

    if not request:

        return

    if request.get("status") not in (
        "pending",
        "processing"
    ):

        return

    request["status"] = "expired"

    await update_request_messages(
        planer,
        event_data,
        request,
        "expired"
    )

