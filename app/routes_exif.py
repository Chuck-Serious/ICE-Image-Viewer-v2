"""EXIF-Mutations-Routen (TB-7, ADR-0004): Rotation und Aufnahmedatum.

Endpoints:
- POST /api/images/{path_rel}/rotate        {direction: cw90|cw180|cw270|normal}
- POST /api/images/{path_rel}/capture-date  {datetime: 'YYYY-MM-DDTHH:MM:SS'}

Regeln laut ADR-0004:
- Rotation schreibt den EXIF-Orientation-Tag in die ORIGINALDATEI
  (exiftool, kein Pixel-Drehen, keine Sicherungskopien).
- Das Aufnahmedatum ist mutierbar; DateTimeOriginal und CreateDate
  werden konsistent gesetzt (beide Tags, ADR-0004).
- Nach jeder Mutation antwortet der Endpunkt mit einem cache_buster
  (Epochensekunden) – Clients laden das Bild neu (Cloudflare-Praxis
  aus v0.1).

Rechte: eigene schlanke Pruefung am Endpunkt (TB-7); der Cookie-Nutzer
wird über die bestehende TB-2-Aufloesung (sitzung_aus_cookie) bestimmt,
die Flags kommen direkt aus der users-Zeile. Vereinheitlichung mit
TB-3 ist dokumentiert nachzuholen.

Pfadsicherheit: Adressierbar ist ausschließlich, was als aktiver
path_rel-Eintrag im images-Index steht (Schlüssel laut ADR-0006) –
'..'/Absolute/Backslashes finden folglich keinen Treffer → 404;
zusätzlich läuft eine Defense-in-Depth-Prüfung (wie routes_catalog).
"""

import os
import time
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlite3 import Connection, Row

from app import exif_ops
from app.catalog import get_active_image
from app.db import open_database
from app.routes_auth import sitzung_aus_cookie

router = APIRouter(prefix="/api", tags=["EXIF-Mutation"])

#: Ticket-Richtungen → exiftool-Orientation-Werte (Legacy-Konvention, ADR-0004).
RICHTUNG_ZU_ORIENTATION = {
    "cw90": "Rotate 90 CW",
    "cw180": "Rotate 180",
    "cw270": "Rotate 270 CW",
    "normal": "Horizontal (normal)",
}

Richtung = Literal["cw90", "cw180", "cw270", "normal"]


class RotateIn(BaseModel):
    """Body von POST .../rotate."""

    direction: Richtung


class CaptureDateIn(BaseModel):
    """Body von POST .../capture-date (ISO-Zeit, z.B. 2024-03-05T12:34:56)."""

    datetime: str


def _settings(request: Request):
    """Injizierte Settings der App-Instanz (Konstruktor-Injektion, TB-2)."""
    return request.app.state.settings


def _connection(request: Request):
    """Request-scoped SQLite-Verbindung (WAL, Row-Zugriff), sauber geschlossen."""
    conn = open_database(_settings(request).db_path)
    conn.row_factory = Row
    try:
        yield conn
    finally:
        conn.close()


def _ist_pfadsicher(path_rel: str) -> bool:
    """Defense in Depth: kein '..', kein absoluter Pfad, keine Backslashes.

    Zusaetzlich zum Index-Lookup (gleiche Pruefung wie routes_catalog).
    """
    if not path_rel or path_rel.startswith("/") or "\\" in path_rel:
        return False
    teile = path_rel.split("/")
    return not any(t in ("", ".", "..") for t in teile)


def _aktive_bilddatei(conn: Connection, request: Request, path_rel: str) -> str:
    """Index-Treffer + Plausibilität + Existenz → absoluter Dateipfad.

    Alle Verletzungen führen zu 404 (kein Information-Leak über die
    Unterscheidung 'gibt es nicht' vs. 'darfst du nicht sehen').
    """
    if not _ist_pfadsicher(path_rel):
        raise HTTPException(status_code=404, detail="Ungültiger Pfad")
    if get_active_image(conn, path_rel) is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")
    datei = os.path.join(_settings(request).media_path, *path_rel.split("/"))
    if not os.path.isfile(datei):
        raise HTTPException(status_code=404, detail="Datei fehlt auf dem Datenträger")
    return datei


