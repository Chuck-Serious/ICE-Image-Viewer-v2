"""Timer-Ensure-Tripel im Betriebsbereich (TB-19f, Issue #24).

Abgedeckte Nahtstellen (Seams) des Tickets:

(A) Drei Endpunkte am BESTEHENDEN betrieb_router (Prefix
    /api/admin/betrieb): POST /timer/aktivieren (Units →
    ~/.config/systemd/user/, daemon-reload, enable --now),
    POST /timer/deaktivieren (disable --now, Unit-Dateien BLEIBEN
    liegen), GET /timer (is-enabled + is-active + list-timers mit
    geparstem nächsten Lauf).
(B) Subprocess-Vertrag: AUFRUFE ALS LIST-ARGV im User-Kontext
    (systemctl --user), NIEMALS shell=True; Aktivierung läuft ÜBERS
    PANEL, kein sudo nirgends (argv-Shape-Test + Quelltext-Test).
(C) Fehlercontainment: Unit fehlt / systemd nicht erreichbar /
    gestoertes subprocess → STRUKTURIERTE Fehlerantwort (Key +
    Platzhalter nach TB-23-Policy), App-Crash unmöglich.
(D) Admin-Guards: ohne/ungültige Session 401, Nicht-Admin 403
    (bestehender guards.require_admin am betrieb_router, ADR-0003).

Strategie: echter FastAPI-Server via TestClient, echte Temp-SQLite,
per Cookie gesetzte echte Gerätetokens (Muster test_betriebsbereich.py);
subprocess.run wird gemockt und protokolliert sämtliche argv-Shapes.
"""

import pathlib
import re
import subprocess
import tempfile

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token

EMAIL_ADMIN = "chefin@example.org"
EMAIL_NORMAL = "nutzer@example.org"

UNIT_TIMER = "ice-viewer-rescan.timer"
UNIT_SERVICE = "ice-viewer-rescan.service"


@pytest.fixture()
def client_factory():
    """App-Bauer mit injizierten Test-Settings (isolierter Stamm + DB)."""
    def baue():
        wurzel = pathlib.Path(tempfile.mkdtemp())
        medien = wurzel / "images"
        medien.mkdir(parents=True)
        settings = Settings(
            media_path=str(medien),
            db_path=str(wurzel / "viewer.sqlite3"),
            admin_token="test-admin-token",
            cookie_secure=False,
        )
        return TestClient(create_app(settings=settings))

    return baue


def seed_nutzer(db_pfad, email: str, *, is_admin: bool = False) -> int:
    import sqlite3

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
    import sqlite3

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
    uid = seed_nutzer(client.app.state.settings.db_path, email,
                      is_admin=is_admin)
    gerät_anlegen(client.app.state.settings.db_path, uid, token)
    client.cookies.set(COOKIE_NAME, token)


def completed(returncode: int, stdout: str = "", stderr: str = ""):
    """completed_process aufgebaut wie das echte subprocess.Product."""
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


# ────────────────── Seam (B): subprocess-Vertrag / argv-Shape ─────────────


SYSTEMCTL_SHAPES = [
    # Aktivieren (Unit-Transport geschieht per shutil, NICHT per systemctl):
    (["daemon-reload"], []),
    (["enable", "--now", UNIT_TIMER], []),
    # Deaktivieren (Unit-Dateien bleiben bewusst liegen):
    (["disable", "--now", UNIT_TIMER], []),
    # Status-Dreiklang:
    (["is-enabled", UNIT_TIMER], []),
    (["is-active", UNIT_TIMER], []),
    (["list-timers", "--no-legend", UNIT_TIMER], []),
]


