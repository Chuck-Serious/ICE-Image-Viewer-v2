"""Admin-Panel-Grundgerüst (TB-19a, Issue #19, Wellen-Spec W0.4).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) GET /admin ohne/ungültige Session → Redirect zur Anmeldemaske
    (303 → '/'; KONVENTIONS-ENTSCHEID TB-19a: Für eine Browser-Seite ist
    ein Redirect das Pendant zum 401 der API – der FE-Handler landet bei
    401 ohnehin auf der Anmeldemaske. Dokumentiert in routes_admin.py.)
(2) GET /admin mit gültiger NICHT-Admin-Session → 404, Antwortkörper
    BYTE-IDENTISCH zur unbekannten Route (Konvention „keine Infoleak“:
    die Existenz des Panels wird Nicht-Admins nicht verraten – Issue #19).
(3) GET /admin mit Admin-Session → 200, Template rendert (Header,
    Navigation mit Platzhalter-Items, Inhaltsslots für TB-19b–g).
(4) Anmeldemaske (viewer.html, vor-anmeldung-Zustand): Panel-Button wird
    SERVERSEITIG conditional gerendert – genau dann, wenn eine gültige
    Admin-Session vorliegt; ohne Session steht er NICHT im HTML
    (kein FE-JS-Trick, Wellen-Spec W0.4).

Strategie: echter FastAPI-Server via TestClient, echte Temp-SQLite und
per Cookie gesetzte echte Gerätetokens (Konstruktor-Injektion wie in
test_web_ui.py); kein Mocking.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token


EMAIL_ADMIN = "chefin@example.org"
EMAIL_NORMAL = "nutzer@example.org"

#: Marker des Panel-Wirts (admin.html, leerer Wirt für TB-19b/19e/19g):
MARKER_PANEL = (
    "<!DOCTYPE html>",
    "Administration",
)


def baue_app(verzeichnis) -> TestClient:
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def client(tmp_path):
    """Standard-Client mit isolierter DB."""
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def seed_nutzer(db_pfad, email: str, *, is_admin: bool = False) -> int:
    """Legt Benutzer direkt in der DB an; gibt die user_id zurück."""
    conn = sqlite3.connect(db_pfad)
    try:
        flags = {"download": 0, "upload": 0, "rotate": 0, "mark_private": 0,
                 "edit_description": 0, "edit_capture_date": 0}
        namen = ", ".join(["email", *flags.keys(), "is_admin", "created_at"])
        platzhalter = ", ".join(["?"] * (len(flags) + 3))
        cur = conn.execute(
            f"INSERT INTO users ({namen}) VALUES ({platzhalter})",
            [email, *flags.values(), int(is_admin),
             "2026-12-07T10:00:00+00:00"],
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def gerät_anlegen(db_pfad, user_id: int, token: str):
    """Device-Zeile mit Klartext-Token erzeugen (Cookie = Klartext, DB = Hash)."""
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-07T10:00:00+00:00"
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (user_id, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def als_angemeldet(client: TestClient, email: str, *, is_admin: bool, token: str):
    """Seedet Benutzer+Gerät und legt den Session-Cookie auf den Client."""
    uid = seed_nutzer(client.app.state.settings.db_path, email, is_admin=is_admin)
    gerät_anlegen(client.app.state.settings.db_path, uid, token)
    client.cookies.set(COOKIE_NAME, token)


# ────────────────────────────── Seam (1): ohne/ungültige Session ──────────


def test_admin_ohne_session_redirected_zur_anmeldemaske(client):
    """GET /admin ganz ohne Cookie → 303 Redirect auf '/' (Anmeldemaske)."""
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].rstrip("/") == ""
    # redirect_slashes-Falle: '/' mit leerem Path-Suffix normalisieren.


def test_admin_mit_ungueltiger_session_redirected_auch(client):
    """GET /admin mit ungültigem (unbekanntem) Token → ebenfalls 303 → '/'.

    Gleiches Tor wie „gar kein Cookie“: Es bleibt kein Unterschied, ob
    eine Sitzung abgelaufen ist oder nie bestand (keine Infoleak-Fein-
    unterscheidung, konsistent mit sitzung_aus_cookie → None → Redirect).
    """
    client.cookies.set(COOKIE_NAME, "niemals-ausgestellt")
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].rstrip("/") == ""


# ──────────────────────── Seam (2): Nicht-Admin (Infoleak-Konvention) ─────


def test_admin_nicht_admin_404_identisch_zu_unbekannter_route(client):
    """Gültige Session OHNE is_admin → 404; der Antwortkörper muss dem
    einer tatsächlich unbekannten Route entsprechen (Issue #19: Konvention
    „gleiche Antwort wie unbekannte Route“, keine Existenz-Rückschlüsse)."""
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")

    resp = client.get("/admin")
    unknown = client.get("/diese/route/gibt/es/nicht")
    assert resp.status_code == 404
    assert resp.json() == unknown.json(), (
        "Panel-404 unterscheidet sich von der unbekannten Route (Infoleak)")
    assert resp.json() == {"detail": "Not Found"}


def test_admin_nicht_admin_kein_panel_markup(client):
    """Nicht-Admin sieht nirgends Panel-Bedienelemmente: weder 404-Body
    (kein HTML-Teaser) noch einen Button auf der Anmeldemaske."""
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "leerzustand-panel-link" not in root_resp.text


# ────────────────────────────── Seam (3): Admin-Session ───────────────────


def test_admin_mit_admin_session_200_rendered_wirt(client):
    """Gültige Admin-Session → 200 text/html; der Wirt trägt DOCTYPE,
    Kopf 'Administration' und Navigations-Platzhalter (Benutzer/Betrieb/
    Logo, TB-19b/19e/19g) plus Inhaltsslots mit stabilen Element-IDs."""
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

    resp = client.get("/admin")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    for marker in MARKER_PANEL:
        assert marker in resp.text, f"Fehlender Panel-Marker: {marker}"
    for nav in ("Benutzer", "Betrieb", "Logo"):
        assert nav in resp.text, f"Nav-Platzhalter fehlt: {nav}"
    # Empty Slots für die Folge-Tickets (stabile Hooks, TB-19b/f/g):
    for slot_id in ("slot-benutzer", "slot-betrieb", "slot-logo"):
        assert f'id="{slot_id}"' in resp.text, f"Inhaltsslot fehlt: {slot_id}"
    # i18n-Vormerkung wie im viewer.js-Konvent (TEXTE-Keys kommen TB-23a):
    assert "TODO(i18n)" in resp.text


# ──────────────────── Seam (4): Conditional Panel-Button (Anmeldemaske) ───


def test_anmeldemaske_panel_button_genau_bei_admin_session(client):
    """viewer.html trägt den Panel-Button GENAU DANN serverseitig, wenn
    eine Admin-Session vorgelegt wird – ohne Session fehlt er vollständig
    im HTML (conditional render, kein JS-Trick; Wellen-Spec W0.4)."""
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

    mit = client.get("/")
    assert mit.status_code == 200
    assert 'id="leerzustand-panel-link"' in mit.text, (
        "Anmeldemaske rendert den Panel-Button bei Admin-Session nicht")
    assert 'href="/admin"' in mit.text
    # POLISH 0.8: die TODO(i18n)-Vormerkung der TB-19a-Zeit ist GELÖST —
    # das Label wird im Bootstrap aus admin.nav.zum_panel gesetzt; der
    # Template-Text bleibt als Pre-i18n-Fallback stehen.
    assert "Administration öffnen" in mit.text, (
        "Panel-Link ohne Fallback-Beschriftung")

    # Derselbe Server, AUFGEBEBENE Session (kein Cookie): kein Button.
    client.cookies.delete(COOKIE_NAME)
    ohne = client.get("/")
    assert ohne.status_code == 200
    assert "leerzustand-panel-link" not in ohne.text, (
        "Panel-Button leckt in die anonyme Anmeldemaske")


def test_admin_panel_traegt_direkten_logout(client):
    """User-Befund 09.12. (Finding 1): Im Panel braucht es einen DIREKTEN
    Abmeldeweg (nav-abmelden → POST /auth/logout → Anmeldemaske), damit
    auch bei totem Medien-Pfad die Verwaltung verlassen werden kann."""
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

    resp = client.get("/admin")
    assert resp.status_code == 200
    assert 'id="nav-abmelden"' in resp.text, (
        "Panel-Navigation ohne direkten Abmelde-Einstieg")
    assert 'href="/auth/logout"' in resp.text or '"/auth/logout"' in resp.text, (
        "Abmelde-Handler ruft /auth/logout nicht")
