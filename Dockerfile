FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AOM_DATA_DIR=/data \
    TZ=Europe/Berlin

WORKDIR /app

# Abhängigkeiten zuerst installieren (besseres Layer-Caching)
COPY requirements.txt .
# tzdata: Zeitzonendaten für ZoneInfo("Europe/Berlin") im schlanken Image
RUN pip install -r requirements.txt tzdata

# Bot-Code
COPY *.py ./

# Nicht als root laufen; /data hält die Event-Datei (aom_events.json)
RUN useradd --create-home --uid 1000 aom \
    && mkdir -p /data \
    && chown aom:aom /data

USER aom

VOLUME ["/data"]

CMD ["python", "main.py"]