def test_aktivieren_argv_shape_list_argv_ohne_shell(client_factory,
                                                    monkeypatch, tmp_path):
    """POST /timer/aktivieren ruft systemctl --user ALS LIST-ARGV auf
    (daemon-reload, dann enable --now); NIEMALS shell=True (KW-Argument
    fehlt im Aufruf UND taucht im Quelltext nirgends auf)."""
    from app import routes_admin

    aufrufe: list[list[str]] = []
    kw_protokoll: list[dict] = []

    def fake_run(argv, **kwarg):
        aufrufe.append(list(argv))
        kw_protokoll.append(dict(kwarg))
        return completed(0)

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)
    monkeypatch.setattr(
        routes_admin, "_UNIT_DEPLOY_VERZEICHNIS",
        tmp_path / "deploy", raising=False)
    monkeypatch.setattr(
        routes_admin, "_UNIT_INSTALL_VERZEICHNIS",
        tmp_path / "install", raising=False)
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / UNIT_SERVICE).write_text("[Service]\n")
    (tmp_path / "deploy" / UNIT_TIMER).write_text("[Timer]\n")

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post("/api/admin/betrieb/timer/aktivieren")

    assert antwort.status_code == 200
    erwartet = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", UNIT_TIMER],
    ]
    assert aufrufe == erwartet, f"argv-Shape verwackelt: {aufrufe}"
    for kwarg in kw_protokoll:
        assert "shell" not in kwarg, (
            "shell=True wäre die Sicherheitsscharte (Issue-AC)")
    # Der Vertrag gilt IM GANZEN Modul, nicht nur im glücklichen Lauf:
    quelltext = pathlib.Path(routes_admin.__file__).read_text("utf-8")
    assert "shell=True" not in quelltext


def test_deaktivieren_argv_shape(client_factory, monkeypatch, tmp_path):
    """POST /timer/deaktivieren: genau EIN systemctl --user disable --now
    als LIST-ARGV; Unit-Dateien BLEIBEN liegen (nichts wird gelöscht)."""
    from app import routes_admin

    aufrufe: list[list[str]] = []

    def fake_run(argv, **kwarg):
        aufrufe.append(list(argv))
        return completed(0)

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)
    deploy = tmp_path / "deploy"
    install = tmp_path / "install"
    deploy.mkdir()
    deploy.joinpath(UNIT_SERVICE).write_text("[Service]\n")
    deploy.joinpath(UNIT_TIMER).write_text("[Timer]\n")
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", deploy,
                        raising=False)
    monkeypatch.setattr(routes_admin, "_UNIT_INSTALL_VERZEICHNIS", install,
                        raising=False)

    # Vorher installieren, damit der Test die Fortbestand-Behauptung tragen kann:
    routes_admin._units_installieren()
    assert install.joinpath(UNIT_TIMER).exists()

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post("/api/admin/betrieb/timer/deaktivieren")

    assert antwort.status_code == 200
    assert aufrufe == [["systemctl", "--user", "disable", "--now", UNIT_TIMER]]
    # Unit-Dateien blieben liegen (Issue-AC):
    assert install.joinpath(UNIT_TIMER).exists()
    assert install.joinpath(UNIT_SERVICE).exists()


def test_status_drei_abfragen_argv_shape(client_factory, monkeypatch):
    """GET /timer fragt is-enabled + is-active + list-timers (--no-legend)
    ab — die Seams, aus denen Panel-Status und nächster Lauf gespeist werden."""
    from app import routes_admin

    aufrufe: list[list[str]] = []

    def fake_run(argv, **kwarg):
        aufrufe.append(list(argv))
        if "is-enabled" in argv:
            return completed(0, "enabled\n")
        if "is-active" in argv:
            return completed(0, "active\n")
        return completed(0, "Mo 2026-12-08 03:30:00 CET 9h …\n")

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        client.get("/api/admin/betrieb/timer")

    assert aufrufe == [
        ["systemctl", "--user", "is-enabled", UNIT_TIMER],
        ["systemctl", "--user", "is-active", UNIT_TIMER],
        ["systemctl", "--user", "list-timers", "--no-legend", UNIT_TIMER],
    ]


# ─────────────── Seam (A): Happy-Pfade + Status-Ausprägungen ──────────────


def test_aktivieren_transportiert_units(client_factory, monkeypatch,
                                        tmp_path):
    """Aktivieren kopiert BEIDE TB-14-Units (deploy/) nach
    ~/.config/systemd/user/ (Test DIRS: gemockte Pfade)."""
    from app import routes_admin

    monkeypatch.setattr(routes_admin.subprocess, "run",
                        lambda argv, **kwarg: completed(0))
    deploy = tmp_path / "deploy"
    install = tmp_path / "install"
    deploy.mkdir()
    deploy.joinpath(UNIT_SERVICE).write_text("[Service]\nType=oneshot\n")
    deploy.joinpath(UNIT_TIMER).write_text("[Timer]\nOnCalendar=*-*-* 03:30:00\n")
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", deploy,
                        raising=False)
    monkeypatch.setattr(routes_admin, "_UNIT_INSTALL_VERZEICHNIS", install,
                        raising=False)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post("/api/admin/betrieb/timer/aktivieren")

    assert antwort.status_code == 200
    assert install.joinpath(UNIT_SERVICE).read_text() == "[Service]\nType=oneshot\n"
    assert install.joinpath(UNIT_TIMER).read_text() == "[Timer]\nOnCalendar=*-*-* 03:30:00\n"


