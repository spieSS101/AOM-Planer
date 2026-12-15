import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands

from aom_permissions import (
    STARTING_POINT_ID,
    LEGACY_CHANNEL_IDS,
    can_join_planning_thread
)

from aom_restore import (
    remove_missing_event,
    cleanup_missing_event
)

from aom_threads import (
    is_managed_event,
    get_event_chat,
    get_event_thread,
    sync_planning_thread_members
)

from aom_cleanup import get_expiration_date


logger = logging.getLogger(__name__)


class AOMChannelEvents(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    # ========================================================
    # NACHRICHTEN IM STARTING POINT AUTOMATISCH LÖSCHEN
    # ========================================================

    @commands.Cog.listener()
    async def on_message(self, message):

        if message.guild is None:
            return

        if message.channel.id != STARTING_POINT_ID:
            return

        if self.bot.user is None:
            return

        if message.author.id == self.bot.user.id:
            return

        try:
            await message.delete()

        except discord.NotFound:
            pass

        except discord.HTTPException:
            logger.exception(
                "Nachricht im Starting Point konnte nicht "
                "gelöscht werden | Nachricht: %s",
                message.id
            )

    # ========================================================
    # MANUELL GELÖSCHTE VERANSTALTUNGS-TCS ERKENNEN
    # ========================================================

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):

        if not isinstance(channel, discord.TextChannel):
            return

        if channel.id in LEGACY_CHANNEL_IDS:
            return

        planer = self.bot.get_cog("AOMPlaner")

        if planer is None:
            return

        async with planer.event_lock:

            for event_id, event_data in list(
                planer.events.items()
            ):

                if not is_managed_event(event_data):
                    continue

                if event_data.get("guild_id") != channel.guild.id:
                    continue

                if event_data.get("chat_channel_id") != channel.id:
                    continue

                await remove_missing_event(
                    planer,
                    event_id,
                    event_data
                )

    # ========================================================
    # MANUELL GELÖSCHTEN PLANUNGSTHREAD BEREINIGEN
    # ========================================================

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload):

        planer = self.bot.get_cog("AOMPlaner")

        if planer is None:
            return

        async with planer.event_lock:

            for event_id, event_data in list(
                planer.events.items()
            ):

                if (
                    not is_managed_event(event_data)
                    or event_data.get("status") != "active"
                    or event_data.get("guild_id") != payload.guild_id
                    or event_data.get("thread_id") != payload.thread_id
                    or event_data.get("channel_id") != payload.thread_id
                    or event_data.get("chat_channel_id") != payload.parent_id
                ):
                    continue

                try:

                    await cleanup_missing_event(
                        planer,
                        event_id,
                        event_data
                    )

                except Exception:

                    logger.exception(
                        "Gelöschter Planungsthread konnte nicht "
                        "bereinigt werden | Event: %s",
                        event_id
                    )

                break

    # ========================================================
    # NACHTRÄGLICHE MITGLIEDERAUFNAHME
    # ========================================================

    def active_events(self, planer, guild_id, channel_id=None):

        now = datetime.now(timezone.utc)

        for event_id, event_data in list(planer.events.items()):

            if (
                not is_managed_event(event_data)
                or event_data.get("status") != "active"
                or event_data.get("guild_id") != guild_id
                or not event_data.get("thread_id")
                or not event_data.get("message_id")
                or event_data.get("channel_id") != event_data.get("thread_id")
                or (
                    channel_id is not None
                    and event_data.get("chat_channel_id") != channel_id
                )
            ):
                continue

            try:

                if get_expiration_date(event_data) > now:
                    yield event_data

            except (ValueError, TypeError, KeyError):

                logger.exception(
                    "Ungültige AOM-Veranstaltung | Event: %s",
                    event_id
                )

    async def add_members(
        self,
        planer,
        event_data,
        channel,
        members
    ):

        if not members:
            return

        thread = await get_event_thread(
            planer,
            event_data
        )

        if thread is None:
            return

        await sync_planning_thread_members(
            planer,
            channel,
            thread,
            event_data,
            members=members
        )

    async def sync_member_change(self, member, before=None):

        if member.bot:
            return

        planer = self.bot.get_cog("AOMPlaner")

        if planer is None or self.bot.user is None:
            return

        async with planer.event_lock:

            for event_data in self.active_events(
                planer,
                member.guild.id
            ):

                try:

                    channel = await get_event_chat(
                        planer,
                        event_data
                    )

                    if channel is None:
                        continue

                    if not can_join_planning_thread(
                        member,
                        event_data,
                        channel
                    ):
                        continue

                    if (
                        before is not None
                        and can_join_planning_thread(
                            before,
                            event_data,
                            channel
                        )
                    ):
                        continue

                    await self.add_members(
                        planer,
                        event_data,
                        channel,
                        [member]
                    )

                except (
                    discord.HTTPException,
                    discord.ClientException,
                    ValueError,
                    TypeError,
                    KeyError
                ):

                    logger.exception(
                        "AOM-Rollenabgleich fehlgeschlagen | Event: %s",
                        event_data.get("event_id")
                    )

    @commands.Cog.listener()
    async def on_member_update(self, before, after):

        if {role.id for role in before.roles} == {
            role.id for role in after.roles
        }:
            return

        await self.sync_member_change(after, before)

    @commands.Cog.listener()
    async def on_member_join(self, member):

        await self.sync_member_change(member)

    # ========================================================
    # GEÄNDERTE KANALBERECHTIGUNGEN
    # ========================================================

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):

        if (
            not isinstance(before, discord.TextChannel)
            or not isinstance(after, discord.TextChannel)
        ):
            return

        if (
            after.id in LEGACY_CHANNEL_IDS
            or before.overwrites == after.overwrites
        ):
            return

        planer = self.bot.get_cog("AOMPlaner")

        if planer is None or self.bot.user is None:
            return

        async with planer.event_lock:

            for event_data in self.active_events(
                planer,
                after.guild.id,
                after.id
            ):

                try:

                    channel = await get_event_chat(
                        planer,
                        event_data
                    )

                    if channel is None:
                        continue

                    members = []

                    async for member in channel.guild.fetch_members(
                        limit=None
                    ):

                        if (
                            can_join_planning_thread(
                                member,
                                event_data,
                                channel
                            )
                            and not can_join_planning_thread(
                                member,
                                event_data,
                                before
                            )
                        ):
                            members.append(member)

                    await self.add_members(
                        planer,
                        event_data,
                        channel,
                        members
                    )

                except (
                    discord.HTTPException,
                    discord.ClientException,
                    ValueError,
                    TypeError,
                    KeyError
                ):

                    logger.exception(
                        "AOM-Kanalabgleich fehlgeschlagen | Event: %s",
                        event_data.get("event_id")
                    )


# ============================================================
# EXTENSION LADEN
# ============================================================

async def setup(bot):

    await bot.add_cog(
        AOMChannelEvents(bot)
    )
