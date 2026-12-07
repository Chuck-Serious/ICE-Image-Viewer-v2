"""Admin-Routen des Benutzerportals (TB-2, ADR-0003).

Vereinfachte Absicherung gemäß Ticket: statischer Vergleich des Headers
X-Admin-Token gegen settings.admin_token (timing-sicher); die eigentliche
Admin-Authentifizierung folgt in TB-3.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from app.deps import get_connection
from app.guards import require_admin as _guards_require_admin
from app.medienstamm import letzte_rescan_statistik
from app.routes_auth import normalisiere_email, sitzung_aus_cookie
from app.routes_web import statik_version, vorlagen
from app.schema import FLAG_COLUMNS
from app.security import generate_invite_code, invite_expiry, tokens_match


def require_admin(request: Request) -> None:
    """Gate: gültiger X-Admin-Token erforderlich (vereinfacht bis TB-3)."""
    supplied = request.headers.get("x-admin-token", "")
    settings = request.app.state.settings
    if not supplied or not tokens_match(supplied, settings.admin_token):
        raise HTTPException(status_code=401, detail="Ungültiger oder fehlender Admin-Token")


router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(require_admin)])


class EmailIn(BaseModel):
    """Body mit einer E-Mail-Adresse."""

    email: str


@router.get("/pending")
def liste_offene_anfragen(conn=Depends(get_connection)) -> dict:
    """Zeigt alle offenen Zugangsanfragen (pending) für den Admin."""
    zeilen = conn.execute(
        "SELECT id, email, requested_at, status FROM pending_requests"
        " WHERE status = 'pending' ORDER BY requested_at"
    ).fetchall()
    return {"items": [dict(z) for z in zeilen]}


@router.post("/approve")
def approve_freigeben(payload: EmailIn, conn=Depends(get_connection)) -> dict:
    """Gibt eine E-Mail frei und erzeugt einen weitergebenden Einösecode (ADR-0003).

    Existiert eine pending_request, wird sie auf 'approved' gesetzt. Der
    Benutzer wird benötigt, damit der Code direkt an ein Konto gebunden
    ist (Flags zunächst 0; der Admin vergibt Rechte via /admin/users-Nachtrag
    oder direkten DB-Update später).
    """
    email = normalisiere_email(payload.email)
    if not email:
        raise HTTPException(status_code=422, detail="E-Mail fehlt")

    conn.execute(
        "UPDATE pending_requests SET status = 'approved'"
        " WHERE email = ? AND status = 'pending'",
        (email,),
    )

    benutzer = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if benutzer is None:
        moment = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, moment),
        )
        benutzer_id = cursor.lastrowid
    else:
        benutzer_id = benutzer["id"]

    code = generate_invite_code()
    erstellt = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (code, benutzer_id, erstellt.isoformat(), invite_expiry(erstellt).isoformat()),
    )
    conn.commit()
    return {"email": email, "code": code}


# ══════════════ Admin-Panel-SEITE (TB-19a, Issue #19, W0.4) ══════════════
#
# Eigener Router, weil der obige API-Router PREFIX-seitig den Header-Gate
# require_admin (X-Admin-Token, serverseitige Automatisierung) trägt –
# die Panel-Seite verwendet hingegen die REGULÄRE Sitzung des Portals
# (Gerätetoken-Cookie, aufgelöst via sitzung_aus_cookie; KEINE zweite
# Session-Art, W0.4: „gleiche Auth-Infrastruktur“).
#
# KONVENTIONS-ENTSCHEID TB-19a (dokumentiert, Issue #19):
# - keine/ungültige Session  → 303 Redirect auf '/' (Anmeldemaske).
#   Begründung: Für eine BROWSER-Seite ist der Redirect das Pendant zum
#   401 der API – der FE-Handler (viewer.js) landet bei 401 ohnehin auf
#   der Anmeldemaske; wir ersparen ihm den Umweg über einen JSON-Fehler.
# - gültige Session, is_admin = 0 → 404 mit DEMSELBEN Körper wie eine
#   unbekannte Route ({'detail': 'Not Found'}). Begründung: Issue-Konvention
#   „keine Infoleak – gleiche Antwort wie unbekannte Route“: Nicht-Admins
#   erfahren weder Existenz noch Status des Panels. (Eine bloße 403 würde
#   dagegen verraten, dass /admin existiert.) Die Guards-Konvention 401/403
#   (guards.require_admin) bleibt für die API-Endpoints unverändert.
panel_router = APIRouter(include_in_schema=False)


@panel_router.get("/admin", response_class=HTMLResponse)
def panel_grundgeruest(request: Request, conn=Depends(get_connection)):
    """Admin-Panel als leerer Wirt (TB-19a): Kopf, Navigation, Slots.

    Den konkreten Kriterienentscheid (Redirect vs. 404 vs. 403) siehe
    Modulkommentar oberhalb von panel_router.
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        return RedirectResponse(url="/", status_code=303)
    if not sitzung["is_admin"]:
        raise HTTPException(status_code=404, detail="Not Found")
    return vorlagen.TemplateResponse(
        request=request,
        name="admin.html",
        context={"statik_v": statik_version()},
    )


