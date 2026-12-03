import re
import math
import asyncio
import logging

from urllib.parse import (
    urlsplit,
    urlunsplit,
    parse_qs,
    unquote,
    unquote_plus,
    urljoin,
    urlencode,
    quote
)

import aiohttp


logger = logging.getLogger(__name__)


GOOGLE_HOSTS = {
    "maps.app.goo.gl",
    "goo.gl",
    "google.com",
    "www.google.com",
    "maps.google.com",
    "google.de",
    "www.google.de",
    "maps.google.de"
}


APPLE_HOSTS = {
    "maps.apple.com",
    "apple.co"
}


ALLOWED_HOSTS = GOOGLE_HOSTS | APPLE_HOSTS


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


def normalize_redirect(url):

    parsed = urlsplit(url)

    if (
        parsed.scheme == "http"
        and parsed.hostname in ALLOWED_HOSTS
        and parsed.port in (None, 80)
    ):

        url = urlunsplit((
            "https",
            parsed.hostname,
            parsed.path,
            parsed.query,
            parsed.fragment
        ))

    return url.replace(" ", "%20")


def get_provider(url):

    hostname = urlsplit(url).hostname

    if hostname in GOOGLE_HOSTS:

        return "google"

    if hostname in APPLE_HOSTS:

        return "apple"

    return None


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
        r"\s*([+-]?\d+(?:\.\d+)?)"
        r"\s*,\s*"
        r"([+-]?\d+(?:\.\d+)?)\s*",
        value
    )

    if match:

        return validate_coordinates(
            match.group(1),
            match.group(2)
        )

    return None


