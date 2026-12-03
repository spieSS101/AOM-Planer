import re

from datetime import date, datetime
from zoneinfo import ZoneInfo


TIMEZONE = ZoneInfo("Europe/Berlin")


MONTHS = {
    "januar": 1,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12
}


def resolve_date(day, month, year=None):

    today = datetime.now(TIMEZONE).date()

    if year is not None:

        if year < 100:
            year += 2000

        result = date(year, month, day)

        if result < today:
            raise ValueError("Der Termin liegt in der Vergangenheit.")

        return result

    for candidate_year in range(today.year, today.year + 9):

        try:

            result = date(
                candidate_year,
                month,
                day
            )

        except ValueError:
            continue

        if result >= today:
            return result

    raise ValueError("Das Datum ist ungültig.")


def parse_date(value):

    value = value.strip().lower()

    # ISO-Datum, beispielsweise 2027-12-12

    match = re.search(
        r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)",
        value
    )

    if match:

        year, month, day = map(
            int, match.groups()
        )

        return resolve_date(day, month, year)

    # Numerische Datumsangaben mit optionalem Jahr

    match = re.search(
        r"(?<!\d)(\d{1,2})\s*[./-]\s*(\d{1,2})"
        r"(?:\s*[./-]\s*(\d{4}|\d{2})(?!\d))?"
        r"(?!\d)",
        value
    )

    if match:

        day = int(match.group(1))
        month = int(match.group(2))

        year = (
            int(match.group(3))
            if match.group(3)
            else None
        )

        return resolve_date(day, month, year)

    # Ausgeschriebene Monatsnamen

    month_pattern = "|".join(MONTHS)

    match = re.search(
        rf"(?<!\d)(\d{{1,2}})\.?\s+"
        rf"({month_pattern})\b"
        rf"(?:\s+(\d{{4}}|\d{{2}})(?!\d))?",
        value
    )

    if match:

        day = int(match.group(1))
        month = MONTHS[match.group(2)]

        year = (
            int(match.group(3))
            if match.group(3)
            else None
        )

        return resolve_date(day, month, year)

    raise ValueError(
        "Es konnte kein gültiges Datum erkannt werden."
    )
