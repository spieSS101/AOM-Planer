import discord


# ============================================================
# DISCORD-KANÄLE UND KATEGORIEN
# ============================================================

STARTING_POINT_ID = 1577787008506532031

EVENT_CATEGORY_ID = 1578462390800875520

LEGACY_CHANNEL_IDS = frozenset({
    STARTING_POINT_ID,
    1577809398439616735
})


# ============================================================
# AOM-GRUPPEN
# ============================================================

AUDIENCE_ROLES = {
    1577808909534765076: "Brühler Runde",
    1578160677946925157: "BWI AOM",
    1578460402956763136: "kleiner BWI kreis",
    1578465418144784566: "AOM Reserve 1",
    1578465480941764729: "AOM Reserve 2",
    1578905720462770298: "AOM Reserve 3",
    1578905819855065149: "AOM Reserve 4",
    1578905877228814517: "AOM Reserve 5"
}


# ============================================================
# VERWALTUNGSROLLEN
# ============================================================

SCHREIBER_ROLE_ID = 1577808475726155868

SPIESS_ROLE_ID = 1486560941368803389


# ============================================================
# GRUNDLEGENDE BERECHTIGUNGEN
# ============================================================

def has_role(member, role_id):

    return isinstance(member, discord.Member) and any(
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

    return (
        getattr(member, "id", None)
        == event_data["creator_id"]
    )


# ============================================================
# AUSWÄHLBARE AOM-GRUPPEN
# ============================================================

def get_audience_roles(member):

    if (
        not isinstance(member, discord.Member)
        or member.bot
    ):

        return []

    # Spieß darf sämtliche AOM-Gruppen auswählen.

    if is_spiess(member):

        return [
            role
            for role_id in AUDIENCE_ROLES
            if (role := member.guild.get_role(role_id))
            is not None
        ]

    # Reguläre Nutzer dürfen ausschließlich
    # ihre eigenen AOM-Rollen auswählen.

    roles = {
        role.id: role
        for role in member.roles
    }

    return [
        roles[role_id]
        for role_id in AUDIENCE_ROLES
        if role_id in roles
    ]


# ============================================================
# VERANSTALTUNG ERSTELLEN
# ============================================================

def can_create_event(member, role_id):

    return any(
        role.id == role_id
        for role in get_audience_roles(member)
    )


# ============================================================
# VERANSTALTUNGS-TC VALIDIEREN
# ============================================================

def get_permission_channel(member, event_data, channel=None):

    if channel is None:

        channel = member.guild.get_channel(
            event_data.get("chat_channel_id")
        )

    if not isinstance(channel, discord.TextChannel):

        return None

    if (
        channel.id != event_data.get("chat_channel_id")
        or channel.id in LEGACY_CHANNEL_IDS
        or channel.guild.id != event_data.get("guild_id")
        or channel.category_id != EVENT_CATEGORY_ID
        or channel.topic != (
            f'AOM | Event-ID: {event_data.get("event_id")}'
        )
    ):

        return None

    return channel


# ============================================================
# ZUGRIFF AUF EINE VERANSTALTUNG
# ============================================================

def can_access_event(member, event_data):

    # Kompatibilität mit alten Veranstaltungen.

    if "audience_role_id" not in event_data:

        return True

    if not isinstance(member, discord.Member) or member.bot:

        return False

    if member.guild.id != event_data.get("guild_id"):

        return False

    role_id = event_data.get("audience_role_id")

    if role_id not in AUDIENCE_ROLES:

        return False

    if is_admin(member):

        return True

    channel = get_permission_channel(
        member,
        event_data
    )

    if channel is None:

        return False

    return can_join_planning_thread(
        member,
        event_data,
        channel
    )


# ============================================================
# AUTOMATISCHE AUFNAHME IN PLANUNGSTHREADS
# ============================================================

def can_join_planning_thread(
    member,
    event_data,
    channel=None
):

    if not isinstance(member, discord.Member) or member.bot:

        return False

    if member.guild.id != event_data.get("guild_id"):

        return False

    role_id = event_data.get("audience_role_id")

    if role_id not in AUDIENCE_ROLES:

        return False

    channel = get_permission_channel(
        member,
        event_data,
        channel
    )

    if channel is None:

        return False

    # Admin-Rechte allein führen nicht zu Einladungen.
    # Gruppenmitglieder, Spieß und individuell
    # freigegebene Mitglieder werden aufgenommen.

    individually_allowed = (
        channel.overwrites_for(member).view_channel is True
    )

    return (
        (
            is_spiess(member)
            or has_role(member, role_id)
            or individually_allowed
        )
        and channel.permissions_for(member).view_channel
    )


# ============================================================
# VERANSTALTUNG BEARBEITEN
# ============================================================

def can_edit_event(member, event_data):

    return can_access_event(member, event_data) and (
        is_event_creator(member, event_data)
        or is_schreiber(member)
        or is_spiess(member)
        or is_admin(member)
    )


# ============================================================
# VORSCHLÄGE LÖSCHEN
# ============================================================

def can_delete_wish(member, event_data, wish):

    return can_access_event(member, event_data) and (
        member.id == wish["creator_id"]
        or can_edit_event(member, event_data)
    )


# ============================================================
# VERANSTALTUNG DIREKT LÖSCHEN
# ============================================================

def can_delete_event(member, event_data):

    return can_access_event(member, event_data) and (
        is_event_creator(member, event_data)
        or is_spiess(member)
        or is_admin(member)
    )


# ============================================================
# LÖSCHANFRAGE STELLEN
# ============================================================

def can_request_event_deletion(member, event_data):

    return (
        can_access_event(member, event_data)
        and is_schreiber(member)
        and not can_delete_event(member, event_data)
    )


# ============================================================
# LÖSCHANFRAGE ENTSCHEIDEN
# ============================================================

def can_decide_delete_request(member, event_data):

    return can_access_event(member, event_data) and (
        is_event_creator(member, event_data)
        or is_spiess(member)
    )


# ============================================================
# EMPFÄNGER EINER LÖSCHANFRAGE
# ============================================================

def get_delete_request_recipients(guild, event_data):

    recipients = set()

    creator = guild.get_member(
        event_data["creator_id"]
    )

    if creator is not None and not creator.bot:

        if can_decide_delete_request(
            creator,
            event_data
        ):

            recipients.add(creator.id)

    elif "audience_role_id" not in event_data:

        recipients.add(
            event_data["creator_id"]
        )

    spiess_role = guild.get_role(
        SPIESS_ROLE_ID
    )

    if spiess_role is not None:

        for member in spiess_role.members:

            if (
                not member.bot
                and can_decide_delete_request(
                    member,
                    event_data
                )
            ):

                recipients.add(member.id)

    return sorted(recipients)
