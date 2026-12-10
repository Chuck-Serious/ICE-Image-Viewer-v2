"""Betriebsbereich im Admin-Panel (TB-19e, Issue #23, Wellen-Spec W0.5).

Abgedeckte Nahtstellen (Seams) des Tickets:

(A) GET /api/admin/betrieb/status — Watcher-Livezustand (Quelle:
    app.state.medien_watcher.status, Objektmodell app/medien_watcher.py)
    plus letzte RESCAN_STATISTIK aus dem App-nahen Cache (KEIN
    Log-Parse; der Cache sitzt im guarded_rescan-Kern, app/medienstamm,
    weil dort der alleinige Mutationspfad aller drei Herkünfte läuft).
(B) Admin-Guards der bestehenden Infrastruktur: ohne/ungültige Session
    401, gültige Nicht-Admin-Session 403 (guards.require_admin, ADR-0003).
(C) Rescan-Lauf: existierendes POST /api/admin/rescan wird weiter-
    verwendet (KEIN neuer Mutationspfad, ADR-0012); im Test synchron
    mit Stub über medienstamm.scan_images/ingest gefahren — der reale
    guarded_rescan-Kern läuft dadurch MIT und füllt den Statistik-Cache.
(D) Panel-Markup (admin.html, slot-betrieb): Watcher-Status-Zeile,
    Rescan-Button, Statistik-Block mit stabilen Element-IDs; render-on-
    load via fetch des Status-Endpoints (Auto-Refresh bewusst KEIN Ziel).

Strategie: echter FastAPI-Server via TestClient, echte Temp-SQLite,
per Cookie gesetzte echte Gerätetokens (Muster aus test_admin_panel.py);
die Scan-Seite wirdeterministisch gestubbt, der Kern läuft echt.
"""

import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import APP_VERSION, Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token


EMAIL_ADMIN = "chefin@example.org"
EMAIL_NORMAL = "nutzer@example.org"


@pytest.fixture()
def client_factory():
    """App-Bauer mit injizierten Test-Settings (isolierter Stamm + DB)."""
    verzeichnisse = {}

    def baue(medienstamm_existiert: bool):
        import pathlib
        import tempfile

        wurzel = pathlib.Path(tempfile.mkdtemp())
        medien = wurzel / "images"
        if medienstamm_existiert:
            medien.mkdir(parents=True)
        settings = Settings(
            media_path=str(medien),
            db_path=str(wurzel / "viewer.sqlite3"),
            admin_token="test-admin-token",
            cookie_secure=False,
        )
        kunde = TestClient(create_app(settings=settings))
        verzeichnisse[id(kunde)] = wurzel
        return kunde

    yield baue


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
            "INSERT INTO devices (user_id, token_hash, label, created_at,"
            " last_seen_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def als_angemeldet(client: TestClient, email: str, *, is_admin: bool,
                   token: str):
    """Seedet Benutzer+Gerät und legt den Session-Cookie auf den Client."""
    uid = seed_nutzer(client.app.state.settings.db_path, email,
                      is_admin=is_admin)
    gerät_anlegen(client.app.state.settings.db_path, uid, token)
    client.cookies.set(COOKIE_NAME, token)


def cache_leeren(monkeypatch):
    """Setzt den Statistik-Cache im Kern auf 'noch kein Lauf' zurück.

    Isolations-Seam: der Cache lebt prozessweit im Modul (auch die
    übrigen Testdateien rescannen); Aussagen wie 'noch None' müssen
    daher von einem LEEREN Cache ausgehen. monkeypatch stellt danach
    automatisch den Zustand des jeweiligen Tests wieder her."""
    from app import medienstamm

    monkeypatch.setattr(medienstamm, "_LETZTE_STATISTIK", None)


# ─────────────── Seam (B): Admin-Guards am Status-Endpoint ────────────────


def test_status_ohne_session_401(client_factory):
    """GET /api/admin/betrieb/status ohne Gerätetoken → 401 (bestehender
    guards.require_admin-Konvent, ADR-0003)."""
    with client_factory(medienstamm_existiert=True) as client:
        resp = client.get("/api/admin/betrieb/status")
        assert resp.status_code == 401


def test_status_nicht_admin_403(client_factory):
    """Gültige Session OHNE is_admin → 403 'Keine Berechtigung: admin'
    (bestehender Admin-Guard, Issue #23 AC)."""
    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_NORMAL, is_admin=False,
                       token="tok-nutzer")
        resp = client.get("/api/admin/betrieb/status")
        assert resp.status_code == 403
        assert "admin" in resp.json()["detail"]


# ─────────────────── Seam (A): Watcher-Status-Pfade ───────────────────────