def extract_google_coordinates(url):

    parsed = urlsplit(url)

    decoded = unquote(url)

    params = parse_qs(parsed.query)

    path = unquote(parsed.path)

    # Tatsächliche Zielkoordinaten
    # eines Google-Maps-Standorts.

    if (
        "/maps/place/" in path
        or "/maps/search/" in path
    ):

        matches = re.findall(
            r"!3d([+-]?\d+(?:\.\d+)?)"
            r"!4d([+-]?\d+(?:\.\d+)?)",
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

    # Explizite Zielkoordinaten
    # innerhalb der URL-Parameter.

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

    # Koordinaten direkt im Standortpfad.

    match = re.search(
        r"/maps/(?:place|search)/([^/]+)",
        path
    )

    if match:

        coordinates = parse_coordinate_pair(
            match.group(1)
        )

        if coordinates:

            return coordinates

    # Keine @-Koordinaten verwenden.
    # Diese können nur den Kartenausschnitt angeben.

    return None


def extract_apple_coordinates(url):

    parsed = urlsplit(url)

    params = parse_qs(parsed.query)

    # Explizite Standort- und Zielkoordinaten.

    for key in (
        "coordinate",
        "destination",
        "daddr",
        "q",
        "query",
        "near"
    ):

        if key == "near":
            continue

        for value in params.get(key, []):

            coordinates = parse_coordinate_pair(value)

            if coordinates:

                return coordinates

    # Separat angegebene Koordinaten.

    for lat_key, lon_key in (
        ("latitude", "longitude"),
        ("lat", "lon"),
        ("lat", "lng")
    ):

        latitude = params.get(lat_key, [])

        longitude = params.get(lon_key, [])

        if latitude and longitude:

            coordinates = validate_coordinates(
                latitude[0],
                longitude[0]
            )

            if coordinates:

                return coordinates

    # Markierte Standorte mit Bezeichnung.

    if (
        params.get("q")
        or params.get("name")
        or params.get("address")
        or params.get("auid")
        or params.get("place-id")
    ):

        for value in params.get("ll", []):

            coordinates = parse_coordinate_pair(value)

            if coordinates:

                return coordinates

    # center und sll werden nicht verwendet,
    # da sie nur einen Kartenausschnitt
    # oder Suchbereich beschreiben können.

    return None


def extract_coordinates(url):

    provider = get_provider(url)

    if provider == "google":

        return extract_google_coordinates(url)

    if provider == "apple":

        return extract_apple_coordinates(url)

    return None


def extract_location_name(url):

    parsed = urlsplit(url)

    params = parse_qs(parsed.query)

    provider = get_provider(url)

    if provider == "apple":

        keys = (
            "destination",
            "daddr",
            "address",
            "query",
            "q",
            "name"
        )

    elif provider == "google":

        keys = (
            "destination",
            "daddr",
            "query",
            "q",
            "address"
        )

    else:

        return None

    for key in keys:

        for value in params.get(key, []):

            value = value.strip()

            if not value:

                continue

            if value.lower() in (
                "treffpunkt",
                "dropped pin",
                "markierter standort",
                "markierte position",
                "current location",
                "my location"
            ):

                continue

            if value.startswith(("http://", "https://")):

                continue

            if parse_coordinate_pair(value):

                continue

            return value[:500]

    if provider == "google":

        match = re.search(
            r"/maps/(?:place|search)/([^/]+)",
            parsed.path
        )

        if match:

            name = unquote_plus(
                match.group(1)
            ).strip()

            if (
                name
                and not name.startswith("@")
                and not parse_coordinate_pair(name)
            ):

                return name[:500]

    return None


async def resolve_url(url):

    timeout = aiohttp.ClientTimeout(
        total=10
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

                    target_url = normalize_redirect(
                        target_url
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
                            "nicht unterstützte Adresse weitergeleitet."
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
                        "Der Standortlink konnte "
                        "nicht geöffnet werden."
                    )

                return str(response.url)

    raise LocationError(
        "Der Standortlink enthält "
        "zu viele Weiterleitungen."
    )


def build_google_link(lat, lon):

    return (
        "https://www.google.com/maps/search/?"
        + urlencode({
            "api": "1",
            "query": f"{lat},{lon}"
        })
    )


def build_apple_link(lat, lon):

    return (
        "https://maps.apple.com/?"
        + urlencode({
            "ll": f"{lat},{lon}",
            "q": "Treffpunkt"
        })
    )


def build_google_search(name):

    return (
        "https://www.google.com/maps/search/?"
        + urlencode({
            "api": "1",
            "query": name
        })
    )


def build_apple_search(name):

    return (
        "https://maps.apple.com/?"
        + urlencode({
            "q": name
        })
    )


def safe_display_url(url):

    return quote(
        url,
        safe=":/?&=%+#@!$,;~-._"
    )


async def convert_location_url(url):

    url = url.strip()

    validate_url(url)

    original_url = url

    provider = get_provider(url)

    coordinates = extract_coordinates(url)

    location_name = extract_location_name(url)

    resolved_url = url

    if coordinates is None:

        try:

            resolved_url = await asyncio.wait_for(
                resolve_url(url),
                timeout=20
            )

            coordinates = extract_coordinates(
                resolved_url
            )

            location_name = (
                extract_location_name(resolved_url)
                or location_name
            )

        except (
            aiohttp.ClientError,
            TimeoutError,
            LocationError
        ) as error:

            logger.warning(
                "Standort konnte nicht vollständig "
                "aufgelöst werden | Fehler: %s",
                type(error).__name__
            )

            if not location_name:

                raise LocationError(
                    "Der Standortlink konnte nicht "
                    "eindeutig aufgelöst werden. "
                    "Bitte teile einen anderen Kartenlink."
                ) from error

    if coordinates:

        lat, lon = coordinates

        google_maps = build_google_link(
            lat,
            lon
        )

        apple_maps = build_apple_link(
            lat,
            lon
        )

        logger.info(
            "Standort mit Koordinaten verarbeitet."
        )

    elif location_name:

        lat = None

        lon = None

        google_maps = build_google_search(
            location_name
        )

        apple_maps = build_apple_search(
            location_name
        )

        logger.info(
            "Standort anhand einer Bezeichnung verarbeitet."
        )

    else:

        raise LocationError(
            "Der genaue Standort konnte nicht "
            "eindeutig ermittelt werden. "
            "Bitte teile eine Adresse, einen Geschäftsstandort "
            "oder einen markierten Standort."
        )

    # Der ursprünglich geteilte Link bleibt
    # beim jeweiligen Kartendienst erhalten.

    if provider == "google":

        google_maps = safe_display_url(
            original_url
        )

    elif provider == "apple":

        apple_maps = safe_display_url(
            original_url
        )

    return {
        "latitude": lat,
        "longitude": lon,
        "original_url": original_url,
        "google_maps": google_maps,
        "apple_maps": apple_maps
    }
