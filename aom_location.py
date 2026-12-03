import re
import math
import logging

from urllib.parse import (
    urlsplit,
    parse_qs,
    unquote,
    urljoin
)

import aiohttp


logger = logging.getLogger(__name__)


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


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"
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
            or "\\" in url
        ):

            raise ValueError

    except ValueError:

        raise LocationError(
            "Bitte verwende einen gültigen "
            "Google Maps- oder Apple Karten-Link."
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

        for key in (
            "coordinate",
            "destination",
            "daddr",
            "q",
            "query"
        ):

            for value in params.get(key, []):

                coordinates = parse_coordinate_pair(value)

                if coordinates:

                    return coordinates

        if (
            params.get("q")
            or params.get("name")
        ):

            for value in params.get("ll", []):

                coordinates = parse_coordinate_pair(value)

                if coordinates:

                    return coordinates

    else:

        if "/maps/place/" in parsed.path:

            matches = re.findall(
                r"!3d(-?\d+(?:\.\d+)?)"
                r"!4d(-?\d+(?:\.\d+)?)",
                decoded
            )

            valid_matches = set()

            for lat, lon in matches:

                coordinates = validate_coordinates(
                    lat,
                    lon
                )

                if coordinates:

                    valid_matches.add(coordinates)

            if len(valid_matches) == 1:

                return next(iter(valid_matches))

        for key in (
            "destination",
            "daddr",
            "query",
            "q"
        ):

            for value in params.get(key, []):

                coordinates = parse_coordinate_pair(value)

                if coordinates:

                    return coordinates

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

    return None


async def resolve_url(url):

    timeout = aiohttp.ClientTimeout(
        total=15
    )

    visited = set()

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=HEADERS
    ) as session:

        for _ in range(10):

            validate_url(url)

            if url in visited:

                raise LocationError(
                    "Der Standortlink enthält "
                    "eine Weiterleitungsschleife."
                )

            visited.add(url)

            coordinates = extract_coordinates(url)

            if coordinates:

                return url

            async with session.get(
                url,
                allow_redirects=False
            ) as response:

                logger.info(
                    "Standortanfrage | Domain: %s | Status: %s",
                    urlsplit(url).hostname,
                    response.status
                )

                if response.status in (
                    301,
                    302,
                    303,
                    307,
                    308
                ):

                    target = response.headers.get(
                        "Location"
                    )

                    if not target:

                        raise LocationError(
                            "Die Weiterleitung ist ungültig."
                        )

                    target_url = urljoin(
                        str(response.url),
                        target
                    )

                    try:

                        validate_url(target_url)

                    except LocationError:

                        logger.warning(
                            "Standortweiterleitung abgelehnt | Domain: %s",
                            urlsplit(target_url).hostname
                        )

                        raise LocationError(
                            "Der Kartendienst hat auf eine "
                            "nicht unterstützte Adresse weitergeleitet. "
                            "Bitte verwende einen anderen Standortlink."
                        )

                    coordinates = extract_coordinates(
                        target_url
                    )

                    if coordinates:

                        return target_url

                    url = target_url

                    continue

                if response.status >= 400:

                    raise LocationError(
                        "Der Standortlink konnte nicht "
                        "geöffnet werden."
                    )

                return str(response.url)

    raise LocationError(
        "Der Standortlink enthält "
        "zu viele Weiterleitungen."
    )


async def convert_location_url(url):

    url = url.strip()

    validate_url(url)

    coordinates = extract_coordinates(url)

    if coordinates is None:

        try:

            resolved_url = await resolve_url(url)

        except (aiohttp.ClientError, TimeoutError):

            logger.exception(
                "Standortlink konnte nicht aufgelöst werden."
            )

            raise LocationError(
                "Der Standortlink konnte momentan "
                "nicht aufgelöst werden. "
                "Bitte versuche es erneut."
            )

        coordinates = extract_coordinates(
            resolved_url
        )

    if coordinates is None:

        raise LocationError(
            "Der genaue Standort konnte nicht "
            "eindeutig ermittelt werden. "
            "Bitte teile einen markierten Standort "
            "aus Google Maps oder Apple Karten."
        )

    lat, lon = coordinates

    logger.info(
        "Standort erfolgreich verarbeitet."
    )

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