LIST_TIMERS_AUSGABE = (
    "Mo 2026-12-08 03:30:00 CET 9h 3min left Mo 2026-12-07 03:30:00 CET"
    " 14h ago ice-viewer-rescan.timer ice-viewer-rescan.service\n"
    "1 timers listed.\n"
)


def test_status_aktiv_mit_naechstem_lauf(client_factory, monkeypatch):
    """Enabled + active → zustand 'aktiv', nächster Lauf aus list-timers
    geparst (Kalenderzeit YYYY-MM-DD HH:MM:SS aus der NEXT-Spalte)."""
    from app import routes_admin

    def fake_run(argv, **kwarg):
        if "is-enabled" in argv:
            return completed(0, "enabled\n")
        if "is-active" in argv:
            return completed(0, "active\n")
        return completed(0, LIST_TIMERS_AUSGABE)

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        koerper = client.get("/api/admin/betrieb/timer").json()

    assert koerper["zustand"] == "aktiv"
    assert koerper["is_enabled"] == "enabled"
    assert koerper["is_active"] == "active"
    assert koerper["naechster_lauf"] == "2026-12-08 03:30:00"


def test_status_inaktiv(client_factory, monkeypatch):
    """Enabled, aber Dienst untätig (zb. nach manueller Deaktivierung des
    Timers mit --now beim Stoppen des Service …) → zustand 'inaktiv'."""
    from app import routes_admin

    def fake_run(argv, **kwarg):
        if "is-enabled" in argv:
            return completed(0, "enabled\n")
        if "is-active" in argv:
            return completed(0, "inactive\n")
        return completed(0, LIST_TIMERS_AUSGABE)

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        koerper = client.get("/api/admin/betrieb/timer").json()

    assert koerper["zustand"] == "inaktiv"
    assert koerper["naechster_lauf"] == "2026-12-08 03:30:00"


def test_status_disabled_hat_eigene_auspraegung(client_factory, monkeypatch):
    """REALWELT-DETAIL (Runtime-Proof): systemctl --user is-enabled
    antwortet für eine bekannte, aber nicht aktivierte Unit mit stdout
    'disabled' UND rc=1 — der Ausgabetok schlägt den Returncode; das ist
    'inaktiv', NICHT 'nicht-installiert'."""
    from app import routes_admin

    def fake_run(argv, **kwarg):
        if "is-enabled" in argv:
            return completed(1, "disabled\n")
        if "is-active" in argv:
            return completed(3, "inactive\n")
        return completed(0, "")

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        koerper = client.get("/api/admin/betrieb/timer").json()

    assert koerper["is_enabled"] == "disabled"
    assert koerper["zustand"] == "inaktiv"


def test_status_nicht_installiert(client_factory, monkeypatch):
    """is-enabled rc!=0 mit leerer Ausgabe (Unit systemd unbekannt) →
    zustand 'nicht-installiert', nächster Lauf ehrlich None."""
    from app import routes_admin

    def fake_run(argv, **kwarg):
        if "is-enabled" in argv:
            return completed(1, "", "Failed to query unit state\n")
        if "is-active" in argv:
            return completed(3, "unknown\n")
        return completed(0, "")

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        koerper = client.get("/api/admin/betrieb/timer").json()

    assert koerper["zustand"] == "nicht-installiert"
    assert koerper["naechster_lauf"] is None


# ────────────── Seam (C): Fehlercontainment (gestoertes subprocess) ───────


GESTOERT = {
    "aktivieren": "/api/admin/betrieb/timer/aktivieren",
    "deaktivieren": "/api/admin/betrieb/timer/deaktivieren",
}


def test_fehlerpfad_aktivieren_deploy_unit_fehlt(client_factory,
                                                 monkeypatch, tmp_path):
    """Deploy-Unit fehlt → strukturierte Fehlerantwort (Key + Platzhalter,
    TB-23-Policy), keinesfalls ein Absturz."""
    from app import routes_admin

    monkeypatch.setattr(routes_admin.subprocess, "run",
                        lambda argv, **kwarg: completed(0))
    leer = tmp_path / "leeres_deploy"
    leer.mkdir()
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", leer,
                        raising=False)
    monkeypatch.setattr(
        routes_admin, "_UNIT_INSTALL_VERZEICHNIS",
        tmp_path / "install", raising=False)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post("/api/admin/betrieb/timer/aktivieren")

    assert antwort.status_code == 503
    detail = antwort.json()["detail"]
    assert detail["key"] == "admin.betrieb.timer.unit_fehlt"
    assert "datei" in detail["platzhalter"]