def _cookie_nutzer_mit_flag(request: Request, conn: Connection, flag: str):
    """Löst das Cookie auf und verlangt ein Flag (eigene thin-Prüfung, TB-7).

    Ohne gültiges Gerätetoken → 401, ohne Flag → 403 (SPEC 2.2: Flags
    pro Benutzer).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")
    if not sitzung[flag]:
        raise HTTPException(
            status_code=403, detail=f"Flag '{flag}' fehlt für diesen Benutzer"
        )
    return sitzung


def _frische_mtime(conn: Connection, path_rel: str, datei: str) -> None:
    """Hält images.mtime nach erfolgreicher Mutation aktuell.

    Nur ein UPDATE der mtime-Spalte: weder Insert noch Soft-Delete-Regeln
    von catalog werden beruehrt (die Datei ist unverändert dieselbe).
    """
    try:
        stand = os.stat(datei).st_mtime
    except OSError:
        return  # Datei zwischenzeitlich verschwunden – Index bleibt, Scan regelt
    conn.execute("UPDATE images SET mtime = ? WHERE path_rel = ?", (stand, path_rel))
    conn.commit()


@router.post("/images/{path_rel:path}/rotate")
def rotate(
    path_rel: str,
    nutzlast: RotateIn,
    request: Request,
    conn: Connection = Depends(_connection),
) -> dict:
    """Schreibt die gewünschte EXIF-Orientation in die Originaldatei (ADR-0004).

    200 → {ok, cache_buster, new_orientation}: der cache_buster erzwingt
    den Bild-Reload beim Client. exiftool-Fehler werden als 500 mit
    stderr-Auszug sichtbar (ADR-0004: Fehlerfälle UI-sichtbar).
    """
    _cookie_nutzer_mit_flag(request, conn, "rotate")
    ziel = _aktive_bilddatei(conn, request, path_rel)

    orientation = RICHTUNG_ZU_ORIENTATION[nutzlast.direction]
    try:
        exif_ops.set_orientation(ziel, orientation)
    except RuntimeError as fehler:
        raise HTTPException(status_code=500, detail=str(fehler)) from fehler

    _frische_mtime(conn, path_rel, ziel)
    return {
        "ok": True,
        "cache_buster": int(time.time()),
        "new_orientation": exif_ops.get_orientation(ziel),
    }


@router.post("/images/{path_rel:path}/capture-date")
def capture_date(
    path_rel: str,
    nutzlast: CaptureDateIn,
    request: Request,
    conn: Connection = Depends(_connection),
) -> dict:
    """Setzt Aufnahmedatum (DateTimeOriginal + CreateDate, ADR-0004).

    200 → {ok, cache_buster, applied:'YYYY:MM:dd HH:MM:SS'}; invalide
    ISO-Eingaben → 422, bevor irgendetwas geschrieben wird.
    """
    _cookie_nutzer_mit_flag(request, conn, "edit_capture_date")
    ziel = _aktive_bilddatei(conn, request, path_rel)

    try:
        zeitpunkt = datetime.fromisoformat(nutzlast.datetime)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="datetime muss ISO-8601 sein (z.B. 2024-03-05T12:34:56)"
        )

    try:
        exif_ops.set_datetime_original(ziel, zeitpunkt)
    except RuntimeError as fehler:
        raise HTTPException(status_code=500, detail=str(fehler)) from fehler

    _frische_mtime(conn, path_rel, ziel)
    return {
        "ok": True,
        "cache_buster": int(time.time()),
        "applied": zeitpunkt.strftime(exif_ops.DATUMSFORMAT),
    }
