# ICE Image Viewer v2 – Produktions-Image (TB-1, ADR-0008)
# Hinweis: nicht automatisch gebaut (Disk/Budget); Build: `docker build -t ice-image-viewer:v2 .`
FROM python:3.14-slim

# exiftool ist fuer Rotation/Aufnahmedatum-Pflicht (ADR-0004)
RUN apt-get update \
    && apt-get install -y --no-install-recommends exiftool \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Abhaengigkeiten zuerst kopieren -> besserer Layer-Cache
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Nur die Anwendung, keine Tests/dev-Abhaengigkeiten ins Image
COPY app ./app
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /app/data /app/images

ENV MEDIA_PATH=/app/images \
    DB_PATH=/app/data/viewer.sqlite3 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000

# Entrypoint prueft das Start-Gate und exec'd dann uvicorn (Signal-Weiterleitung)
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
