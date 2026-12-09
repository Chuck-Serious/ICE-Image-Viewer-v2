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

Rechte: Require-Guards aus app.guards (TB-3) als Dependencies – damit
greifen 401/403 VOR der Body-Validierung (Kontrakt der
Demonstrationsrouten); der Admin-Bypass von ADR-0003 gilt automatisch.

Fehlerfaelle (TB-23d, Issue #29): Mutations-Fehler kommen als
ExifMutationsFehler MIT stabilem Code aus exif_ops und werden auf
eigene HTTP-Status + strukturierten Koerper gemappt:

  medium_readonly → 403    medium_full → 507    mutation_failed → 500

Koerper: {"detail": {code, key, platzhalter:{pfad}}} — `key`/`platzhalter`
im Antwortvertrag von app.i18n.fehlertext (FE rendert den Text aus der
aktiven Sprachdatei); `code` ist der stabile Maschinencode.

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
from app.datum_sync import OFFEN
from app.db import open_database
from app.guards import require_flag
from app.i18n import fehlertext

router = APIRouter(prefix="/api", tags=["EXIF-Mutation"])

#: Fehlercode → HTTP-Status (TB-23d, Issue #29): ordentlicher Status je
#: Fall — readonly als Zustandsverweigerung (403), Volllaufen als
#: Ressourcenproblem (507 Insufficient Storage), alles Weitere als
#: Serversache (500).
FEHLER_STATUS = {
    exif_ops.CODE_MEDIUM_READONLY: 403,
    exif_ops.CODE_MEDIUM_FULL: 507,
    exif_ops.CODE_MUTATION_FAILED: 500,
}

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


def _mutations_fehler_antwort(fehler: exif_ops.ExifMutationsFehler, path_rel: str) -> HTTPException:
    """Stabiler Code → ordentlicher Status + i18n-Antwortvertrag (TB-23d).

    `key`/`platzhalter` stammen aus app.i18n.fehlertext (NUR Key +
    Platzhalter — den Text rendert allein das FE aus der aktiven
    Sprachdatei); `code` ist der stabile Maschinencode daneben.
    """
    return HTTPException(
        status_code=FEHLER_STATUS[fehler.code],
        detail={
            **fehlertext(f"fehler.{fehler.code}", {"pfad": path_rel}),
            "code": fehler.code,
        },
    )


def _frische_mtime(conn: Connection, path_rel: str, datei: str, *,
                   datum_offen: bool = False) -> None:
    """Hält images.mtime nach erfolgreicher Mutation aktuell.

    Nur ein UPDATE der mtime-Spalte: weder Insert noch Soft-Delete-Regeln
    von catalog werden beruehrt (die Datei ist unverändert dieselbe).

    ``datum_offen`` (#41 Teil B): der capture-date-Pfad setzt in DEMSEL-
    BEN UPDATE (also in derselben Tx — kein zweiter Commit dazwi-
    schen) das Datums-Sync-Flag auf OFFEN — der Nachtlauf dreht die
    Richtung DB→Datei wieder auf (OFFEN), wobei der Ingest des Nacht-
    laufs dank mtime-Bump die frisch geschriebene Datei zuerst liest
    (DB.aufgenommen wird je Dateistand) und der anschließende Sync-
    Schrieb nur ACKt.
    """
    try:
        stand = os.stat(datei).st_mtime
    except OSError:
        return  # Datei zwischenzeitlich verschwunden – Index bleibt, Scan regelt

    if datum_offen:
        conn.execute(
            "UPDATE images SET mtime = ?, datum_synchro = ?"
            " WHERE path_rel = ?",
            (stand, OFFEN, path_rel),
        )
    else:
        conn.execute("UPDATE images SET mtime = ? WHERE path_rel = ?", (stand, path_rel))
    conn.commit()


@router.post("/images/{path_rel:path}/rotate")
def rotate(
    path_rel: str,
    nutzlast: RotateIn,
    request: Request,
    sitzung=Depends(require_flag("rotate")),  # 401/403 VOR Body-Validierung
    conn: Connection = Depends(_connection),
) -> dict:
    """Schreibt die gewünschte EXIF-Orientation in die Originaldatei (ADR-0004).

    200 → {ok, cache_buster, new_orientation}: der cache_buster erzwingt
    den Bild-Reload beim Client. exiftool-Fehler werden als 500 mit
    stderr-Auszug sichtbar (ADR-0004: Fehlerfälle UI-sichtbar).
    """
    ziel = _aktive_bilddatei(conn, request, path_rel)

    orientation = RICHTUNG_ZU_ORIENTATION[nutzlast.direction]
    try:
        exif_ops.set_orientation(ziel, orientation)
    except exif_ops.ExifMutationsFehler as fehler:
        raise _mutations_fehler_antwort(fehler, path_rel) from fehler
    except RuntimeError as fehler:
        # Alt-Naht (TB-7): unbehandelnde Wrapper-Fehler bleiben als 500
        # mit stderr-Auszug sichtbar — der Code-Weg liegt darueber.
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
    sitzung=Depends(require_flag("edit_capture_date")),  # 401/403 VOR Validierung
    conn: Connection = Depends(_connection),
) -> dict:
    """Setzt Aufnahmedatum (DateTimeOriginal + CreateDate, ADR-0004).

    200 → {ok, cache_buster, applied:'YYYY:MM:dd HH:MM:SS'}; invalide
    ISO-Eingaben → 422, bevor irgendetwas geschrieben wird.
    """
    ziel = _aktive_bilddatei(conn, request, path_rel)

    try:
        zeitpunkt = datetime.fromisoformat(nutzlast.datetime)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="datetime muss ISO-8601 sein (z.B. 2024-03-05T12:34:56)"
        )

    try:
        exif_ops.set_datetime_original(ziel, zeitpunkt)
    except exif_ops.ExifMutationsFehler as fehler:
        raise _mutations_fehler_antwort(fehler, path_rel) from fehler
    except RuntimeError as fehler:
        raise HTTPException(status_code=500, detail=str(fehler)) from fehler

    _frische_mtime(conn, path_rel, ziel, datum_offen=True)
    return {
        "ok": True,
        "cache_buster": int(time.time()),
        "applied": zeitpunkt.strftime(exif_ops.DATUMSFORMAT),
        # TB-7b (#37): ISO-Wert parallel zum Indexfeld — FE haelt die
        # Metadaten-Zone ohne Rescan konsistent (item.aufgenommen).
        "aufgenommen": zeitpunkt.isoformat(),
    }
