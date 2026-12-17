import json
import logging
import os

from pathlib import Path


logger = logging.getLogger(__name__)


BASE_DIR = Path(
    os.getenv("AOM_DATA_DIR") or Path(__file__).resolve().parent
)

BASE_DIR.mkdir(parents=True, exist_ok=True)

STORAGE_FILE = BASE_DIR / "aom_events.json"

TEMP_FILE = BASE_DIR / "aom_events.json.tmp"


class AOMStorageError(Exception):
    pass


def load_events():

    if not STORAGE_FILE.exists():

        logger.info(
            "Keine vorhandenen Veranstaltungsdaten gefunden."
        )

        return {}

    try:

        with STORAGE_FILE.open(
            "r",
            encoding="utf-8"
        ) as file:

            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError(
                "Ungültiges Speicherformat."
            )

        if data.get("version") != 1:
            raise ValueError(
                "Unbekannte Speicherversion."
            )

        events = data.get("events")

        if not isinstance(events, dict):
            raise ValueError(
                "Ungültige Veranstaltungsdaten."
            )

        logger.info(
            "%s Veranstaltungen geladen.",
            len(events)
        )

        return events

    except (OSError, ValueError) as error:

        logger.exception(
            "Veranstaltungsdaten konnten nicht geladen werden."
        )

        raise AOMStorageError(
            "Die gespeicherten Veranstaltungsdaten "
            "konnten nicht geladen werden."
        ) from error


def save_events(events):

    data = {
        "version": 1,
        "events": events
    }

    try:

        with TEMP_FILE.open(
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=4
            )

            file.flush()
            os.fsync(file.fileno())

        os.replace(
            TEMP_FILE,
            STORAGE_FILE
        )

        logger.info(
            "%s Veranstaltungen gespeichert.",
            len(events)
        )

    except (OSError, TypeError, ValueError) as error:

        logger.exception(
            "Veranstaltungsdaten konnten nicht gespeichert werden."
        )

        raise AOMStorageError(
            "Die Veranstaltungsdaten konnten "
            "nicht gespeichert werden."
        ) from error
