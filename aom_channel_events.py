
import logging

import discord
from discord.ext import commands

from aom_permissions import STARTING_POINT_ID, LEGACY_CHANNEL_IDS
from aom_restore import remove_missing_event
from aom_threads import is_managed_event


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

        # Eigene Nachrichten des AOM-Bots bleiben erhalten.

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

        # Der Event-Lock verhindert doppelte Bereinigungen
        # bei einer gleichzeitigen Löschung durch den Bot.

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

                # Vorhandene Bereinigungsfunktion verwenden.
                #
                # - Standortabfrage schließen
                # - Veranstaltung aus JSON entfernen
                # - Abstimmungen und Vorschläge entfernen
                # - Offene Löschanfragen ungültig machen

                await remove_missing_event(
                    planer,
                    event_id,
                    event_data
                )


# ============================================================
# EXTENSION LADEN
# ============================================================

async def setup(bot):

    await bot.add_cog(
        AOMChannelEvents(bot)
    )