@pytest.mark.parametrize("pfad", GESTOERT.values(),
                         ids=lambda p: p.rsplit("/", 1)[-1])
def test_fehlerpfad_subprocess_gestoert_strukturiert(client_factory,
                                                     monkeypatch, pfad):
    """subprocess.run wirft (systemd-binary fehlt/kaputt) → kein Crash,
    sondern strukturierte Fehlerantwort mit Key + Platzhalter."""
    from app import routes_admin

    def gestoert(argv, **kwarg):
        raise RuntimeError("systemctl kaputt")

    monkeypatch.setattr(routes_admin.subprocess, "run", gestoert)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post(pfad)

    assert antwort.status_code == 503
    detail = antwort.json()["detail"]
    assert detail["key"] == "admin.betrieb.timer.systemd_unerreichbar"
    assert "meldung" in detail["platzhalter"]


def test_fehlerpfad_status_subprocess_gestoert(client_factory, monkeypatch):
    """Auch der Status-Endpoint stirbt NICHT mit 500, wenn subprocess
    gestoert ist — strukturierte Fehlerantwort (Key + Platzhalter)."""
    from app import routes_admin

    def gestoert(argv, **kwarg):
        raise FileNotFoundError("systemctl nicht gefunden")

    monkeypatch.setattr(routes_admin.subprocess, "run", gestoert)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.get("/api/admin/betrieb/timer")

    assert antwort.status_code == 503
    detail = antwort.json()["detail"]
    assert detail["key"] == "admin.betrieb.timer.systemd_unerreichbar"


def test_fehlerpfad_systemctl_returncode(client_factory, monkeypatch):
    """systemctl selbst meldet Misserfolg (rc != 0, etwa enable fehlschlägt)
    → strukturierte Fehlerantwort (Key + {operation}), kein stiller Erfolg."""
    from app import routes_admin

    def klemmend(argv, **kwarg):
        if "enable" in argv:
            return completed(1, "", "Could not enable unit.\n")
        return completed(0)

    monkeypatch.setattr(routes_admin.subprocess, "run", klemmend)
    tmp = pathlib.Path(tempfile.mkdtemp())
    (tmp / "deploy").mkdir()
    (tmp / "deploy" / UNIT_SERVICE).write_text("[Service]\n")
    (tmp / "deploy" / UNIT_TIMER).write_text("[Timer]\n")
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS",
                        tmp / "deploy", raising=False)
    monkeypatch.setattr(routes_admin, "_UNIT_INSTALL_VERZEICHNIS",
                        tmp / "install", raising=False)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        antwort = client.post("/api/admin/betrieb/timer/aktivieren")

    assert antwort.status_code == 503
    detail = antwort.json()["detail"]
    assert detail["key"] == "admin.betrieb.timer.systemctl_fehlgeschlagen"
    assert detail["platzhalter"]["operation"] == "enable"


# ───────────────────── Seam (D): Admin-Guards am Tripel ───────────────────


def test_timer_endpunkte_ohne_session_401(client_factory):
    with client_factory() as client:
        assert client.get("/api/admin/betrieb/timer").status_code == 401
        assert client.post(
            "/api/admin/betrieb/timer/aktivieren").status_code == 401
        assert client.post(
            "/api/admin/betrieb/timer/deaktivieren").status_code == 401


def test_timer_nicht_admin_403(client_factory):
    with client_factory() as client:
        als_angemeldet(client, EMAIL_NORMAL, is_admin=False,
                       token="tok-nutzer")
        assert client.get("/api/admin/betrieb/timer").status_code == 403
        assert client.post(
            "/api/admin/betrieb/timer/aktivieren").status_code == 403
        assert client.post(
            "/api/admin/betrieb/timer/deaktivieren").status_code == 403


# ───────────── Seam (E): Panel-Markup — Timer-Tripel im Betriebsbereich ───


MARKER_TIMER = (
    'id="betrieb-timer-status"',
    'id="betrieb-timer-aktivieren"',
    'id="betrieb-timer-deaktivieren"',
    'id="betrieb-timer-naechster-lauf"',
    'id="betrieb-timer-fehler"',
)


