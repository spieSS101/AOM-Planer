
import discord


# ============================================================
# DISCORD-ROLLEN
# ============================================================

SCHREIBER_ROLE_ID = 1577808475726155868

SPIESS_ROLE_ID = 1486560941368803389


# ============================================================
# GRUNDLEGENDE BERECHTIGUNGEN
# ============================================================

def has_role(member, role_id):

    if not isinstance(member, discord.Member):

        return False

    return any(
        role.id == role_id
        for role in member.roles
    )


def is_admin(member):

    return (
        isinstance(member, discord.Member)
        and member.guild_permissions.administrator
    )


def is_schreiber(member):

    return has_role(
        member,
        SCHREIBER_ROLE_ID
    )


def is_spiess(member):

    return has_role(
        member,
        SPIESS_ROLE_ID
    )


def is_event_creator(member, event_data):

    return member.id == event_data["creator_id"]


# ============================================================
# VERANSTALTUNG BEARBEITEN
# ============================================================

def can_edit_event(member, event_data):

    return (
        is_event_creator(member, event_data)
        or is_schreiber(member)
        or is_spiess(member)
        or is_admin(member)
    )


# ============================================================
# WÜNSCHE LÖSCHEN
# ============================================================

def can_delete_wish(member, event_data, wish):

    return (
        member.id == wish["creator_id"]
        or can_edit_event(member, event_data)
    )


# ============================================================
# VERANSTALTUNG DIREKT LÖSCHEN
# ============================================================

def can_delete_event(member, event_data):

    return (
        is_event_creator(member, event_data)
        or is_spiess(member)
        or is_admin(member)
    )


# ============================================================
# LÖSCHANFRAGE STELLEN
# ============================================================

def can_request_event_deletion(member, event_data):

    return (
        is_schreiber(member)
        and not can_delete_event(member, event_data)
    )


# ============================================================
# LÖSCHANFRAGE ENTSCHEIDEN
# ============================================================

def can_decide_delete_request(member, event_data):

    return (
        is_event_creator(member, event_data)
        or is_spiess(member)
    )


# ============================================================
# EMPFÄNGER EINER LÖSCHANFRAGE
# ============================================================

def get_delete_request_recipients(guild, event_data):

    recipients = {
        event_data["creator_id"]
    }

    spiess_role = guild.get_role(
        SPIESS_ROLE_ID
    )

    if spiess_role is not None:

        for member in spiess_role.members:

            if not member.bot:

                recipients.add(member.id)

    return sorted(recipients)
