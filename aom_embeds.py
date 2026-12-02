from datetime import datetime, timedelta

import discord


WEEKDAYS = (
    "Montag",
    "Dienstag",
    "Mittwoch",
    "Donnerstag",
    "Freitag",
    "Samstag",
    "Sonntag"
)


WISH_CATEGORIES = {
    "alcohol": "🍺 Alkohol",
    "food": "🍕 Essen & Snacks",
    "other": "🥤 Sonstiges & alkoholfreie Getränke"
}


def format_date(date_string):
    date = datetime.strptime(date_string, "%d.%m.%Y")
    weekday = WEEKDAYS[date.weekday()]

    return f"{weekday}, {date_string}"


def format_votes(count):
    return f"{count} Stimme" if count == 1 else f"{count} Stimmen"


def get_deletion_date(event_data):
    latest_date = max(
        datetime.strptime(date, "%d.%m.%Y")
        for date in event_data["dates"]
    )

    return latest_date + timedelta(days=3)


def format_date_votes(event_data):
    date_votes = event_data.get("date_votes", {})
    lines = []

    sorted_dates = sorted(
        event_data["dates"],
        key=lambda date: datetime.strptime(
            date, "%d.%m.%Y"
        )
    )

    for date in sorted_dates:
        votes = len(date_votes.get(date, []))

        lines.append(
            f"{format_date(date)} — **{format_votes(votes)}**"
        )

    return "\n".join(lines)


def format_wishes(event_data, category):
    wishes = event_data.get("wishes", {}).get(category, [])

    if not wishes:
        return "*Noch keine Wünsche vorhanden.*"

    sorted_wishes = sorted(
        wishes,
        key=lambda wish: -len(wish.get("votes", []))
    )

    lines = []
    used_length = 0

    for wish in sorted_wishes:
        name = discord.utils.escape_markdown(wish["name"])
        votes = len(wish.get("votes", []))

        line = f"{name} — **{format_votes(votes)}**"

        if used_length + len(line) + 1 > 950:
            remaining = len(sorted_wishes) - len(lines)

            lines.append(
                f"*Weitere Wünsche: {remaining}*"
            )
            break

        lines.append(line)
        used_length += len(line) + 1

    return "\n".join(lines)


def create_event_embed(event_data):
    embed = discord.Embed(
        title=event_data["name"],
        description=event_data["description"],
        color=discord.Color.dark_teal()
    )

    embed.add_field(
        name="🕒 Uhrzeit",
        value=event_data["time"],
        inline=True
    )

    location = discord.utils.escape_markdown(
        event_data["location"]
    )

    location_links = []

    if event_data.get("google_maps"):
        location_links.append(
            f'[Google Maps]({event_data["google_maps"]})'
        )

    if event_data.get("apple_maps"):
        location_links.append(
            f'[Apple Karten]({event_data["apple_maps"]})'
        )

    if location_links:
        location += "\n" + " | ".join(location_links)

    embed.add_field(
        name="📍 Ort",
        value=location,
        inline=True
    )

    embed.add_field(
        name="📅 Terminabstimmung",
        value=format_date_votes(event_data),
        inline=False
    )

    for category, title in WISH_CATEGORIES.items():
        embed.add_field(
            name=title,
            value=format_wishes(event_data, category),
            inline=False
        )

    embed.add_field(
        name="Erstellt von",
        value=f'<@{event_data["creator_id"]}>',
        inline=False
    )

    deletion_date = get_deletion_date(event_data)

    embed.set_footer(
        text=(
            "Automatische Löschung: "
            f"{deletion_date.strftime('%d.%m.%Y, %H:%M Uhr')}"
        )
    )

    return embed
