import re

from datetime import date, datetime
from zoneinfo import ZoneInfo


TIMEZONE = ZoneInfo("Europe/Berlin")


def parse_date(value):

    value = value.strip()

    today = datetime.now(TIMEZONE).date()

    match = re.search(
        r"(?<!\d)(\d{1,2})[./-](\d{1,2})"
        r"(?:[./-](\d{4}|\d{2}))?(?!\d)",
        value
    )

    if match:

        day = int(match.group(1))
        month = int(match.group(2))

        year = (
            int(match.group(3))
            if match.group(3)
            else today.year
        )

        if year < 100:
            year += 2000

        try:

            result = date(year, month, day)

            if not match.group(3) and result < today:

                result = date(year + 1, month, day)

            return result.strftime("%d.%m.%Y")

        except ValueError:

            pass

    return value
