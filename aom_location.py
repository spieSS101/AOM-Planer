import re
import math
from urllib.parse import urlsplit, parse_qs, unquote, urljoin

import aiohttp


ALLOWED_HOSTS = {
    "maps.app.goo.gl",
    "goo.gl",
    "google.com",
    "www.google.com",
    "maps.google.com",
    "google.de",
    "www.google.de",
    "maps.google.de",
    "maps.apple.com"
}


class LocationError(Exception):
    pass


def validate_url(url):
    try:
        parsed = urlsplit(url)

        if (
            parsed.scheme != "https"
            or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or any(c.isspace() for c in url)
        ):
            raise ValueError

    except ValueError:
        raise LocationError(
            "Bitte verwende einen gültigen "
            "Google Maps- oder Apple Karten-Link."
        )


async def resolve_url(url):
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(
        timeout=timeout
    ) as session:

        for _ in range(10):
            validate_url(url)

            async with session.get(
                url,
                allow_redirects=False
            ) as response:

                if response.status in (
                    301, 302, 303, 307, 308
                ):
                    target = response.headers.get("Location")

                    if not target:
                        raise LocationError(
                            "Die Weiterleitung ist ungültig."
                        )

                    url = urljoin(url, target)
                    continue

                if response.status >= 400:
                    raise LocationError(
                        "Der Standortlink konnte "
                        "nicht geöffnet werden."
                    )

                return str(response.url)

    raise LocationError(
        "Zu viele Weiterleitungen."
    )


def validate_coordinates(lat, lon):
    try:
        lat = float(lat)
        lon = float(lon)

        if (
            math.isfinite(lat)
            and math.isfinite(lon)
            and -90 <= lat <= 90
            and -180 <= lon <= 180
        ):
            return lat, lon

    except (ValueError, TypeError):
        pass

    return None


def parse_coordinate_pair(value):
    match = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)"
        r"\s*,\s*"
        r"(-?\d+(?:\.\d+)?)\s*",
        value
    )

    if match:
        return validate_coordinates(
            match.group(1),
            match.group(2)
        )

    return None


def extract_coordinates(url):
    parsed = urlsplit(url)
    decoded = unquote(url)
    params = parse_qs(parsed.query)

    if parsed.hostname == "maps.apple.com":

        # Explizite Zielkoordinaten
        for key in ("coordinate", "destination", "daddr"):
            for value in params.get(key, []):
                coordinates = parse_coordinate_pair(value)

                if coordinates:
                    return coordinates

        # Koordinaten als Suchziel
        for key in ("q", "query"):
            for value in params.get(key, []):
                coordinates = parse_coordinate_pair(value)

                if coordinates:
                    return coordinates

        # Markierter Standort
        if params.get("q") or params.get("name"):
            for value in params.get("ll", []):
                coordinates = parse_coordinate_pair(value)

                if coordinates:
                    return coordinates

    else:

        # Google Maps: tatsächlicher Zielpunkt
        if "/maps/place/" in parsed.path:
            matches = re.findall(
                r"!3d(-?\d+(?:\.\d+)?)"
                r"!4d(-?\d+(?:\.\d+)?)",
                decoded
            )

            if len(matches) == 1:
                coordinates = validate_coordinates(
                    matches[0][0],
                    matches[0][1]
                )

                if coordinates:
                    return coordinates

        # Explizite Koordinaten als Ziel
        for key in (
            "destination", "daddr", "query", "q"
        ):
            for value in params.get(key, []):
                coordinates = parse_coordinate_pair(value)

                if coordinates:
                    return coordinates

        # Koordinaten direkt im Standortpfad
        match = re.search(
            r"/maps/(?:place|search)/([^/]+)",
            unquote(parsed.path)
        )

        if match:
            coordinates = parse_coordinate_pair(
                match.group(1)
            )

            if coordinates:
                return coordinates

    # Keine @-Koordinaten verwenden:
    # Diese können nur den Kartenausschnitt angeben.
    return None


async def convert_location_url(url):
    url = url.strip()
    validate_url(url)

    coordinates = extract_coordinates(url)

    if coordinates is None:
        try:
            resolved_url = await resolve_url(url)

        except (aiohttp.ClientError, TimeoutError):
            raise LocationError(
                "Der Standortlink konnte momentan "
                "nicht aufgelöst werden."
            )

        coordinates = extract_coordinates(resolved_url)

    if coordinates is None:
        raise LocationError(
            "Der genaue Standort konnte nicht "
            "eindeutig ermittelt werden. "
            "Bitte teile einen markierten Standort "
            "oder einen anderen Kartenlink."
        )

    lat, lon = coordinates

    return {
        "latitude": lat,
        "longitude": lon,
        "original_url": url,
        "google_maps": (
            "https://www.google.com/maps/search/"
            f"?api=1&query={lat},{lon}"
        ),
        "apple_maps": (
            "https://maps.apple.com/"
            f"?ll={lat},{lon}&q=Treffpunkt"
        )
    }