def test_panel_rendert_timer_tripel(client_factory):
    """Das Timer-Tripel lebt IN der bestehenden Betrieb-Section
    (#slot-betrieb) — stabile Element-IDs, Render-on-load des
    Timer-Status, BETRIEB_TEXTE mit i18n-Key-Vormerkung ergänzt
    (Namensraum admin.betrieb.timer.*, TB-23-Policy)."""
    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        html = client.get("/admin").text

    for marker in MARKER_TIMER:
        assert marker in html, f"Timer-Marker fehlt: {marker}"

    # Kein neues IIFE: die Timer-Logik wohnt im GLEICHEN Scriptblock wie
    # die TB-19e-Betriebslogik (Merge-Rücksicht auf parallele Lanes):
    scriptbloecke = re.findall(r"<script>(.*?)</script>", html, re.S)
    betrieb_bloecke = [b for b in scriptbloecke if "ladeBetriebsstatus" in b]
    assert len(betrieb_bloecke) == 1, \
        "Betriebslogik hat mehr als einen Scriptblock (neues IIFE?)"
    block = betrieb_bloecke[0]
    for anker in ('"betrieb-timer-aktivieren"', '"betrieb-timer-deaktivieren"',
                  '"/api/admin/betrieb/timer"'):
        assert anker in block, f"Timer-Logik fehlt im Betriebs-IIFE: {anker}"

    # Triol-Aktionen feuern die beiden neuen Endpoints:
    assert '"/api/admin/betrieb/timer/aktivieren"' in block
    assert '"/api/admin/betrieb/timer/deaktivieren"' in block

    # BETRIEB_TEXTE-/FE-Texte mit i18n-Key-Vormerkung (admin.betrieb.timer.*):
    for zustand in ("timer_status_aktiv", "timer_status_inaktiv",
                    "timer_status_nicht_installiert"):
        assert zustand in block, f"Timer-Zustand unmapped: {zustand}"
    assert "admin.betrieb.timer." in block
    assert "TODO(i18n)" in block or "TODO(i18n)" in html


# ════════ #36 (Welle 6b, Block 3): Pflege-Timer-Tripel (PARITÄT) ════════

PFLEGE_UNIT_TIMER = "ice-viewer-pflege.timer"
PFLEGE_UNIT_SERVICE = "ice-viewer-pflege.service"


def _pflege_units_anlegen(deploy_verzeichnis: pathlib.Path) -> None:
    deploy_verzeichnis.mkdir()
    deploy_verzeichnis.joinpath(PFLEGE_UNIT_SERVICE).write_text("[Service]\n")
    deploy_verzeichnis.joinpath(PFLEGE_UNIT_TIMER).write_text("[Timer]\n")


def test_pflege_aktivieren_argv_shape_paritaetisch(
        client_factory, monkeypatch, tmp_path):
    """POST /pflege-timer/aktivieren: gleiche _systemctl-Seam wie
    TB-19f — daemon-reload + enable --now ALS LIST-ARGV im User-Kontext,
    Units (SERVICEdatei + TIMERdatei) transportiert, keine Shell."""
    from app import routes_admin

    aufrufe: list[list[str]] = []
    monkeypatch.setattr(
        routes_admin.subprocess, "run",
        lambda argv, **kwarg: aufrufe.append(list(argv))
        or completed(0))
    deploy = tmp_path / "deploy"
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", deploy,
                        raising=False)
    monkeypatch.setattr(routes_admin, "_UNIT_INSTALL_VERZEICHNIS",
                        tmp_path / "install", raising=False)
    _pflege_units_anlegen(deploy)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-p")
        antwort = client.post("/api/admin/betrieb/pflege-timer/aktivieren")

    assert antwort.status_code == 200
    assert aufrufe == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", PFLEGE_UNIT_TIMER],
    ]
    # Beide Unit-Dateien des PFLEGE-Paars wurden transportiert:
    assert (tmp_path / "install" / PFLEGE_UNIT_TIMER).exists()
    assert (tmp_path / "install" / PFLEGE_UNIT_SERVICE).exists()


