"""Privat-Markierung & Sichtbarkeit (TB-5, ADR-0006, SPEC 3.5).

Semantik laut ADR-0006: Eine Privat-Markierung ist GLOBAL (nicht pro
Benutzer). Sichtbar ist ein privates Bild ausschließlich für Admin und
den MARKIERER; Entmarkieren dürfen Admin oder der Markierer selbst.

Dokumentierte Vereinfachung (TB-5): ``private_marks`` hat
PRIMARY KEY(image_id) und ``marked_by`` trägt den LETZTEN Markierer
(UPDATE bei erneuter Markierung). Historische Markierungen werden
nicht gespeichert – „mehrere Nutzer markieren nacheinander“ endet
damit definiert beim aktuell Verantwortlichen.

Die Sichtbarkeit in Listen (list_albums / list_images_page) ist in
app/catalog.py implementiert (JOIN über image_id); dieses Modul stellt
DDL-nahe Hilfen, die Rechteeinordnung und die API-Endpunkte bereit.
 """

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel  # noqa: F401  (Symmetrie zu anderen Routenmodulen)

from app.catalog import ensure_schema, get_active_image
from app.current_user import aktueller_benutzer
from app.deps import get_connection

router = APIRouter(prefix="/api", tags=["Privat-Markierung"])


def _jetzt_iso() -> str:
    """UTC-Zeitstempel im ISO-Format (Form wie catalog._jetzt_iso)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def markierung_fuer_bild(conn, image_id: int) -> int | None:
    """marked_by der Privat-Markierung zu einem Bild – oder None.

    (Umfangreicher Schutz nicht nötig: Tabelle exists per ensure_schema.)
    """
    zeile = conn.execute(
        "SELECT marked_by FROM private_marks WHERE image_id = ?", (image_id,)
    ).fetchone()
    return None if zeile is None else zeile[0]


def darf_bild_sehen(
    conn,
    image_id: int,
    betrachter_id: int | None,
    ist_admin: bool,
) -> bool:
    """Ehrliche Blickregel (ADR-0006): Admin oder aktueller Markierer.

    Unmarkierte Bilder sind oeffentlich (jede Session, auch anonym);
    private Bilder sieht nur der Admin und der aktuelle Markierer.
    """
    markierer = markierung_fuer_bild(conn, image_id)
    if markierer is None:
        return True
    return ist_admin or markierer == betrachter_id


def _benutzer_oder_401(request: Request, conn) -> dict:
    """Sessionpflicht: ohne gültiges Gerätetoken 401 (Mechanik wie /auth/me)."""
    benutzer = aktueller_benutzer(request, conn)
    if benutzer is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")
    return benutzer


def _aktives_bild_id(conn, path_rel: str) -> int:
    """Bild-ID zum aktiven (nicht weich gelöschten) Indextreffer – sonst 404."""
    zeile = conn.execute(
        "SELECT id FROM images WHERE path_rel = ? AND deleted_at IS NULL",
        (path_rel,),
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")
    return zeile[0]


@router.post("/images/{path_rel:path}/private")
def als_privat_markieren(
    path_rel: str,
    request: Request,
    conn=Depends(get_connection),
) -> dict:
    """Markiert ein Bild als privat (Flag ``mark_private`` bzw. Admin nötig).

    200 bei Erfolg, 403 ohne Recht, 404 bei unbekanntem/soft-gelöschtem
    Pfad. Erneutes Markieren setzt den Markierer neu (letzter Markierer
    zählt, siehe Moduldocstring).
    """
    benutzer = _benutzer_oder_401(request, conn)
    if not (benutzer["is_admin"] or benutzer["flags"]["mark_private"]):
        raise HTTPException(status_code=403, detail="Flag mark_private erforderlich")

    ensure_schema(conn)
    bild_id = _aktives_bild_id(conn, path_rel)
    conn.execute(
        "INSERT INTO private_marks (image_id, marked_by, marked_at)"
        " VALUES (?, ?, ?)"
        " ON CONFLICT(image_id) DO UPDATE SET"
        " marked_by = excluded.marked_by, marked_at = excluded.marked_at",
        (bild_id, benutzer["user_id"], _jetzt_iso()),
    )
    conn.commit()
    return {"path_rel": path_rel, "privat": True}


@router.delete("/images/{path_rel:path}/private")
def privat_entmarkieren(
    path_rel: str,
    request: Request,
    conn=Depends(get_connection),
) -> dict:
    """Hebt eine Privat-Markierung auf: Admin oder Markierer selbst.

    200 bei Erfolg (auch idempotent, wenn gar nicht markiert), 403 für
    fremde Nutzer, 404 bei unbekanntem Pfad.
    """
    benutzer = _benutzer_oder_401(request, conn)
    ensure_schema(conn)
    bild_id = _aktives_bild_id(conn, path_rel)

    markierer = markierung_fuer_bild(conn, bild_id)
    if markierer is not None and not (
        benutzer["is_admin"] or markierer == benutzer["user_id"]
    ):
        raise HTTPException(
            status_code=403, detail="Entmarkieren: nur Admin oder Markierer"
        )

    if markierer is not None:
        conn.execute("DELETE FROM private_marks WHERE image_id = ?", (bild_id,))
        conn.commit()
    return {"path_rel": path_rel, "privat": False}