def test_status_zeigt_medienstamm_fehlt(client_factory, monkeypatch):
    """Ohne Bildstamm meldet der Watcher nach dem Lifespan-Start
    'medienstamm-fehlt' (app/medien_watcher.STATUS_MEDIENSTAMM_FEHLT);
    der Panel-Endpoint reicht den Livezustand 1:1 durch."""
    from app import medien_watcher

    cache_leeren(monkeypatch)
    with client_factory(medienstamm_existiert=False) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        resp = client.get("/api/admin/betrieb/status")
        assert resp.status_code == 200
        koerper = resp.json()
        assert koerper["watcher_status"] == (
            medien_watcher.STATUS_MEDIENSTAMM_FEHLT)
        # Ohne gelaufenen Rescan noch keine Statistik bekannt:
        assert koerper["letztes_rescan"] is None


def test_status_zeigt_aktiv_nach_start_abgleich(client_factory,
                                                monkeypatch, tmp_path):
    """Mit vorhandenem Stamm läuft der Start-/Nachhol-Abgleich (debounced
    im Watcher-Worker); der Watcher geht in 'aktiv' und die Start-
    Statistik erscheint im Panel (Herkunft 'watcher', Vorzug App-Cache
    statt Log-Parse). Zeitraffer: Debounce auf Momentwerte gekürzt,
    BEVOR der Lifespan startet (Konstruktor-Parametrik, ADR-0012)."""
    import time as time_mod

    from app import medien_watcher
    from app import medienstamm

    monkeypatch.setattr(medienstamm, "scan_images", lambda pfad: [])

    cache_leeren(monkeypatch)
    medien = tmp_path / "images"
    medien.mkdir(parents=True)
    settings = Settings(
        media_path=str(medien),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    app = create_app(settings=settings)
    app.state.medien_watcher.debounce_sekunden = 0.05

    with TestClient(app) as client:
        assert (client.app.state.medien_watcher.status
                == medien_watcher.STATUS_AKTIV)
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

        # Start-Abgleich feuert debounced im Worker-Thread — kurz warten,
        # bis der Cache die Watcher-Statistik führt (begrenztes Polling):
        frist = time_mod.monotonic() + 5.0
        statistik = None
        while time_mod.monotonic() < frist:
            statistik = medienstamm.letzte_rescan_statistik()
            if statistik is not None:
                break
            time_mod.sleep(0.05)

        koerper = client.get("/api/admin/betrieb/status").json()
        assert koerper["watcher_status"] == medien_watcher.STATUS_AKTIV
        assert statistik is not None, "Start-Abgleich füllte den Cache nicht"
        assert statistik["herkunft"] == "watcher"
        assert statistik["added"] == 0  # leerer (aber existenter) Stamm



# ──────────────── Seam (C): Rescan-Lauf synchron mit Stub ─────────────────


def test_rescan_stub_laeuft_synchron_und_fuellt_statistik(
        client_factory, monkeypatch):
    """POST /api/admin/rescan (existierender Endpoint, WIEDERVERWENDET)
    läuft synchron durch den REALen guarded_rescan-Kern; nur die teure
    Scan/Ingest-Seite ist gestubbt. Danach zeigt der Status-Endpoint die
    frische RESCAN_STATISTIK (added/updated/deleted_soft) aus dem Cache.
    """
    from app import medienstamm

    def fake_scan(media_path):
        return []

    def fake_ingest(gescannt, conn, root):
        return {"added": 3, "updated": 1, "deleted_soft": 2}

    monkeypatch.setattr(medienstamm, "scan_images", fake_scan)
    monkeypatch.setattr(medienstamm, "ingest", fake_ingest)

    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

        antwort = client.post("/api/admin/rescan")
        assert antwort.status_code == 200
        assert antwort.json() == {"added": 3, "updated": 1,
                                  "deleted_soft": 2}

        koerper = client.get("/api/admin/betrieb/status").json()
        statistik = koerper["letztes_rescan"]
        assert statistik["added"] == 3
        assert statistik["updated"] == 1
        assert statistik["deleted_soft"] == 2
        assert statistik["herkunft"] == "serve"
        assert statistik["zeitpunkt"]  # ISO-Zeitstempel vorhanden


def test_kern_cacht_statistik_beiden_herkuenften(monkeypatch, tmp_path):
    """Unit: guarded_rescan cacht die Statistik für JEDE gültige Herkunft
    (serve/watcher/cli) — Quelle der Panel-Anzeige ist der Kern selbst,
    nicht ein Log-Parse."""

    from app import medienstamm

    monkeypatch.setattr(medienstamm, "scan_images", lambda pfad: [])
    monkeypatch.setattr(
        medienstamm, "ingest",
        lambda gescannt, conn, root: {"added": 7, "updated": 0,
                                      "deleted_soft": 0})

    ziele = medienstamm.Medienziele(
        media_path=str(tmp_path), db_path=str(tmp_path / "kv.sqlite3"))
    for herkunft in sorted(medienstamm.MEDINSTAMM_HERKUENSTE):
        ergebnis = medienstamm.guarded_rescan(ziele, herkunft)
        assert ergebnis == {"added": 7, "updated": 0, "deleted_soft": 0}
        cache = medienstamm.letzte_rescan_statistik()
        assert cache["herkunft"] == herkunft
        assert cache["added"] == 7


def test_kern_kein_cache_bei_fehlendem_stamm(monkeypatch, tmp_path):
    """Skip-Fall (Stamm fehlt → None): der Cache wird NICHT mit einer
    alten Statistik verfälscht — er bleibt unverändert stehen (der
    Panel-Zustand 'medienstamm-fehlt' kommt ohnehin vom Watcher)."""
    from app import medienstamm

    monkeypatch.setattr(medienstamm, "scan_images", lambda pfad: [])
    monkeypatch.setattr(
        medienstamm, "ingest",
        lambda gescannt, conn, root: {"added": 1, "updated": 0,
                                      "deleted_soft": 0})
    ziele_da = medienstamm.Medienziele(
        media_path=str(tmp_path), db_path=str(tmp_path / "kv.sqlite3"))
    medienstamm.guarded_rescan(ziele_da, "cli")

    fehlend = tmp_path / "nichda"
    ziele_fehlt = medienstamm.Medienziele(
        media_path=str(fehlend), db_path=str(tmp_path / "kv.sqlite3"))
    assert medienstamm.guarded_rescan(ziele_fehlt, "cli") is None

    cache = medienstamm.letzte_rescan_statistik()
    assert cache["herkunft"] == "cli"  # unverändert, NICHT geleert/verfälscht


# ──────────────────── Seam (D): Panel-Markup (slot-betrieb) ───────────────


MARKER_BETRIEB = (
    'id="betrieb-watcher-status"',
    'id="betrieb-rescan-button"',
    'id="betrieb-rescan-laeuft"',
    'id="betrieb-rescan-fehler"',
    'id="betrieb-rescan-statistik"',
    'id="betrieb-stat-added"',
    'id="betrieb-stat-updated"',
    'id="betrieb-stat-deleted-soft"',
    'id="betrieb-stat-herkunft"',
    'id="betrieb-stat-zeitpunkt"',
)


def test_panel_rendert_betriebsbereich_marker(client_factory):
    """Admin-Panel rendert den Betriebsbereich: Statuszeile, Rescan-
    Button, Statistikblock (render-on-load) — plus aktiviertes Nav-Item
    'Betrieb' (TB-19a-Platzhalter wird wahr)."""
    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        html = client.get("/admin").text
        for marker in MARKER_BETRIEB:
            assert marker in html, f"Betreiberbereich-Marker fehlt: {marker}"
        # Nav-Item aktiviert (kein disabled mehr; S6a: Hash-Reiter-Form):
        nav_tag = re.search(r'<a [^>]*id="nav-betrieb"[^>]*>', html)
        assert nav_tag, "Nav-Item 'Betrieb' fehlt"
        assert 'href="#/betrieb"' in nav_tag.group(0)
        assert "disabled" not in nav_tag.group(0)
        # Render-on-load: Script fragt den Status-Endpoint beim Laden:
        assert '/api/admin/betrieb/status' in html
        assert '"/api/admin/rescan"' in html  # Button feuert existierenden Endpoint
        # Alle vier Watcher-Zustände des Objektmodells sind im FE gemappt
        # (aktiv/medienstamm-fehlt/degradiert-watchdog-fehlt/gestoppt):
        for zustand in ("aktiv", "medienstamm-fehlt",
                        "degradiert-watchdog-fehlt", "gestoppt"):
            assert zustand in html, f"Watcher-Zustand unmapped: {zustand}"
        # Platzhalter-Policy TB-23: FE-Texte vormerken als i18n-Keys mit
        # Namensraum admin.betrieb.* (Key + Params, Umsetzung TB-23a/d):
        assert "TODO(i18n)" in html
        assert "admin.betrieb." in html
        # Statistik-Startzustand: verborgen, bis Daten vorliegen
        # (render-on-load vom Status-Endpoint, kein Phantom-0er-Block):
        statistik_block = html[html.index('id="betrieb-rescan-statistik"') - 60:]
        statistik_block = statistik_block[:statistik_block.index("</dl>")]
        assert "hidden" in statistik_block.split(">")[0]


# ════════════════ POLISH 0.8: Versionszeile im Betriebsbereich ════════════════


def test_betriebsbereich_zeigt_app_version(client_factory):
    """POLISH 0.8: Der Betriebsbereich trägt eine Versionszeile — Wert aus
    der zentralen APP_VERSION (app/config.py), via panel_grundgeruest-
    Kontext in admin.html gerendert (id betrieb-version)."""
    kunde = client_factory(True)
    with kunde:
        als_angemeldet(kunde, EMAIL_ADMIN, is_admin=True, token="tok-admin")

        resp = kunde.get("/admin")
        assert resp.status_code == 200
        zeile = re.search(
            r'<strong id="betrieb-version">([^<]*)</strong>', resp.text)
        assert zeile, "Versionszeile fehlt im Betriebsbereich"
        assert zeile.group(1) == APP_VERSION