# ══════════ Betriebsbereich-API (TB-19e, Issue #23, W0.5) ══════════
#
# EIGENER Router, bewusst getrennt vom Header-Gate-API-Router oben UND
# vom Panel-Seiten-Router: Der Betriebsbereich spricht die REGULÄRE
# Portal-Sitzung an (Gerätetoken-Cookie) und borgt deshalb den
# sessionbasierten Admin-Guard aus app.guards (401 ohne/ungültige
# Session, 403 für Nicht-Admins — bestehende Guards, ADR-0003; bewusst
# ALIAS-importiert, weil dieses Modul bereits den X-Admin-Token-Gate
# require_admin trägt). Keine Umbenennungen, eigener Abschnitt für den
# Serien-Merge mit TB-19b (dieselbe Datei, anderes Thema).
#
# Der Rescan selbst läuft WEITERHIN über den existierenden Endpoint
# POST /api/admin/rescan (routes_catalog, guarded_rescan-Kern) — hier
# entsteht KEIN zweiter Mutationspfad (ADR-0012). Nur die Status-
# Ablesezelle ist neu.
betrieb_router = APIRouter(
    prefix="/api/admin/betrieb",
    tags=["Admin"],
    dependencies=[Depends(_guards_require_admin)],
)


@betrieb_router.get("/status")
def betriebsstatus(request: Request) -> dict:
    """Watcher-Livezustand + letzte RESCAN_STATISTIK (TB-19e, Issue #23).

    - watcher_status: 1:1-Durchreichung von app.state.medien_watcher
      (.status: 'aktiv'/'medienstamm-fehlt'/'degradiert-watchdog-fehlt'/
      'gestoppt', Objektmodell app/medien_watcher.py). Fehlte das State-
      Attribut (entartete Testaufbauten), antwortet 'unbekannt'.
    - letztes_rescan: Snapshot aus dem App-nahen Cache im guarded_rescan-
      Kern (app.medienstamm.letzte_rescan_statistik — KEIN Log-Parse),
      None solange kein Lauf erfolgte.
    """
    watcher = getattr(request.app.state, "medien_watcher", None)
    return {
        "watcher_status": (
            watcher.status if watcher is not None else "unbekannt"
        ),
        "letztes_rescan": letzte_rescan_statistik(),
    }


class NewUserIn(BaseModel):
    """Body von POST /admin/users (Voreintrag mit Flags, ADR-0003)."""

    email: str
    download: bool = False
    upload: bool = False
    rotate: bool = False
    mark_private: bool = False
    edit_description: bool = False
    edit_capture_date: bool = False
    is_admin: bool = False


@router.post("/users", status_code=201)
def lege_benutzer_an(payload: NewUserIn, conn=Depends(get_connection)) -> dict:
    """Trägt einen Benutzer vorab mit Flags ein und erzeugt seinen Einösecode (ADR-0003).

    Dies ist der Weg „Admin hinterlegt E-Mails vorab“: Der Account existiert
    ab sofort mit seinen Flags, erst die Einlösung des Codes legt ein Gerät an.
    """
    email = normalisiere_email(payload.email)
    if not email:
        raise HTTPException(status_code=422, detail="E-Mail fehlt")
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise HTTPException(status_code=409, detail="E-Mail bereits hinterlegt")

    flag_werte = {flag: int(getattr(payload, flag)) for flag in FLAG_COLUMNS}
    spalten = ",".join(FLAG_COLUMNS)
    platzhalter = ",".join("?" * len(FLAG_COLUMNS))
    cursor = conn.execute(
        f"INSERT INTO users (email, {spalten}, is_admin, created_at)"
        f" VALUES (?, {platzhalter}, ?, ?)",
        (email, *flag_werte.values(), int(payload.is_admin),
         datetime.now(timezone.utc).isoformat()),
    )

    code = generate_invite_code()
    erstellt = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (code, cursor.lastrowid, erstellt.isoformat(), invite_expiry(erstellt).isoformat()),
    )
    conn.commit()
    return {"email": email, "code": code}