def test_pflege_deaktivieren_argv_shape_paritaetisch(
        client_factory, monkeypatch, tmp_path):
    """POST /pflege-timer/deaktivieren: genau EIN disable --now als
    LIST-ARGV; Unit-Dateien bleiben liegen."""
    from app import routes_admin

    aufrufe: list[list[str]] = []
    monkeypatch.setattr(
        routes_admin.subprocess, "run",
        lambda argv, **kwarg: aufrufe.append(list(argv)) or completed(0))
    deploy = tmp_path / "deploy"
    install = tmp_path / "install"
    monkeypatch.setattr(routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", deploy,
                        raising=False)
    monkeypatch.setattr(routes_admin, "_UNIT_INSTALL_VERZEICHNIS", install,
                        raising=False)
    _pflege_units_anlegen(deploy)
    routes_admin._units_installieren(
        routes_admin._PFLEGE_UNIT_SERVICE, routes_admin._PFLEGE_UNIT_TIMER)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-p")
        antwort = client.post("/api/admin/betrieb/pflege-timer/deaktivieren")

    assert antwort.status_code == 200
    assert aufrufe == [
        ["systemctl", "--user", "disable", "--now", PFLEGE_UNIT_TIMER]]
    assert install.joinpath(PFLEGE_UNIT_TIMER).exists()


def test_pflege_status_drei_abfragen_paritaetisch(client_factory,
                                                  monkeypatch):
    """GET /pflege-timer fragt is-enabled + is-active + list-timers
    (--no-legend) zur PFLEGE-Unit ab; Klassifizierung nach Ausgabe-TOK."""
    from app import routes_admin

    def fake_run(argv, **kwarg):
        if "is-enabled" in argv:
            return completed(0, "disabled\n")
        if "is-active" in argv:
            return completed(0, "inactive\n")
        return completed(0, "Do 2026-12-10 04:00:00 CET 18h …\n")

    monkeypatch.setattr(routes_admin.subprocess, "run", fake_run)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-p")
        antwort = client.get("/api/admin/betrieb/pflege-timer")

    assert antwort.status_code == 200
    koerper = antwort.json()
    assert koerper["zustand"] == "inaktiv"  # Endzustand-Konvention
    assert koerper["naechster_lauf"] == "2026-12-10 04:00:00"


def test_pflege_timer_unit_fehlt_strukturiert_503(client_factory,
                                                  monkeypatch, tmp_path):
    """Fehlercontainment: fehlt die Unit-Datei, antwortet der Endpunkt
    strukturketten getreu (503, fehlertext-Key admin.betrieb.pflege.*)
    — ein App-Crash ist ausgeschlossen."""
    from app import routes_admin

    monkeypatch.setattr(
        routes_admin, "_UNIT_DEPLOY_VERZEICHNIS", tmp_path / "leer",
        raising=False)
    monkeypatch.setattr(
        routes_admin, "_UNIT_INSTALL_VERZEICHNIS", tmp_path / "install",
        raising=False)

    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-p")
        antwort = client.post("/api/admin/betrieb/pflege-timer/aktivieren")

    assert antwort.status_code == 503
    detail = antwort.json()["detail"]
    assert detail["key"] == "admin.betrieb.pflege.timer.unit_fehlt"
    assert detail["platzhalter"]["datei"] == PFLEGE_UNIT_SERVICE


def test_panel_rendert_pflege_timer_tripel_im_gleichen_iife(client_factory):
    """Parität im Panel-Markup: das Pflege-Tripel wohnt in derselben
    slot-betrieb-Section und demselben Betriebs-IIFE (Serien-Merge-
    Konvention — kein zweiter Scriptblock)."""
    with client_factory() as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-p")
        html = client.get("/admin").text

    for marker in (
        'id="betrieb-pflege-timer-status"',
        'id="betrieb-pflege-timer-aktivieren"',
        'id="betrieb-pflege-timer-deaktivieren"',
        'id="betrieb-pflege-timer-naechster-lauf"',
        'id="betrieb-pflege-timer-fehler"',
    ):
        assert marker in html, f"Pflege-Tripel-Marker fehlt: {marker}"

    import re
    scriptbloecke = re.findall(r"<script>(.*?)</script>", html, re.S)
    betrieb_bloecke = [b for b in scriptbloecke if "ladeBetriebsstatus" in b]
    assert len(betrieb_bloecke) == 1
    block = betrieb_bloecke[0]
    assert '"/api/admin/betrieb/pflege-timer"' in block
    assert '"/api/admin/betrieb/pflege-timer/aktivieren"' in block
    assert '"/api/admin/betrieb/pflege-timer/deaktivieren"' in block
    assert "admin.betrieb.pflege.timer." in block
