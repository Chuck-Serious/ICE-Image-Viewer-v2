"""Demonstrationsrouten für die Rechte-Guards (TB-3, ADR-0003).

Diese Endpunkte enthalten **bewusst noch keine Bildverarbeitungslogik**:
Sie existieren, damit die Guards aus app.guards auf API-Ebene demonstrier-
und testbar sind (NoOp → 200 {"ok": true} bzw. 403/401). Die echte
EXIF-Verarbeitung (Rotate/Aufnahmedatum) folgt in TB-7 (ADR-0004).
"""

from fastapi import APIRouter, Depends

from app.guards import require_edit_capture_date, require_rotate

router = APIRouter(prefix="/api/images", tags=["Berechtigungen (Demonstration)"])


@router.post("/{path_rel:path}/rotate", dependencies=[Depends(require_rotate)])
def drehe_bild_noop(path_rel: str) -> dict:
    """Guard-Demonstration rotate: NoOp, gibt bei erteiltem Recht 200 zurück (TB-3).

    Die echten EXIF-Orientation-Mutationen an der Originaldatei folgen in
    TB-7; bis dahin zeigt dieser Endpunkt nur, dass der Guard greift.
    """
    return {"ok": True}


@router.post("/{path_rel:path}/capture-date",
             dependencies=[Depends(require_edit_capture_date)])
def setze_aufnahmedatum_noop(path_rel: str) -> dict:
    """Guard-Demonstration edit_capture_date: NoOp analog zu rotate (TB-3)."""
    return {"ok": True}
