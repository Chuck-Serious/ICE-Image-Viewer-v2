"""Rechte-Guards als FastAPI-Dependencies (TB-3, ADR-0003, SPEC §2).

Jeder Guard ist eine Dependency-Factory über einem Flag bzw. dem Admin-
Schalter: Er löst das Gerätetoken-Cookie zum Benutzer auf (wiederverwendet
aus routes_auth.sitzung_aus_cookie – keine zweite Auth-Mechanik), liest die
Flags frisch pro Request aus der DB und entscheidet:

- kein/ungültiges Gerätetoken  → 401 „Kein gültiges Gerätetoken“
- Flag = 0                     → 403 „Keine Berechtigung: <flag>“

**Vereinbarung Admin-Bypass (ADR-0003):** ``is_admin = 1`` impliziert
sämtliche Flags **wirksam**, auch wenn die jeweilige Spalte 0 steht – der
Administrator darf alles tun, ohne dass seine Flag-Spalten gepflegt werden
müssen. Wirksam-gespiegelt gilt der Bypass auch in :func:`user_flags`,
damit das Frontend ausgegraute Bedienelemente (SPEC §2.4) korrekt berechnet.
"""

import sqlite3
from typing import Callable

from fastapi import Depends, HTTPException, Request

from app.deps import get_connection
from app.routes_auth import sitzung_aus_cookie
from app.schema import FLAG_COLUMNS


def aktueller_benutzer(request: Request, conn) -> sqlite3.Row:
    """Löst das Gerätetoken-Cookie zur Sitzung (Benutzer + Gerät) auf.

    Generalisierte Form des Resolvers aus TB-2: kein gültiges Token → 401;
    gültig → die joined Zeile aus devices/users (sqlite3.Row).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")
    return sitzung


def require_flag(flag: str) -> Callable[..., object]:
    """Dependency-Factory: prüft das benannte Flag beim aktuellen Benutzer.

    Args:
        flag: Eine der Flag-Spalten aus app.schema.FLAG_COLUMNS. Ein
            unbekanntes Flag failt bewusst hart beim Aufbau der App
            (Tippfehler sollen beim Starten explodieren, nicht im Request).
    """
    if flag not in FLAG_COLUMNS:
        raise ValueError(f"Unbekanntes Flag: {flag} (bekannt: {FLAG_COLUMNS})")

    def guard_beruecksichtige_flag(
        request: Request,
        conn=Depends(get_connection),
    ) -> sqlite3.Row:
        """Guard: liefert die Sitzung oder wirft 401/403 (ADR-0003)."""
        benutzer = aktueller_benutzer(request, conn)
        if benutzer["is_admin"] or benutzer[flag]:
            return benutzer
        raise HTTPException(status_code=403, detail=f"Keine Berechtigung: {flag}")

    return guard_beruecksichtige_flag


def require_admin(
    request: Request,
    conn=Depends(get_connection),
) -> sqlite3.Row:
    """Guard für den Admin-Schalter: is_admin = 1 erforderlich (ADR-0003).

    Prüft das is_admin-Flag des **angemeldeten Benutzers** (Gerätetoken-
    Cookie) und ist zu unterscheiden vom Header-Gate require_admin in
    app.routes_admin, das den X-Admin-Token gegen settings.admin_token
    prüft (serverseitige Automatisierung vs. eingeloggter Person).
    """
    benutzer = aktueller_benutzer(request, conn)
    if benutzer["is_admin"]:
        return benutzer
    raise HTTPException(status_code=403, detail="Keine Berechtigung: admin")


def user_flags(benutzer) -> dict[str, bool]:
    """Wirksame Flags eines Benutzers serialisiert fürs Frontend (TB-3, ADR-0003).

    Liest ausschließlich die übergebenen DB-Werte – bewusst zustandslos, das
    Frontend bekommt dieselben effektiv geltenden Werte wie die Guards
    (inkl. Admin-Bypass). Seit TB-8 dient sie auch der /auth/me-Antwort,
    damit das Filmstreifen-UI (ADR-0005 „ausgrauen statt verstecken“)
    exakt die Guard-Sicht erhält.
    """
    if benutzer["is_admin"]:
        return {flag: True for flag in FLAG_COLUMNS}
    return {flag: bool(benutzer[flag]) for flag in FLAG_COLUMNS}


#: Fertig konfigurierte Guards – je einen pro Flag-Spalte (ADR-0003):
require_download = require_flag("download")
require_upload: Callable[..., object] = require_flag("upload")
require_rotate: Callable[..., object] = require_flag("rotate")
require_mark_private: Callable[..., object] = require_flag("mark_private")
require_edit_description: Callable[..., object] = require_flag("edit_description")
require_edit_capture_date: Callable[..., object] = require_flag("edit_capture_date")

__all__ = [
    "aktueller_benutzer",
    "require_flag",
    "require_admin",
    "require_download",
    "require_upload",
    "require_rotate",
    "require_mark_private",
    "require_edit_description",
    "require_edit_capture_date",
    "user_flags",
]
