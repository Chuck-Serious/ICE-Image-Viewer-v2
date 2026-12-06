"""Bildindex – API-Routen (TB-4, ADR-0006, SPEC 3.1/5).

Endpoints:
- GET  /api/albums                     → Albenliste mit Bildzahl
- GET  /api/albums/{name}/images       → gepagete Bilderliste (keine Thumbs,
                                         ADR-0006: Paging/Lazy Loading)
- GET  /api/images/{path_rel:path}     → Datei ausliefern (plain serving;
                                         kurzlebige signierte URLs = TB-5)
- POST /api/admin/rescan               → synchroner Scan+Ingest, Statistik

Pfadsicherheit: Es wird ausschliesslich ein exakter Treffer im Index
verwendet (path_rel = Schlüssel lt. ADR-0006). Index-Einträge entstehen
nur aus scan_images (relativ, POSIX, ohne '..'-Segmente); Werte mit
'..'/Absolut-Pfaden finden daher keinen Treffer und liefern 404 —
zusätzlich ist eine Defense-in-Depth-Prüfung gegen Path-Traversal
implementiert.
"""

import os
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlite3 import Connection

from app.catalog import (
    ensure_schema,
    get_active_image,
    ingest,
    list_albums,
    list_images_page,
)
from app.config import Settings, load_config
from app.db import open_database
from app.media_scan import scan_images

router = APIRouter(prefix="/api", tags=["Bildindex"])

#: page_size-Deckel laut Ticket (max 200), Default 50.
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 200

#: Canonical MIME-Types fuer die zugelassenen Foto-Extensions (SPEC 3.1).
_MIME_BY_EXTENSION = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def get_settings(request: Request) -> Settings:
    """Settings aus der App-Instanz nehmen (create_app hinterlegt sie dort)."""
    settings = getattr(request.app.state, "settings", None)
    return settings if settings is not None else load_config()


def _connection(settings: Settings = Depends(get_settings)) -> Iterator[Connection]:
    """Request-scoped SQLite-Verbindung (WAL), sauber geschlossen."""
    conn = open_database(settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


@router.get("/albums")
def alle_alben(conn: Connection = Depends(_connection)) -> list[dict]:
    """Alle Alben mit Bildzahl (weich geloeschte Bilder zaehlen nicht mit)."""
    return list_albums(conn)


@router.get("/albums/{name}/images")
def album_bilder(
    name: str,
    page: int = Query(default=1, ge=1, description="Seitennummer ab 1"),
    page_size: int = Query(
        default=PAGE_SIZE_DEFAULT, ge=1, description="Seitengroesse (max 200)"
    ),
    conn: Connection = Depends(_connection),
) -> dict:
    """Gepagete Bilderliste eines Albums; Seite hinter dem Ende -> leere Liste."""
    if page_size > PAGE_SIZE_MAX:
        page_size = PAGE_SIZE_MAX  # still kapppen, Meta zeigt den effektiven Wert
    return list_images_page(conn, name, page, page_size)


@router.get("/images/{path_rel:path}")
def bilddatei(
    path_rel: str,
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
):
    """Bild-Datei ausliefern; 404 bei fehlendem, unsicheren oder geloeschtem Eintrag."""
    eintrag = get_active_image(conn, path_rel)
    if eintrag is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")

    if not _ist_pfadsicher(path_rel):
        raise HTTPException(status_code=404, detail="Ungueltiger Pfad")

    datei = os.path.join(settings.media_path, *path_rel.split("/"))
    if not os.path.isfile(datei):
        raise HTTPException(status_code=404, detail="Datei fehlt auf dem Datentraeger")

    extension = os.path.splitext(path_rel)[1].lower()
    media_type = _MIME_BY_EXTENSION.get(extension, "application/octet-stream")
    return FileResponse(datei, media_type=media_type)


def _ist_pfadsicher(path_rel: str) -> bool:
    """Defense in Depth: kein '..', kein absoluter Pfad, keine Backslashes."""
    if not path_rel or path_rel.startswith("/") or "\\" in path_rel:
        return False
    teile = path_rel.split("/")
    if any(t in ("", ".", "..") for t in teile):
        return False
    return True


@router.post("/admin/rescan")
def rescan(
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Synchroner Scan+Ingest; Statistik {added, updated, deleted_soft}."""
    if not os.path.isdir(settings.media_path):
        raise HTTPException(
            status_code=500,
            detail=f"Bildstamm nicht erreichbar: {settings.media_path}",
        )
    ensure_schema(conn)
    scan = scan_images(settings.media_path)
    statistik = ingest(scan, conn, root=settings.media_path)
    conn.commit()
    return statistik
