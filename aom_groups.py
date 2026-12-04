import logging

import discord

from aom_permissions import STARTING_POINT_ID, AUDIENCE_ROLES


logger = logging.getLogger(__name__)


# ============================================================
# GRUPPENÜBERSICHT ERSTELLEN
# ============================================================

def build_group_pages(roles, members):

    blocks = []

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

            member_name = discord.utils.escape_markdown(
                member.display_name
            )

            member_name = discord.utils.escape_mentions(
                member_name
            )

            line = f"\n• {member_name}"

            if len(block) + len(line) > 1800:

                blocks.append(block)

                block = heading + " (Fortsetzung)"

            block += line

        if not group_members:

            block += "\nKeine Mitglieder vorhanden."

        blocks.append(block)

    if not blocks:

        return [
            "**Deine Gruppen**\n\n"
            "Dir ist aktuell keine Gruppe zugeordnet."
        ]

    pages = []
    current = "**Deine Gruppen**"

    for block in blocks:

        if len(current) + len(block) + 2 > 1900:

            pages.append(current)

            current = "**Deine Gruppen (Fortsetzung)**"

        current += "\n\n" + block

    pages.append(current)

    return pages


# ============================================================
# PRIVATE GRUPPENÜBERSICHT MIT BUTTONS
# ============================================================

class AOMGroupsView(discord.ui.View):

    def __init__(self, user_id, pages):

        super().__init__(timeout=900)

        self.user_id = user_id
        self.pages = pages
        self.page = 0

        if len(self.pages) <= 1:

            self.remove_item(self.previous_page)
            self.remove_item(self.next_page)

        self.update_buttons()

    def update_buttons(self):

        self.previous_page.disabled = self.page == 0

        self.next_page.disabled = (
            self.page >= len(self.pages) - 1
        )

    def get_content(self):

        content = self.pages[self.page]

        if len(self.pages) > 1:

            content += (
                f"\n\n-# Seite {self.page + 1} "
                f"von {len(self.pages)}"
            )

        return content

    async def interaction_check(self, interaction):

        if interaction.user.id != self.user_id:

            await interaction.response.send_message(
                "Diese Gruppenübersicht gehört nicht dir.",
                ephemeral=True
            )

            return False

        return True

    @discord.ui.button(
        label="Zurück",
        emoji="◀️",
        style=discord.ButtonStyle.secondary,
        row=0
    )
    async def previous_page(self, interaction, button):

        if self.page > 0:

            self.page -= 1

        self.update_buttons()

        await interaction.response.edit_message(
            content=self.get_content(),
            view=self,
            allowed_mentions=discord.AllowedMentions.none()
        )

    @discord.ui.button(
        label="Weiter",
        emoji="▶️",
        style=discord.ButtonStyle.secondary,
        row=0
    )
    async def next_page(self, interaction, button):

        if self.page < len(self.pages) - 1:

            self.page += 1

        self.update_buttons()

        await interaction.response.edit_message(
            content=self.get_content(),
            view=self,
            allowed_mentions=discord.AllowedMentions.none()
        )

    @discord.ui.button(
        label="Nachricht löschen",
        emoji="🗑️",
        style=discord.ButtonStyle.danger,
        row=1
    )
    async def delete_message(self, interaction, button):

        try:

            await interaction.response.defer(
                thinking=False
            )

            await interaction.delete_original_response()

            self.stop()

        except discord.NotFound:

            self.stop()

        except discord.HTTPException:

            logger.exception(
                "Private Gruppenübersicht konnte "
                "nicht gelöscht werden."
            )

            if interaction.response.is_done():

                await interaction.followup.send(
                    "Die Nachricht konnte nicht gelöscht werden.",
                    ephemeral=True
                )

            else:

                await interaction.response.send_message(
                    "Die Nachricht konnte nicht gelöscht werden.",
                    ephemeral=True
                )


# ============================================================
# GRUPPEN DES NUTZERS ABRUFEN
# ============================================================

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

        # Ausschließlich tatsächlich vorhandene Rollen.
        # Keine Sonderregel für Spieß oder Administratoren.

        requester_role_ids = {
            role.id for role in requester.roles
        }

        roles = []

        for role_id in AUDIENCE_ROLES:

            if role_id not in requester_role_ids:

                continue

            role = interaction.guild.get_role(role_id)

            if role is not None:

                roles.append(role)

        pages = build_group_pages(
            roles,
            members
        )

        view = AOMGroupsView(
            interaction.user.id,
            pages
        )

        await interaction.edit_original_response(
            content=view.get_content(),
            view=view,
            allowed_mentions=discord.AllowedMentions.none()
        )

    except (
        discord.HTTPException,
        discord.ClientException
    ):

        logger.exception(
            "AOM-Gruppenübersicht konnte nicht geladen werden."
        )

        await interaction.edit_original_response(
            content=(
                "Die Gruppenübersicht konnte nicht "
                "geladen werden. Bitte versuche es erneut."
            ),
            view=None
        )
