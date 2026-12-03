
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


# ============================================================
# GOOGLE-DOMAINS
# ============================================================

GOOGLE_SUFFIXES = set("""
com
ac ad ae af ag al am as at az
ba be bf bg bi bj bs bt by
ca cat cc cd cf cg ch ci cl cm cn
co cr cu cv cy cz
de dj dk dm dz
ec ee eg es et
fi fj fm fr
ga ge gg gh gi gl gm gp gr gy
hk hn hr ht hu
id ie il im in iq is it
je jm jo jp
ke kg kh ki kr kw kz
la lb lc li lk ls lt lu lv ly
ma md me mg mk ml mn ms mt mu mv mw mx my mz
na ne nf ng ni nl no np nr nu nz
om
pa pe pg ph pk pl pn pr ps pt py
qa
ro rs ru rw
sa sb sc sd se sg sh si sk sl sm sn so sr st sv
td tg th tj tk tl tm tn to tr tt tw tz
ua ug uk us uy uz
vc ve vg vi vn vu
ws
za zm zw
co.ao co.bw co.ck co.cr co.id co.il co.in
co.jp co.ke co.kr co.ls co.ma co.mz co.nz
co.th co.tz co.ug co.uk co.ve co.vi co.za
co.zm co.zw
com.af com.ag com.ai com.ar com.au com.bd
com.bh com.bn com.bo com.br com.bz com.cn
com.co com.cu com.cy com.do com.ec com.eg
com.et com.fj com.gh com.gi com.gt com.hk
com.jm com.kh com.kw com.lb com.ly com.mm
com.mt com.mx com.my com.na com.ng com.ni
com.np com.om com.pa com.pe com.pg com.ph
com.pk com.pr com.py com.qa com.sa com.sb
com.sg com.sl com.sv com.tj com.tr com.tw
com.ua com.uy com.vc com.vn
""".split())


GOOGLE_HOSTS = {
    f"{prefix}google.{suffix}"
    for suffix in GOOGLE_SUFFIXES
    for prefix in ("", "www.", "maps.", "m.")
}


GOOGLE_SHORT_HOSTS = {
    "maps.app.goo.gl",
    "goo.gl",
    "g.co",
    "g.page",
    "share.google"
}


GOOGLE_HOSTS.update(GOOGLE_SHORT_HOSTS)


# ============================================================
# APPLE-DOMAINS
# ============================================================

APPLE_HOSTS = {
    "maps.apple",
    "maps.apple.com",
    "apple.co"
}


ALLOWED_HOSTS = GOOGLE_HOSTS | APPLE_HOSTS


# ============================================================
# NETZWERK-EINSTELLUNGEN
# ============================================================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Accept": (
        "text/html,application/xhtml+xml,"
        "application/json,*/*;q=0.8"
    )
}

MAX_REDIRECTS = 12
MAX_URL_LENGTH = 16000
REQUEST_TIMEOUT = 10
TOTAL_TIMEOUT = 25


class LocationError(Exception):
    pass


# ============================================================
# DOMAIN- UND SICHERHEITSPRÜFUNGEN
# ============================================================

def get_provider(url):

    try:

        hostname = urlsplit(url).hostname

    except ValueError:

        return None

    if hostname in GOOGLE_HOSTS:

        return "google"

    if hostname in APPLE_HOSTS:

        return "apple"

    return None


def validate_url(url):

    try:

        parsed = urlsplit(url)

        if (
            parsed.scheme != "https"
            or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or len(url) > MAX_URL_LENGTH
            or any(c.isspace() for c in url)
            or any(ord(c) < 32 for c in url)
            or "\\" in url
        ):

            raise ValueError

    except ValueError:

        raise LocationError(
            "Bitte verwende einen gültigen "
            "Google Maps- oder Apple Karten-Link."
        )


