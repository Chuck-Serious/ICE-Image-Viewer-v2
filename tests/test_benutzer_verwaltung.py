"""Benutzerverwaltung im Admin-Panel (TB-19b, Issue #20, W0.5).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) Schema: neue Spalte ``users.gesperrt`` (INTEGER NOT NULL DEFAULT 0,
    Issue-Semantik „Sperren = neue Spalte“) — frisch angelegte Datenbanken
    tragen sie im DDL, BESTEHENDE Datenbanken erhalten sie per Migration
    im Schema-Ensure-Stil (ALTER TABLE mit Existenzprüfung).
(2) GET /admin/users: komplette Benutzerliste (email, flags, is_admin,
    gesperrt, pending) hinter Session-Admin-Gate; 404 für Nicht-Admins
    (ADR-0006-Ratbarkeit, gleicher 404-Körper wie eine unbekannte Route).
(3) POST /admin/freigaben: Freigabe einer pending-Anmeldung aus dem Panel —
    REUSE des bestehenden Freigabe-Kerns von POST /admin/approve (gleicher
    Kern-Funktionsaufruf, kein zweiter Codepfad).
(4) POST /admin/sperren/{id}: Toggle Sperren/Entsperren mit Admin-Guard;
    404 für Nicht-Admins und unbekannte IDs.
(5) Sperr-Semantik: gesperrte Benutzer werden beim LOGIN abgewiesen
    (/auth/redeem und /dev/login; Fehlertext-Vertrag TB-23: {'key',
    'platzhalter'}, KEIN Fertigsatz) und laufende Sessions sterben beim
    nächsten Request (Sitzungs-Resolver prüft gesperrt zentral); Marks
    bleiben (keine Mutation an views/private_marks), Entsperren stellt
    Zugang wieder her.

Strategie wie test_admin_panel.py: echter FastAPI-Server via TestClient,
echte Temp-SQLite, per Cookie gesetzte echte Gerätetokens; kein Mocking.
"""

import sqlite3

import pytest

from app.schema import init_database


def verbinde(db_pfad: str) -> sqlite3.Connection:
    """Testverbindung mit Row-Zugriff nach Spaltenname."""
    conn = sqlite3.connect(db_pfad)
    conn.row_factory = sqlite3.Row
    return conn


def users_spalten(conn: sqlite3.Connection) -> dict:
    """PRAGMA table_info(users) als {Spaltenname: Zeile}."""
    return {
        zeile["name"]: zeile
        for zeile in conn.execute("PRAGMA table_info(users)")
    }


# ───────────────────── Seam (1): Schema + Migration gesperrt ──────────────


def test_neue_users_tabelle_traegt_gesperrt(tmp_path):
    """Frische Datenbank: CREATE TABLE enthält gesperrt INTEGER NOT NULL
    DEFAULT 0 (Issue-Semantik „Sperren = neue Spalte“)."""
    db_pfad = str(tmp_path / "viewer.sqlite3")
    conn = verbinde(db_pfad)
    try:
        init_database(conn)
        spalten = users_spalten(conn)
        assert "gesperrt" in spalten, "Spalte users.gesperrt fehlt im DDL"
        info = spalten["gesperrt"]
        assert info["type"].upper() == "INTEGER"
        assert info["notnull"] == 1, "gesperrt muss NOT NULL sein"
        assert str(info["dflt_value"]) == "0", "gesperrt muss DEFAULT 0 sein"
    finally:
        conn.close()


