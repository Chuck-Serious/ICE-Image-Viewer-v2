"""Nutzerzustand-Routen: Gesehen/Favorit & Bulk-State (TB-6, ADR-0006, SPEC 5).

Endpoints:
- POST /api/images/{path_rel}/seen      → UPSERT in image_views
- POST /api/images/{path_rel}/favorite  → Toggle {favorited: bool}
- GET  /api/views/state?paths=a,b,c     → Zustands-Mapping für die FE-Later
- POST /api/views/state                 → Bulk-Variante mit JSON-Body

Authentifizierung: das Gerätetoken-Cookie wird über den Thin Wrapper in
app/current_user_helper.py aufgelöst (Wiederverwendung von
routes_auth.sitzung_aus_cookie, TB-3-Vereinheitlichung vorbehalten).
Ohne gültiges Token: 401.
"""

import sqlite3
from typing import Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlite3 import Connection

from app.current_user_helper import aktueller_nutzer_oder_401
from app.deps import get_connection
from app.views_state import (
    BULK_LIMIT,
    ensure_views_schema,
    image_id_fuer_pfad,
    markiere_gesehen,
    nutzerzustand_bulk,
    schalte_favorit_um,
)

router = APIRouter(prefix="/api", tags=["Nutzerzustand"])


def _verbindung(request: Request,
                conn: Connection = Depends(get_connection)) -> Connection:
    """deps.get_connection mit Row-Zugriff; legt die views-Tabellen an.

    Idempotent (CREATE IF NOT EXISTS) und damit billig genug pro Request –
    so existieren image_views/favorites auch, bevor der erste Schreibzugriff
    erfolgt ist.
    """
    conn.row_factory = sqlite3.Row
    ensure_views_schema(conn)
    return conn


def _bild_oder_404(conn: Connection, path_rel: str) -> int:
    """images.id des aktiven Bildes; unbekannt/weich gelöscht → 404."""
    bild_id = image_id_fuer_pfad(conn, path_rel)
    if bild_id is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")
    return bild_id


def _pfade_validieren(pfade: Sequence[str]) -> list[str]:
    """Duplikate raus, Reihenfolge halten, Deckel prüfen (>500 → 422)."""
    eindeutig = list(dict.fromkeys(pfade))
    if len(eindeutig) > BULK_LIMIT:
        raise HTTPException(
            status_code=422,
            detail=f"Zu viele Pfade: maximal {BULK_LIMIT} erlaubt",
        )
    return eindeutig


@router.post("/images/{path_rel:path}/seen")
def bild_gesehen(
    path_rel: str,
    request: Request,
    conn: Connection = Depends(_verbindung),
) -> dict:
    """Markiert das Bild für den Cookie-Nutzer als gesehen (UPSERT, ADR-0006).

    Wiederholte Aufrufe schreiben viewed_at fort – keine Duplikatzeile.
    """
    sitzung = aktueller_nutzer_oder_401(request, conn)
    bild_id = _bild_oder_404(conn, path_rel)
    markiere_gesehen(conn, sitzung["id"], bild_id)
    conn.commit()
    return {"status": "ok"}


@router.post("/images/{path_rel:path}/favorite")
def bild_favorit(
    path_rel: str,
    request: Request,
    conn: Connection = Depends(_verbindung),
) -> dict:
    """Toggle-Favorit pro Benutzer; antwortet mit dem neuen Zustand."""
    sitzung = aktueller_nutzer_oder_401(request, conn)
    bild_id = _bild_oder_404(conn, path_rel)
    favorisiert = schalte_favorit_um(conn, sitzung["id"], bild_id)
    conn.commit()
    return {"favorited": favorisiert}


class PathsIn(BaseModel):
    """Body der POST-Bulk-Variante des State-Endpunkts."""

    paths: list[str]


@router.get("/views/state")
def zustand_per_query(
    request: Request,
    paths: str = Query(description="Komma-getrennte path_rel-Liste"),
    conn: Connection = Depends(_verbindung),
) -> dict:
    """Zustand (seen/favorited/privat/viewed_at) pro Pfad für den Cookie-Nutzer."""
    sitzung = aktueller_nutzer_oder_401(request, conn)
    pfade = _pfade_validieren([p.strip() for p in paths.split(",")])
    return nutzerzustand_bulk(conn, sitzung["id"], pfade, ist_admin=bool(sitzung["is_admin"]))


@router.post("/views/state")
def zustand_per_bulk(
    payload: PathsIn,
    request: Request,
    conn: Connection = Depends(_verbindung),
) -> dict:
    """Bulk-Variante mit JSON-Body (FE-Later); Deckel 500 → 422."""
    sitzung = aktueller_nutzer_oder_401(request, conn)
    pfade = _pfade_validieren([p.strip() for p in payload.paths])
    return nutzerzustand_bulk(conn, sitzung["id"], pfade, ist_admin=bool(sitzung["is_admin"]))
