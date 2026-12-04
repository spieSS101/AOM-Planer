
import os
import logging

import discord
from discord.ext import commands
from dotenv import load_dotenv


load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN fehlt in der .env-Datei.")


class AOMBot(commands.Bot):

    async def setup_hook(self):
        await self.load_extension("aom_planer")
        await self.load_extension("aom_channel_events")
        await self.load_extension("aom_location_prompt")


intents = discord.Intents.default()

intents.members = True

bot = AOMBot(
    command_prefix="!",
    intents=intents
)


@bot.event
async def on_ready():
    print(f"AOM-Planer verbunden als {bot.user}")


if __name__ == "__main__":
    bot.run(TOKEN)
