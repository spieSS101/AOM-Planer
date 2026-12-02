import asyncio
import logging

import discord

from aom_embeds import format_date, create_event_embed


logger = logging.getLogger(__name__)


class AOMDateSelect(discord.ui.Select):

    def __init__(self, event_data, user_id):

        date_votes = event_data.get("date_votes", {})

        options = [
            discord.SelectOption(
                label=format_date(date),
                value=date,
                default=user_id in date_votes.get(date, [])
            )
            for date in event_data["dates"]
        ]

        super().__init__(
            placeholder="Wähle deine verfügbaren Termine",
            min_values=0,
            max_values=len(options),
            options=options
        )

    async def callback(self, interaction):
        self.view.selected_dates = list(self.values)

        await interaction.response.defer()


class AOMDateVoteView(discord.ui.View):

    def __init__(self, planer, event_data, user_id):
        super().__init__(timeout=600)

        self.planer = planer
        self.event_id = event_data["event_id"]
        self.user_id = user_id

        self.selected_dates = [
            date
            for date in event_data["dates"]
            if user_id in event_data.get(
                "date_votes", {}
            ).get(date, [])
        ]

        self.add_item(
            AOMDateSelect(event_data, user_id)
        )

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "Diese Abstimmung gehört einem anderen Nutzer.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Abstimmung speichern",
        emoji="✅",
        style=discord.ButtonStyle.success,
        row=1
    )
    async def save_votes(self, interaction, button):
        await self.save_selection(
            interaction,
            self.selected_dates
        )

    @discord.ui.button(
        label="Stimmen zurückziehen",
        style=discord.ButtonStyle.secondary,
        row=1
    )
    async def reset_votes(self, interaction, button):
        await self.save_selection(interaction, [])

    async def save_selection(self, interaction, selected_dates):

        await interaction.response.defer()

        async with self.planer.event_lock:

            if self.is_finished():
                await interaction.followup.send(
                    "Diese Abstimmung wurde bereits abgeschlossen.",
                    ephemeral=True
                )
                return

            event_data = self.planer.events.get(
                self.event_id
            )

            if event_data is None:
                await interaction.edit_original_response(
                    content="Diese Veranstaltung existiert nicht mehr.",
                    view=None
                )
                self.stop()
                return

            if interaction.channel_id != event_data["channel_id"]:
                await interaction.followup.send(
                    "Diese Abstimmung gehört zu einem anderen Kanal.",
                    ephemeral=True
                )
                return

            date_votes = event_data.setdefault(
                "date_votes", {}
            )

            previous_votes = {
                date: list(voters)
                for date, voters in date_votes.items()
            }

            selected_dates = set(selected_dates)

            for date in event_data["dates"]:

                voters = date_votes.setdefault(date, [])

                voters[:] = [
                    voter
                    for voter in voters
                    if voter != self.user_id
                ]

                if date in selected_dates:
                    voters.append(self.user_id)

            try:
                channel = self.planer.bot.get_channel(
                    event_data["channel_id"]
                )

                if channel is None:
                    channel = await self.planer.bot.fetch_channel(
                        event_data["channel_id"]
                    )

                message = await channel.fetch_message(
                    event_data["message_id"]
                )

                await message.edit(
                    embed=create_event_embed(event_data),
                    allowed_mentions=discord.AllowedMentions.none()
                )

            except discord.HTTPException:
                event_data["date_votes"] = previous_votes

                logger.exception(
                    "Terminabstimmung konnte nicht aktualisiert werden."
                )

                await interaction.followup.send(
                    "Deine Abstimmung konnte nicht gespeichert "
                    "werden. Bitte versuche es erneut.",
                    ephemeral=True
                )
                return

            self.stop()

            if selected_dates:
                confirmation = (
                    "✅ Deine Abstimmung wurde gespeichert.\n\n"
                    "**Deine ausgewählten Termine:**\n"
                )

                confirmation += "\n".join(
                    f"• {format_date(date)}"
                    for date in event_data["dates"]
                    if date in selected_dates
                )

            else:
                confirmation = (
                    "Deine Stimmen wurden vollständig zurückgezogen."
                )

            await interaction.edit_original_response(
                content=confirmation,
                view=None
            )


async def open_date_vote(planer, interaction, event_id):

    event_data = planer.events.get(event_id)

    if event_data is None:
        await interaction.response.send_message(
            "Diese Veranstaltung existiert nicht mehr.",
            ephemeral=True
        )
        return

    if interaction.channel_id != event_data["channel_id"]:
        await interaction.response.send_message(
            "Diese Abstimmung gehört zu einem anderen Kanal.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        f"**📅 Terminabstimmung – {event_data['name']}**\n\n"
        "Wähle alle Termine aus, an denen du teilnehmen kannst.",
        view=AOMDateVoteView(
            planer,
            event_data,
            interaction.user.id
        ),
        ephemeral=True
    )
