import logging

import discord

from aom_permissions import STARTING_POINT_ID, get_audience_roles

logger = logging.getLogger(__name__)


def build_group_pages(roles, members):
    pages = []

    for role in roles:
        group_members = sorted(
            (
                member for member in members
                if not member.bot
                and role.id in {r.id for r in member.roles}
            ),
            key=lambda member: (
                member.display_name.casefold(),
                member.id
            )
        )

        count = len(group_members)

        name = discord.utils.escape_markdown(role.name)
        name = discord.utils.escape_mentions(name)

        heading = (
            f"**{name} · {count} "
            f"{'Mitglied' if count == 1 else 'Mitglieder'}**"
        )

        block = heading

        for member in group_members:
            line = f"\n{member.mention}"

            if len(block) + len(line) > 1800:
                pages.append(block)
                block = heading + " (Fortsetzung)"

            block += line

        if not group_members:
            block += "\nKeine Mitglieder vorhanden."

        pages.append(block)

    combined = []
    current = "**Deine Gruppen**"

    for block in pages:

        if len(current) + len(block) + 2 > 1950:
            combined.append(current)
            current = "**Deine Gruppen (Fortsetzung)**"

        current += "\n\n" + block

    combined.append(current)

    return combined


async def show_groups(planer, interaction):

    if (
        interaction.guild is None
        or interaction.channel_id != STARTING_POINT_ID
        or interaction.message is None
        or not planer.is_start_message(interaction.message)
    ):
        await interaction.response.send_message(
            "Die Gruppenübersicht ist nur im Starting Point verfügbar.",
            ephemeral=True
        )
        return

    if not planer.initialized:
        await interaction.response.send_message(
            "Der AOM Planer ist noch nicht bereit.",
            ephemeral=True
        )
        return

    await interaction.response.defer(
        ephemeral=True,
        thinking=True
    )

    try:
        members = [
            member
            async for member in interaction.guild.fetch_members(
                limit=None
            )
        ]

        requester = next(
            (
                member for member in members
                if member.id == interaction.user.id
            ),
            None
        )

        if requester is None:
            await interaction.edit_original_response(
                content=(
                    "Deine Mitgliedschaft konnte "
                    "nicht überprüft werden."
                )
            )
            return

        roles = get_audience_roles(requester)

        if not roles:
            await interaction.edit_original_response(
                content="Dir ist aktuell keine Gruppe zugeordnet."
            )
            return

        pages = build_group_pages(roles, members)

        await interaction.edit_original_response(
            content=pages[0],
            allowed_mentions=discord.AllowedMentions.none()
        )

        for page in pages[1:]:
            await interaction.followup.send(
                page,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none()
            )

    except (discord.HTTPException, discord.ClientException):

        logger.exception(
            "AOM-Gruppenübersicht konnte nicht geladen werden."
        )

        await interaction.edit_original_response(
            content=(
                "Die Gruppenübersicht konnte nicht vollständig "
                "geladen werden. Bitte versuche es erneut."
            )
        )