def test_bestehende_users_tabelle_wird_migriert(tmp_path):
    """Migration im Ensure-Stil: eine Datenbank mit ALTEM Schema (ohne
    gesperrt — Stand vor TB-19b) wird von init_database nachgerüstet;
    bestehende Zeilen landen auf DEFAULT 0 (nicht gesperrt)."""
    db_pfad = str(tmp_path / "altstand.sqlite3")
    conn = verbinde(db_pfad)
    try:
        # Altes Schema (Vor-TB-19b) plus Bestandszeile nachbauen:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                download INTEGER NOT NULL DEFAULT 0,
                upload INTEGER NOT NULL DEFAULT 0,
                rotate INTEGER NOT NULL DEFAULT 0,
                mark_private INTEGER NOT NULL DEFAULT 0,
                edit_description INTEGER NOT NULL DEFAULT 0,
                edit_capture_date INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users (email, created_at) VALUES ('alt@example.org', '2026-01-01');
            """
        )
        conn.commit()
        assert "gesperrt" not in users_spalten(conn)

        init_database(conn)  # der zu fordernde Ensure-Assert

        spalten = users_spalten(conn)
        assert "gesperrt" in spalten, "Migration fehlte: gesperrt nicht nachgetragen"
        assert spalten["gesperrt"]["notnull"] == 1
        assert str(spalten["gesperrt"]["dflt_value"]) == "0"
        zeile = conn.execute(
            "SELECT gesperrt FROM users WHERE email = 'alt@example.org'"
        ).fetchone()
        assert zeile["gesperrt"] == 0, "Bestandszeilen müssen auf 0 (nicht gesperrt) stehen"

        # Idempotenz: erneuter Lauf darf NICHTS kaputt machen (kein Fehler,
        # jede Spalte bleibt genau einmal vorhanden). Die Spaltenzahl selbst
        # wird nicht hart festgenagelt: Parallellanen rüsten eigene Spalten nach
        # (TB-23a: users.sprache) — gezählt wird die Stabilität zwischen
        # zwei Läufen plus Einmaligkeit der migratierten Spalten.
        spalten_vor_zweitlauf = sum(
            1 for _ in conn.execute("PRAGMA table_info(users)")
        )
        init_database(conn)
        namen_nach_zweitlauf = [
            zeile[1] for zeile in conn.execute("PRAGMA table_info(users)")
        ]
        assert sum(1 for _ in namen_nach_zweitlauf) == spalten_vor_zweitlauf
        assert len(namen_nach_zweitlauf) == len(set(namen_nach_zweitlauf)), (
            "Migration erzeugte ein Dublikat einer Spalte"
        )
    finally:
        conn.close()


# ──────────────── gemeinsamer Testaufbau (Echt-Server, echte DB) ───────────


def baue_app(tmp_path, **settings_extra):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
        **settings_extra,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def client(tmp_path):
    """Standard-Client mit isolierter DB."""
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def seed_pending(db_pfad: str, email: str):
    """Offene Zugangsanfrage direkt eintragen (Vorlage aus /auth/request-access)."""
    from app.routes_auth import jetzt_iso

    conn = sqlite3.connect(db_pfad)
    try:
        conn.execute(
            "INSERT INTO pending_requests (email, requested_at, status)"
            " VALUES (?, ?, 'pending')",
            (email.lower(), jetzt_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def pending_status(db_pfad: str, email: str) -> str | None:
    conn = sqlite3.connect(db_pfad)
    try:
        zeile = conn.execute(
            "SELECT status FROM pending_requests WHERE email = ?", (email,)
        ).fetchone()
        return zeile[0] if zeile else None
    finally:
        conn.close()


# ──────────────── Seam (2)/(3): Benutzerliste + Panel-Freigabe ─────────────


def test_benutzerliste_zeigt_alle_nutzer_mit_status(client):
    """GET /admin/users (Admin-Session): pending-Anmeldungen AUFFÜHREND als
    erster Schlüssel (prominent, Issue #20), Benutzerzeilen mit email,
    flags, is_admin, gesperrt und pending-Kennzeichen — alle Nutzer,
    kein Filter."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL, als_angemeldet

    # Reihenfolge wichtig: als_angemeldet setzt den Client-Cookie jeweils
    # NEU — der ADMIN muss zuletzt seeded werden, damit die Session stimmt.
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    seed_pending(client.app.state.settings.db_path, "wartend@example.org")

    resp = client.get("/admin/users")
    assert resp.status_code == 200
    payload = resp.json()

    # Prominenz: 'pending' ist der ERSTE Schlüssel der Antwort (FE rendert
    # den Block oberhalb der Tabelle — Reihenfolge im JSON ist der Vertrag).
    assert list(payload.keys())[0] == "pending"
    assert [(p["email"], p["status"]) for p in payload["pending"]] == [
        ("wartend@example.org", "pending")
    ]

    emails = {n["email"]: n for n in payload["nutzer"]}
    assert {EMAIL_ADMIN, EMAIL_NORMAL} <= set(emails), (
        "Liste muss ALLE Nutzer tragen (auch die Admins selbst)")

    normal = emails[EMAIL_NORMAL]
    assert set(normal) == {
        "id", "email", "flags", "is_admin", "gesperrt", "pending",
        "signal_nummer"}
    assert isinstance(normal["gesperrt"], bool)
    assert normal["gesperrt"] is False
    assert normal["is_admin"] is False
    assert normal["pending"] is False
    assert isinstance(normal["flags"], dict)
    admin_zeile = emails[EMAIL_ADMIN]
    assert admin_zeile["is_admin"] is True


def test_benutzerliste_markiert_nutzer_mit_offener_anfrage_als_pending(client):
    """pending=true GENAU für Benutzer, deren E-Mail eine OFFENE Anfrage
    hat; abgeschlossene ('approved') Anfragen zählen nicht mehr als pending."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    from test_admin_panel import seed_nutzer

    seed_nutzer(db_pfad, "genehmigt@example.org")
    seed_pending(db_pfad, "genehmigt@example.org")
    conn = sqlite3.connect(db_pfad)
    conn.execute(
        "UPDATE pending_requests SET status = 'approved' WHERE email = ?",
        ("genehmigt@example.org",),
    )
    conn.commit()
    conn.close()
    seed_pending(db_pfad, "offen@example.org")

    payload = client.get("/admin/users").json()
    kennzeichen = {n["email"]: n["pending"] for n in payload["nutzer"]}
    assert kennzeichen["genehmigt@example.org"] is False
    # Eine offene Anfrage OHNE Benutzerkonto erscheint nur im pending-Block,
    # nicht als Nutzerzeile (Benutzer entsteht erst mit der Freigabe):
    assert "offen@example.org" not in kennzeichen
    assert [p["email"] for p in payload["pending"]] == ["offen@example.org"]


def test_benutzerliste_gates_404_fuer_nicht_admins_und_ohne_session(client):
    """ADR-0006-Ratbarkeit: keine/kein-Admin-Session → 404 mit DEMSELBEN
    Körper wie eine unbekannte Route (Konvention aus TB-19a)."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet

    unbekannt = client.get("/diese/route/gibt/es/nicht")
    assert client.get("/admin/users").status_code == 404

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    resp = client.get("/admin/users")
    assert resp.status_code == 404
    assert resp.json() == unbekannt.json() == {"detail": "Not Found"}


def test_panel_freigabe_erzeugt_benutzer_und_code_reuse_approve_kern(client):
    """POST /admin/freigaben (Admin-Session) gibt eine offene Anfrage frei
    und WIEDERVERWENDET dabei den Kern des bestehenden POST /admin/approve:
    Benutzerkonto entsteht (falls nötig), Einladungscode wird gebunden,
    Anfrage läuft auf 'approved'. Der Kern wird als GLEICHER Funktions-
    aufruf geteilt (struktureller Beweis, kein kopierter Codepfad)."""
    import inspect

    import app.routes_admin as modul
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    db_pfad = client.app.state.settings.db_path
    seed_pending(db_pfad, "wartend@example.org")

    resp = client.post("/admin/freigaben", json={"email": "wartend@example.org"})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["email"] == "wartend@example.org"
    assert payload["code"]

    conn = sqlite3.connect(db_pfad)
    try:
        nutzer_id = conn.execute(
            "SELECT id FROM users WHERE email = ?", ("wartend@example.org",)
        ).fetchone()[0]
        code_zeile = conn.execute(
            "SELECT user_id, used_at FROM invite_codes WHERE code = ?",
            (payload["code"],),
        ).fetchone()
        assert code_zeile[0] == nutzer_id and code_zeile[1] is None
    finally:
        conn.close()
    assert pending_status(db_pfad, "wartend@example.org") == "approved"

    # Strukturbeweis REUSE: beide Endpunkte fahren durch denselben Kern.
    quelle = inspect.getsource(modul)
    for aufrufer in ("def freigabe_kern(", "freigabe_kern(conn",):
        assert aufrufer in quelle, f"Fehlender geteilter Kern: {aufrufer}"
    approve_body = inspect.getsource(modul.approve_freigaben)
    panel_body = inspect.getsource(modul.panel_freigabe)
    kern_name = "freigabe_kern"
    for name, quelle_teil in (("approve", approve_body), ("panel", panel_body)):
        assert kern_name in quelle_teil, (
            f"Endpunkt {name} ruft den geteilten Freigabe-Kern nicht")


def test_panel_freigabe_fehlerfaelle(client):
    """Freigabe ohne/unter Nicht-Admin-Session → 404 (Ratbarkeit);
    leere E-Mail → 422 (Vertrag des bestehenden /admin/approve-Kerns)."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet

    resp = client.post("/admin/freigaben", json={"email": "x@example.org"})
    assert resp.status_code == 404

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    assert client.post(
        "/admin/freigaben", json={"email": "x@example.org"}
    ).status_code == 404

    als_angemeldet(client, "chef@example.org", is_admin=True, token="tok-chef")
    assert client.post("/admin/freigaben", json={"email": "  "}).status_code == 422


# ─────────────────── Seam (4): Sperren/Entsperren-Toggle ───────────────────


def setze_gesperrt_db(db_pfad: str, user_id: int, wert: int):
    """Direkter DB-Griff: Sperrzustand setzen (Testvorbereitung/Inspektion)."""
    conn = sqlite3.connect(db_pfad)
    try:
        conn.execute("UPDATE users SET gesperrt = ? WHERE id = ?", (wert, user_id))
        conn.commit()
    finally:
        conn.close()


def benutzer_an_id(db_pfad: str, user_id: int):
    conn = sqlite3.connect(db_pfad)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()


def test_sperren_toggle_sperrt_und_entsperrt(client):
    """POST /admin/sperren/{id} ist ein TOGGLE: 1. Aufruf sperrt (gesperrt=1),
    2. Aufruf entsperrt (gesperrt=0); die Antwort nennt den NEUEN Zustand
    und die betroffene id."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    from test_admin_panel import seed_nutzer

    nutzer_id = seed_nutzer(db_pfad, "opfer@example.org")

    erstens = client.post(f"/admin/sperren/{nutzer_id}")
    assert erstens.status_code == 200
    assert erstens.json() == {"id": nutzer_id, "gesperrt": True}
    assert benutzer_an_id(db_pfad, nutzer_id)["gesperrt"] == 1

    zweitens = client.post(f"/admin/sperren/{nutzer_id}")
    assert zweitens.status_code == 200
    assert zweitens.json() == {"id": nutzer_id, "gesperrt": False}
    assert benutzer_an_id(db_pfad, nutzer_id)["gesperrt"] == 0


def test_sperren_gates_404_nicht_admin_ohne_session_unbekannte_id(client):
    """Ratbarkeits-Gate des Toggles: nicht angemeldet, Nicht-Admin-Session
    und unbekannte Benutzer-ID antworten ALLE 404 mit demselben Körper wie
    eine unbekannte Route (keine Existenz-Rückschlüsse, ADR-0006)."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet

    unbekannt = client.get("/diese/route/gibt/es/nicht").json()
    assert client.post("/admin/sperren/1").json() == unbekannt
    assert client.post("/admin/sperren/999").json() == unbekannt

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    assert client.post("/admin/sperren/1").json() == unbekannt
    assert client.post("/admin/sperren/999").json() == unbekannt


# ────────────────── Seam (5): Sperr-Semantik (bindend) ─────────────────────


def benutzer_id_fuer(db_pfad: str, email: str) -> int:
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_gesperrter_benutzer_session_stirbt_bei_naechstem_request(client):
    """Laufende Session eines gesperrten Benutzers stirbt beim NÄCHSTEN
    Request (nicht erst beim Ausloggen): /auth/me trägt vor der Sperre,
    danach 401 auf JEDEM Folgerequest (Sitzungs-Resolver prüft gesperrt).
    Nach dem Entsperren funktioniert dieselbe Geräteanbindung wieder
    (login-ok-Zweig des Akzeptanztests)."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    nutzer_id = benutzer_id_fuer(db_pfad, EMAIL_NORMAL)
    assert client.get("/auth/me").status_code == 200

    setze_gesperrt_db(db_pfad, nutzer_id, 1)
    for _ in range(2):  # Session bleibt tot — bei jedem weiteren Request
        assert client.get("/auth/me").status_code == 401

    setze_gesperrt_db(db_pfad, nutzer_id, 0)
    assert client.get("/auth/me").status_code == 200, (
        "Nach dem Entsperren muss die Geräteanbindung wieder tragen")


def test_gesperrter_benutzer_behaelt_seine_marks(client):
    """Sperren/Entsperren darf NICHTS an den Benutzer-Marks ändern:
    private_marks (und die Gerätezeile) bleiben erhalten — KEIN
    Hartlöschen (=TB-19d)."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    nutzer_id = benutzer_id_fuer(db_pfad, EMAIL_NORMAL)

    conn = sqlite3.connect(db_pfad)
    try:
        from app.catalog import SCHEMA_SQL

        conn.executescript(SCHEMA_SQL)  # private_marks-Tabelle sicherstellen
        conn.executescript("""
            INSERT INTO images (id, path_rel, album, taken_at, scanned_at)
            VALUES (1, 'Urlaub/a.jpg', 'Urlaub', NULL, '2026-12-07');
            INSERT INTO private_marks (image_id, marked_by, marked_at)
            VALUES (1, 1, '2026-12-07T10:00:00+00:00');
        """)
        conn.commit()
        vor_sperre = conn.execute(
            "SELECT COUNT(*) FROM private_marks WHERE marked_by = ?",
            (nutzer_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert vor_sperre == 1

    setze_gesperrt_db(db_pfad, nutzer_id, 1)
    setze_gesperrt_db(db_pfad, nutzer_id, 0)  # Sperren UND Entsperren

    conn = sqlite3.connect(db_pfad)
    try:
        danach = conn.execute(
            "SELECT COUNT(*) FROM private_marks WHERE marked_by = ?",
            (nutzer_id,),
        ).fetchone()[0]
        device_zeilen = conn.execute(
            "SELECT COUNT(*) FROM devices WHERE user_id = ?", (nutzer_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert danach == 1, "Markierung darf durch Sperren nicht sterben"
    assert device_zeilen >= 1, "Geräteanbindung bleibt bestehen (Entsperren trägt)"


SPERR_KEY = "anmeldung.gesperrt"


def test_gesperrter_benutzer_einloesung_abgewiesen_key_platzhalter(client):
    """/auth/redeem mit gültigem Code eines GESPERRTEN Benutzers → 403,
    Antwortkörper NUR {'key', 'platzhalter'} (TB-23-Platzhalter-Policy:
    Backend liefert KEINE fertigen Sätze); es entsteht KEIN Gerät. Nach
    dem Entsperren löst DENSELBEN Code erfolgreich ein (login-ok)."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    code = client.post(
        "/admin/users",  # Token-Gate (X-Admin-Token), bestehender Endpunkt
        json={"email": "wartend@example.org"},
        headers={"X-Admin-Token": "test-admin-token"},
    ).json()["code"]
    nutzer_id = benutzer_id_fuer(db_pfad, "wartend@example.org")

    setze_gesperrt_db(db_pfad, nutzer_id, 1)

    client.cookies.clear()
    abgewiesen = client.post(
        "/auth/redeem", json={"code": code, "label": "Telefon"})
    assert abgewiesen.status_code == 403
    body = abgewiesen.json()
    assert body["detail"]["key"] == SPERR_KEY
    assert body["detail"]["platzhalter"] == {"email": "wartend@example.org"}

    # Kein Gerät entstanden:
    conn = sqlite3.connect(db_pfad)
    try:
        anzahl = conn.execute(
            "SELECT COUNT(*) FROM devices WHERE user_id = ?",
            (nutzer_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert anzahl == 0

    # Entsperren → derselbe Code löst jetzt regulär ein (login-ok):
    setze_gesperrt_db(db_pfad, nutzer_id, 0)
    freigegeben = client.post(
        "/auth/redeem", json={"code": code, "label": "Telefon"})
    assert freigegeben.status_code == 200
    assert "set-cookie" in freigegeben.headers
    assert client.get("/auth/me").json()["email"] == "wartend@example.org"


def test_dev_login_gesperrter_benutzer_abgewiesen_key(tmp_path):
    """Auch der Dev-Autologin weist gesperrte Benutzer mit dem Key-Vertrag
    ab (403 statt 404: erlaubte E-Mail BEKANNT, aber Zugang verwehrt);
    nach dem Entsperren klappt der Login wieder."""
    from test_admin_panel import EMAIL_NORMAL, seed_nutzer

    with baue_app(tmp_path, dev_autologin_emails=(EMAIL_NORMAL,)) as autologin:
        db = autologin.app.state.settings.db_path
        seed_nutzer(db, EMAIL_NORMAL)
        setze_gesperrt_db(db, benutzer_id_fuer(db, EMAIL_NORMAL), 1)

        abgewiesen = autologin.post("/dev/login", json={"email": EMAIL_NORMAL})
        assert abgewiesen.status_code == 403
        assert abgewiesen.json()["detail"]["key"] == SPERR_KEY

        setze_gesperrt_db(db, benutzer_id_fuer(db, EMAIL_NORMAL), 0)
        ok = autologin.post("/dev/login", json={"email": EMAIL_NORMAL})
        assert ok.status_code == 200
        assert ok.json() == {"status": "ok", "email": EMAIL_NORMAL}


# ──────────────────── Seam (6): Panel-Oberfläche (admin.html) ──────────────


def test_panel_html_benutzerbereich_struktur(client):
    """Der Wirt admin.html zeigt den BENUTZERBEREICH (TB-19b): Nav-Item
    'Benutzer' aktiviert (abrufbar, kein disabled-Platzhalter mehr),
    PROMINENTER Pending-Block OBERHALB der Benutzertabelle (komplette
    Reihenfolge im HTML belegt), Tabelle mit Aktionsspalte (Freigabe/
    Sperren/Entsperren) und Inline-Skript, das die Session-Endpoints
    fährt — KEIN X-Admin-Token im HTML (Browser setzt nur Cookies)."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    html = client.get("/admin").text

    # Nav-Item 'Benutzer' aktiviert (S6a: echte Reiter, Hash-Form):
    nav_start = html.index('id="nav-benutzer"')
    nav = html[nav_start - 240 : nav_start + 80]
    assert 'href="#/benutzer"' in nav and 'class="reiter aktiv"' in nav
    fragment = html[nav_start - 240 : nav_start + 80]
    assert 'aria-disabled' not in fragment

    # Prominenz im DOKUMENT: Pending-Block steht VOR der Benutzertabelle:
    assert 'id="benutzer-pending-block"' in html
    assert 'id="benutzer-pending-liste"' in html
    assert 'id="benutzer-tabelle"' in html
    assert 'id="benutzer-tabellenkoerper"' in html
    position_pending = html.index('id="benutzer-pending-block"')
    position_tabelle = html.index('id="benutzer-tabelle"')
    assert position_pending < position_tabelle

    # Spaltenset (Issue #20: email, flags, is_admin, gesperrt, pending):
    for spalte in ("E-Mail", "Flags", "Admin", "Status", "Aktionen"):
        assert f">{spalte}</th>" in html, f"Tabellenspalte fehlt: {spalte}"

    # Aktionen + Statuswörter im Markup/Skript:
    for begriff in ("Freigabe", "Sperren", "Entsperren", "aktiv", "gesperrt"):
        assert begriff in html, f"Fehlender Begriff im Benutzerbereich: {begriff}"

    # Session-Endpoints im Inline-Skript (KEIN Token, keine 401-Api):
    skript = html[html.index("<script>"):]
    for endpoint in ("/admin/users", "/admin/freigaben", "/admin/sperren/"):
        assert endpoint in skript, f"Skript ruft nicht: {endpoint}"
    assert "X-Admin-Token" not in html, "Admin-Token darf nie ins HTML"


# ── Punkt-Fixe F2/F6 (User 10.12.) ──────────────────────────────────────


def test_invite_code_anzeige_oben_beim_titel_punkt_fix_f2(client):
    """F2: zeigeInviteCode schreibt in die NEUE Anzeige-Stelle OBEN
    rechts vom Titel 'Benutzer' (benutzer-code-anzeige in einer
    titel-zeile) — NICHT mehr in den unteren rueckmeldung-Absatz (der
    bleibt für Fehlermeldungen/Melde-Feedback)."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    assert 'id="benutzer-code-anzeige"' in html
    assert 'class="titel-zeile"' in html
    # titel-zeile (h2 + Anzeige) steht INNERHALB des Benutzer-Panels,
    # VOR der Tabelle:
    assert html.index('class="titel-zeile"') < html.index('id="benutzer-tabelle"')
    # zeigeInviteCode zielt auf die neue Stelle:
    block_start = html.index("function zeigeInviteCode")
    block = html[block_start:block_start + 400]
    assert "benutzer-code-anzeige" in block


def test_flags_zelle_administrator_kompakt_punkt_fix_f6(client):
    """F6: In der Flags-Zelle zeigen ADMINS nur 'Administrator' (keine
    sechs Einzeltitel, kein 'implizit alle'-Hint AN DER ZELLE — der
    Hinweis bleibt allein im fliegenden Editor); Normalbenutzer weiter
    die wirksamen Titelliste."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    block_start = html.index("function baueNutzerzeile")
    block = html[block_start:block_start + 2200]
    assert '"Administrator"' in block, (
        "Flags-Zelle zeigt für Admins nicht 'Administrator'")
    # Der Hint-String existiert WEITERHIN (Fliegender-Editor-Zweck,
    # test_flag_editor nagelt ihn dort) — aber die ZELLE baut ihn nicht
    # mehr ein (Slice endet an der Signal-Zelle, vor dem Editor-Code):
    zellen_block = block[:block.index("const signalZelle")]
    assert "implizit alle" not in zellen_block