def normalize_url(value):

    value = value.strip()

    if not value:

        raise LocationError(
            "Es wurde kein Kartenlink eingegeben."
        )

    if any(ord(c) < 32 for c in value):

        raise LocationError(
            "Der Kartenlink enthält ungültige Zeichen."
        )

    if "\\" in value:

        raise LocationError(
            "Der Kartenlink enthält ungültige Zeichen."
        )

    lower_value = value.lower()

    # Google-App-Links mit vollständiger Domain.

    if lower_value.startswith("comgooglemapsurl://"):

        value = (
            "https://"
            + value.split("://", 1)[1]
        )

    # Google-App-Links mit URL-Parametern.

    elif lower_value.startswith("comgooglemaps://"):

        remainder = value.split("://", 1)[1]

        if not remainder.startswith("?"):

            remainder = "?" + remainder.lstrip("/?")

        value = (
            "https://maps.google.com/"
            + remainder
        )

    # Apple-App-Links.

    elif lower_value.startswith("maps://"):

        remainder = value.split("://", 1)[1]

        if remainder.startswith("maps.apple.com/"):

            value = "https://" + remainder

        else:

            value = (
                "https://maps.apple.com/"
                + remainder.lstrip("/")
            )

    # Links ohne Protokoll.

    elif not re.match(
        r"^[a-zA-Z][a-zA-Z0-9+.-]*://",
        value
    ):

        value = "https://" + value

    value = value.replace(" ", "%20")

    try:

        parsed = urlsplit(value)

        if (
            parsed.username is not None
            or parsed.password is not None
        ):

            raise ValueError

        if parsed.scheme == "http":

            if parsed.port not in (None, 80):

                raise ValueError

            value = urlunsplit((
                "https",
                parsed.hostname or "",
                parsed.path,
                parsed.query,
                parsed.fragment
            ))

    except ValueError:

        raise LocationError(
            "Der Kartenlink ist ungültig."
        )

    validate_url(value)

    return value


def extract_shared_url(text):

    text = text.strip()

    if not text:

        raise LocationError(
            "Bitte füge einen Kartenlink ein."
        )

    # Erkennt auch Freigabetexte, die neben dem
    # eigentlichen Link noch einen Ortsnamen enthalten.

    candidates = re.findall(
        r"(?:https?://|"
        r"comgooglemapsurl://|"
        r"comgooglemaps://|"
        r"maps://)"
        r"[^\s<>\"`]+",
        text,
        flags=re.IGNORECASE
    )

    candidates.append(text)

    # Erkennt Links ohne https:// innerhalb
    # eines kopierten Freigabetextes.

    for token in text.split():

        if "." in token:

            candidates.append(token)

    for candidate in candidates:

        candidate = candidate.strip(
            "<>\"`"
        )

        candidate = candidate.rstrip(
            ".,;!"
        )

        try:

            return normalize_url(candidate)

        except LocationError:

            # Bei Markdown-Links kann eine
            # abschließende Klammer enthalten sein.

            if candidate.endswith(")"):

                try:

                    return normalize_url(
                        candidate[:-1]
                    )

                except LocationError:

                    pass

    raise LocationError(
        "Im eingefügten Text wurde kein gültiger "
        "Google Maps- oder Apple Karten-Link gefunden."
    )


def normalize_redirect(url):

    return normalize_url(url)


