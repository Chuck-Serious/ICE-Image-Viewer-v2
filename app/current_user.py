"""Aktuellen Benutzer aus dem Gerätetoken-Cookie auflösen (TB-5).

Duplikatarm gehalten: Die Auflösung delegiert an ``sitzung_aus_cookie``
(app.routes_auth, TB-2) – derselbe Token-Hash-Lookup über die
devices-Tabelle, keine kopierte Mechanik.

Vereinheitlichungsstelle (kompositorischer Hinweis TB-5): Zur Zeit
existieren drei parallele Resolver (dieses Modul TB-5, TB-3s
app/guards.aktueller_benutzer, TB-6s app/current_user_helper). Sobald
TB-3 seine Guard-Dependencies in app/deps.py verankert, konsolidieren
alle drei dorthin; dieser Modul ist dafür der TB-5-seitige Point-of-
Convergence und sollte dann durch den gemeinsamen Deps-Import ersetzt
werden.
"""

from fastapi import Request

from app.routes_auth import sitzung_aus_cookie
from app.schema import FLAG_COLUMNS


def aktueller_benutzer(request: Request, conn) -> dict | None:
    """Löst das Gerätetoken-Cookie zu einem Benutzerkontext auf – oder None.

    Liefert user_id, email, is_admin und die Flag-Belegung; anonyme
    Anfragen (ohne/gültiges Cookie) ergeben None ( analogue /auth/me).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        return None
    return {
        "user_id": sitzung["id"],
        "email": sitzung["email"],
        "is_admin": bool(sitzung["is_admin"]),
        "flags": {flag: bool(sitzung[flag]) for flag in FLAG_COLUMNS},
    }


def sichtkontext(request: Request, conn) -> tuple[int | None, bool]:
    """Listen-Filterkontext: (betrachter_id, ist_admin) bzw. (None, False)."""
    benutzer = aktueller_benutzer(request, conn)
    if benutzer is None:
        return None, False
    return benutzer["user_id"], benutzer["is_admin"]