# ============================================================
# KOORDINATEN
# ============================================================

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

    if not isinstance(value, str):

        return None

    value = unquote(value).strip()

    value = value.lstrip("@")

    match = re.fullmatch(
        r"\s*([+-]?\d+(?:\.\d+)?)"
        r"\s*[,;]\s*"
        r"([+-]?\d+(?:\.\d+)?)\s*",
        value
    )

    if match:

        return validate_coordinates(
            match.group(1),
            match.group(2)
        )

    # Grad, Minuten und Sekunden.
    # Beispiel: 50°45'33.2"N 7°05'10.5"E

    dms_pattern = (
        r"(\d+(?:\.\d+)?)\s*°\s*"
        r"(\d+(?:\.\d+)?)\s*['′]\s*"
        r"(\d+(?:\.\d+)?)\s*[\"″]?\s*"
        r"([NSEWO])"
    )

    matches = re.findall(
        dms_pattern,
        value,
        flags=re.IGNORECASE
    )

    if len(matches) == 2:

        coordinates = {}

        for degrees, minutes, seconds, direction in matches:

            direction = direction.upper()

            minutes = float(minutes)
            seconds = float(seconds)

            if minutes >= 60 or seconds >= 60:

                return None

            result = (
                float(degrees)
                + minutes / 60
                + seconds / 3600
            )

            if direction in ("S", "W"):

                result = -result

            if direction in ("N", "S"):

                coordinates["lat"] = result

            else:

                coordinates["lon"] = result

        if (
            "lat" in coordinates
            and "lon" in coordinates
        ):

            return validate_coordinates(
                coordinates["lat"],
                coordinates["lon"]
            )

    return None


def coordinates_from_params(params, keys):

    for key in keys:

        for value in params.get(key, []):

            coordinates = parse_coordinate_pair(value)

            if coordinates:

                return coordinates

    return None


def separate_coordinates(params):

    for lat_key, lon_key in (
        ("latitude", "longitude"),
        ("lat", "lon"),
        ("lat", "lng"),
        ("lat", "long")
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

    return None


# ============================================================
# GOOGLE MAPS VERARBEITUNG
# ============================================================

def extract_google_coordinates(url):

    parsed = urlsplit(url)

    decoded = unquote(url)

    params = parse_qs(parsed.query)

    path = unquote(parsed.path)

    # Tatsächliche Zielkoordinaten.
    # Nicht mit dem Kartenausschnitt verwechseln.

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

    coordinates = coordinates_from_params(
        params,
        (
            "destination",
            "daddr",
            "query",
            "q",
            "coordinate",
            "coordinates"
        )
    )

    if coordinates:

        return coordinates

    coordinates = separate_coordinates(params)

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

    # Bei einer ausdrücklich geteilten Kartenansicht
    # kann der Kartenmittelpunkt verwendet werden.
    # Bei Geschäftsstandorten wird @ nicht verwendet.

    if re.match(
        r"^/maps/@",
        path
    ):

        match = re.search(
            r"@([+-]?\d+(?:\.\d+)?),"
            r"([+-]?\d+(?:\.\d+)?)",
            path
        )

        if match:

            return validate_coordinates(
                match.group(1),
                match.group(2)
            )

    # Ältere Links mit reinem Kartenmittelpunkt.

    if not any(
        params.get(key)
        for key in (
            "q",
            "query",
            "destination",
            "daddr",
            "cid",
            "place_id",
            "query_place_id"
        )
    ):

        coordinates = coordinates_from_params(
            params,
            ("ll", "center")
        )

        if coordinates:

            return coordinates

    return None


# ============================================================
# APPLE KARTEN VERARBEITUNG
# ============================================================

def extract_apple_coordinates(url):

    parsed = urlsplit(url)

    params = parse_qs(parsed.query)

    coordinates = coordinates_from_params(
        params,
        (
            "coordinate",
            "coordinates",
            "destination",
            "daddr",
            "q",
            "query"
        )
    )

    if coordinates:

        return coordinates

    coordinates = separate_coordinates(params)

    if coordinates:

        return coordinates

    # Ältere Apple-Karten-Links.

    coordinates = coordinates_from_params(
        params,
        ("ll",)
    )

    if coordinates:

        return coordinates

    # Explizit geteilte Kartenansichten.
    # Suchmittelpunkte werden nicht als Ziel verwendet.

    if (
        parsed.path.rstrip("/") == "/frame"
        or (
            parsed.path in ("", "/")
            and not any(
                params.get(key)
                for key in (
                    "query",
                    "q",
                    "address",
                    "name",
                    "place-id",
                    "auid"
                )
            )
        )
    ):

        coordinates = coordinates_from_params(
            params,
            ("center",)
        )

        if coordinates:

            return coordinates

    return None


def extract_coordinates(url):

    provider = get_provider(url)

    if provider == "google":

        return extract_google_coordinates(url)

    if provider == "apple":

        return extract_apple_coordinates(url)

    return None


# ============================================================
# ADRESSEN UND STANDORTBEZEICHNUNGEN
# ============================================================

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

    ignored_names = {
        "treffpunkt",
        "dropped pin",
        "markierter standort",
        "markierte position",
        "current location",
        "my location",
        "mein standort",
        "aktueller standort",
        "stecknadel",
        "pin"
    }

    for key in keys:

        for value in params.get(key, []):

            value = value.strip()

            if not value:

                continue

            if value.lower() in ignored_names:

                continue

            if value.startswith(
                ("http://", "https://")
            ):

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
                and name.lower() not in ignored_names
            ):

                return name[:500]

    return None


# ============================================================
# KURZLINKS UND WEITERLEITUNGEN
# ============================================================

async def resolve_url(url):

    timeout = aiohttp.ClientTimeout(
        total=REQUEST_TIMEOUT
    )

    visited = set()

    best_url = None

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=HEADERS,
        trust_env=False
    ) as session:

        for _ in range(MAX_REDIRECTS):

            validate_url(url)

            if url in visited:

                if best_url:

                    return best_url

                raise LocationError(
                    "Der Kartenlink enthält "
                    "eine Weiterleitungsschleife."
                )

            visited.add(url)

            coordinates = extract_coordinates(url)

            if coordinates:

                return url

            if extract_location_name(url):

                best_url = url

            try:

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

                            if best_url:

                                return best_url

                            raise LocationError(
                                "Die Weiterleitung ist ungültig."
                            )

                        target_url = urljoin(
                            str(response.url),
                            target
                        )

                        try:

                            target_url = normalize_redirect(
                                target_url
                            )

                        except LocationError:

                            logger.warning(
                                "Nicht unterstützte "
                                "Standortweiterleitung."
                            )

                            if best_url:

                                return best_url

                            raise LocationError(
                                "Der Kartendienst hat auf eine "
                                "nicht unterstützte Adresse "
                                "weitergeleitet."
                            )

                        coordinates = extract_coordinates(
                            target_url
                        )

                        if coordinates:

                            return target_url

                        if extract_location_name(target_url):

                            best_url = target_url

                        url = target_url

                        continue

                    if response.status >= 400:

                        if best_url:

                            return best_url

                        raise LocationError(
                            "Der Kartenlink konnte "
                            "nicht geöffnet werden."
                        )

                    final_url = str(response.url)

                    validate_url(final_url)

                    if (
                        extract_coordinates(final_url)
                        or extract_location_name(final_url)
                    ):

                        return final_url

                    if best_url:

                        return best_url

                    return final_url

            except (
                aiohttp.ClientError,
                TimeoutError
            ):

                if best_url:

                    return best_url

                raise

    if best_url:

        return best_url

    raise LocationError(
        "Der Kartenlink enthält "
        "zu viele Weiterleitungen."
    )


# ============================================================
# KARTENLINKS ERSTELLEN
# ============================================================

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
        "https://maps.apple.com/place?"
        + urlencode({
            "coordinate": f"{lat},{lon}",
            "name": "Treffpunkt"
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
        "https://maps.apple.com/search?"
        + urlencode({
            "query": name
        })
    )


def safe_display_url(url):

    return quote(
        url,
        safe=":/?&=%+#@!$,;~-._"
    )


# ============================================================
# HAUPTFUNKTION
# ============================================================

async def convert_location_url(url):

    url = extract_shared_url(url)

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
                timeout=TOTAL_TIMEOUT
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
                    "Der Kartenlink konnte nicht "
                    "eindeutig aufgelöst werden. "
                    "Bitte teile einen konkreten Standort "
                    "oder eine Adresse."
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
            "Bitte teile eine Adresse, "
            "einen Geschäftsstandort oder "
            "einen markierten Standort."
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
