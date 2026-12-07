"""Panel-Flag-Editor pro Benutzer (TB-19c, Issue #21).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) PUT /admin/users/{id}/flags: VOLLSTÄNDIGER Flags-Satz (keine Delta-
    Semantik — race-safe, ADR-0003), alle sechs Flags + is_admin;
    Persistenzbeweis direkt an der DB, Antwortvertrag wie die
    Benutzerliste (id, email, is_admin, wirksame Flags inkl.
    Admin-Bypass).
(2) Gates: Admin-only via Session (erfordere_panel_admin,
    TB-19b-Muster); 404 'Not Found' für Nicht-Admins und unbekannte
    IDs (ADR-0006-Ratbarkeit, gleicher Körper wie eine unbekannte
    Route); vollständiger Satz erzwungen (fehlender Schlüssel → 422).
(3) Letzter-Admin-Schutz: DER einzige Admin kann seine isAdmin-Rolle
    im Satz nicht ablegen — Abweisung 409 mit Key + Platzhalter
    (TB-23-Policy); mit ZWEI Admins klappt die Degradierung des
    ANDEREN, und ein Admin kann sich selbst deinen Flags unverändert
    lassen (nur die übrigen Flags setzen).
(4) Panel-Oberfläche (admin.html): Bearbeiten pro Benutzerzeile im
    BESTEHENDEN TB-19b-IIFE (kein zweites Script), dynamische
    Flag-Liste (Array am Scriptkopf, keine harte Kopie),
    Admin-Bypass-Anzeige (Flags abgeblendet, Hinweis 'implizit alle').

Strategie wie test_benutzer_verwaltung.py: echter FastAPI-Server via
TestClient, echte Temp-SQLite, per Cookie gesetzte echte Gerätetokens;
kein Mocking.
"""

import sqlite3

import pytest

from app.schema import FLAG_COLUMNS, init_database


#: Antwort-Key des Letzter-Admin-Schutzes (TB-23-Policy: Key + Platzhalter).
KEY_LETZTER_ADMIN = "admin.users.letzter_admin"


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


def flags_dict(**abwichungen) -> dict:
    """Voller Flags-Satz (Contract des PUT) mit optionalen Abwichungen —
    die sechs Flag-Spalten PLUS is_admin (auch das ist Pflichtfeld)."""
    satz = {flag: False for flag in FLAG_COLUMNS}
    satz["is_admin"] = False
    satz.update(abwichungen)
    return satz


def put_flags(client, benutzer_id: int, satz: dict | None = None):
    """PUT /admin/users/{id}/flags mit (standardmäßig vollem) Satz."""
    return client.put(
        f"/admin/users/{benutzer_id}/flags",
        json=satz if satz is not None else flags_dict(),
    )


def benutzer_zeile(db_pfad: str, benutzer_id: int) -> sqlite3.Row:
    """Direkter DB-Blick auf eine users-Zeile (Persistenzbeweis)."""
    conn = verbinde(db_pfad)
    try:
        return conn.execute(
            "SELECT * FROM users WHERE id = ?", (benutzer_id,)
        ).fetchone()
    finally:
        conn.close()


def admin_anzahl(db_pfad: str) -> int:
    conn = verbinde(db_pfad)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_admin = 1"
        ).fetchone()[0]
    finally:
        conn.close()


# ══════════ Seam (1): PUT voller Flags-Satz, Persistenz ══════════


def test_put_flags_persistiert_vollen_satz(client):
    """PUT mit vollständigem Satz ändert ALLE sechs Flags + is_admin in
    der DB (nicht nur Delta-Teilmengen); die Antwort spiegelt id, email,
    is_admin und die wirksamen Flags."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    nutzer_id = benutzer_zeile(db_pfad, int(
        # EMAIL_NORMAL wurde von als_angemeldet angelegt — id nachschlagen:
        verbinde(db_pfad).execute(
            "SELECT id FROM users WHERE email = ?", (EMAIL_NORMAL,)
        ).fetchone()[0],
    ))["id"]

    satz = flags_dict(download=True, edit_description=True,
                      edit_capture_date=True, is_admin=False)
    resp = put_flags(client, nutzer_id, satz)
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["id"] == nutzer_id
    assert payload["email"] == EMAIL_NORMAL
    assert payload["is_admin"] is False
    assert payload["flags"]["download"] is True
    assert payload["flags"]["upload"] is False

    zeile = benutzer_zeile(db_pfad, nutzer_id)
    for flag in FLAG_COLUMNS:
        assert zeile[flag] == (1 if satz[flag] else 0), (
            f"Flag {flag} wurde nicht persistiert")
    assert zeile["is_admin"] == 0


def test_put_flags_aktualisiert_alle_sechs_gleichzeitig(client):
    """Ein PUT kann die komplette Flag-Charakteristik umkippen (von 'keine
    Rechte' auf 'alle Rechte') — der volle Satz, in einem Statement."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL, als_angemeldet, \
        seed_nutzer

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    nutzer_id = seed_nutzer(db_pfad, "gast@example.org")

    voll = flags_dict(download=True, upload=True, rotate=True,
                      mark_private=True, edit_description=True,
                      edit_capture_date=True)
    assert put_flags(client, nutzer_id, voll).status_code == 200
    zeile = benutzer_zeile(db_pfad, nutzer_id)
    assert all(zeile[flag] == 1 for flag in FLAG_COLUMNS)

    leer = flags_dict()
    assert put_flags(client, nutzer_id, leer).status_code == 200
    zeile = benutzer_zeile(db_pfad, nutzer_id)
    assert all(zeile[flag] == 0 for flag in FLAG_COLUMNS)


def test_put_flags_antwort_spiegelt_admin_bypass_wirksam(client):
    """Wird ein Benutzer per PUT zum Admin erhoben (is_admin=true), meldet
    die Antwort die wirksamen Flags (ALLE true, Admin-Bypass wie in
    /auth/me und der Benutzerliste), obwohl die Spalten 0 stehen bleiben —
    genau die ADR-0003-Bypass-Sicht, die das UI ausgraut."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet, seed_nutzer

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    nutzer_id = seed_nutzer(db_pfad, "bandit@example.org")

    resp = put_flags(client, nutzer_id, flags_dict(is_admin=True))
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["is_admin"] is True
    assert payload["flags"] == {flag: True for flag in FLAG_COLUMNS}

    # Spalten bleiben 0 (Bypass ist wirksam, nicht gespiegelt):
    zeile = benutzer_zeile(db_pfad, nutzer_id)
    assert all(zeile[flag] == 0 for flag in FLAG_COLUMNS)
    assert zeile["is_admin"] == 1


# ══════════ Seam (2): voller Satz erzwungen + Gates ══════════


def test_put_flags_fordert_vollstaendigen_satz_kein_delta(client):
    """Ein unvollständiger Body (Delta-Style, ein Flag fehlt) wird mit 422
    abgewiesen — VOLLSTÄNDIGkeit ist der Vertrag; die DB bleibt unangetastet."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet, seed_nutzer

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    nutzer_id = seed_nutzer(db_pfad, "delta@example.org")

    delta = flags_dict(download=True)
    del delta["upload"]
    resp = put_flags(client, nutzer_id, delta)
    assert resp.status_code == 422

    zeile = benutzer_zeile(db_pfad, nutzer_id)
    assert zeile["download"] == 0, "Delta-PUT darf nichts mutieren"


def test_put_flags_gates_404_nicht_admin_ohne_session_unbekannte_id(client):
    """Ratbarkeits-Gate (TB-19b-Muster, erfordere_panel_admin): nicht
    angemeldet, Nicht-Admin-Session und unbekannte Benutzer-ID antworten
    ALLE 404 mit demselben Körper wie eine unbekannte Route."""
    from test_admin_panel import EMAIL_NORMAL, als_angemeldet, seed_nutzer

    db_pfad = client.app.state.settings.db_path
    seed_nutzer(db_pfad, "wer@auchimmer.example")
    unbekannt = client.get("/diese/route/gibt/es/nicht").json()

    assert put_flags(client, 1).json() == unbekannt
    assert put_flags(client, 999).json() == unbekannt

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-nutzer")
    assert put_flags(client, 1).status_code == 404
    resp = put_flags(client, 999)
    assert resp.status_code == 404
    assert resp.json() == unbekannt == {"detail": "Not Found"}


# ══════════ Seam (3): Letzter-Admin-Schutz (bindend, Issue #21) ══════════


def test_letzter_admin_kann_sich_nicht_selbst_entadminieren(client):
    """DER letzte Admin (einziger mit is_admin=1) wird beim Versuch, sich
    im Satz selbst zu degradieren, mit 409 abgewiesen: Key + Platzhalter
    (TB-23-Policy, KEIN Fertigsatz). Nichts wird mutiert — weder is_admin
    noch die übrigen Flags des Satzes."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

    # Selbstversuch des EINZIGEN Admins:
    resp = put_flags(client, 1, flags_dict(upload=True, is_admin=False))
    assert resp.status_code == 409
    koerper = resp.json()["detail"]
    assert koerper["key"] == KEY_LETZTER_ADMIN
    assert koerper["platzhalter"] == {"email": EMAIL_ADMIN}

    # Atomar: auch die Flag-Abwichungen des abgewiesenen Satzes sind draußen.
    zeile = benutzer_zeile(db_pfad, 1)
    assert zeile["is_admin"] == 1, "Der letzte Admin muss Admin bleiben"
    assert zeile["upload"] == 0
    assert admin_anzahl(db_pfad) == 1


def test_letzter_admin_kann_andere_flags_ohne_degrierung_setzen(client):
    """Der Schutz greift NUR bei Degradierung: der letzte Admin darf sich
    selbst flags setzen, solange is_admin TRUE bleibt (volle Kontrolle
    über die eigenen sechs Flags)."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

    satz = flags_dict(download=True, is_admin=True)
    resp = put_flags(client, 1, satz)
    assert resp.status_code == 200
    zeile = benutzer_zeile(db_pfad, 1)
    assert zeile["is_admin"] == 1 and zeile["download"] == 1


def test_zwei_admins_einer_degriert_den_anderen_klappt(client):
    """Fall aus der Akzeptanz: 2 Admins, EINER degradiert den ANDEREN —
    das MUSS klappen (200); erst danach ist der übrig bleibende Admin
    'letzter Admin' und ein Selbst-Degradieren stößt auf den Schutz."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet, seed_nutzer

    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    kollege_id = seed_nutzer(db_pfad, "kollege@example.org", is_admin=True)
    assert admin_anzahl(db_pfad) == 2

    resp = put_flags(client, kollege_id, flags_dict(edit_description=True,
                                                    is_admin=False))
    assert resp.status_code == 200
    assert resp.json()["is_admin"] is False
    assert benutzer_zeile(db_pfad, kollege_id)["is_admin"] == 0
    assert admin_anzahl(db_pfad) == 1

    # Der Schutz ordnet sich sauber unter: jetzt ist EMAIL_ADMIN
    # letzter Admin — sein eigener Selbstversuch läuft in den 409:
    verzweifelt = put_flags(client, 1, flags_dict(is_admin=False))
    assert verzweifelt.status_code == 409
    assert verzweifelt.json()["detail"]["key"] == KEY_LETZTER_ADMIN


# ══════════ Seam (4): Panel-Oberfläche (admin.html, bestehendes IIFE) ══════════


def benutzer_script_block(html: str) -> str:
    """Der SKRIPTBLOCK des TB-19b-Benutzerbereichs (erkenne am Tabellen-
    körper); Assertion-Basis für 'kein zweites Script für denselben Bereich'."""
    blöcke = html.split("<script")[1:]
    treffende = [block for block in blöcke
                 if "benutzer-tabellenkoerper" in block]
    assert len(treffende) == 1, (
        "Genau EIN Script-Block darf den Benutzerbereich bedienen "
        f"(gefunden: {len(treffende)})")
    return treffende[0]


def test_panel_html_flageditor_lebt_im_bestehenden_benutzer_iife(client):
    """Der Flag-Editor ist im BESTEHENDEN TB-19b-IIFE verdrahtet (KEIN
    zweites Script für denselben Bereich): dynamische Flag-Liste als
    Array am Scriptkopf (keine harte Kopie), Bearbeiten-Knopf je Zeile,
    PUT des VOLLSTÄNDIGEN Satzes an /admin/users/{id}/flags und Lösung
    des Backend-Keys admin.users.letzter_admin (TB-23-Policy)."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    block = benutzer_script_block(html)

    # Dynamische Flag-Liste AM SCRIPTKOPF (Array, alle sechs Namen):
    anker = block.index("FLAG_NAMEN")
    kopfstück = block[anker:anker + 600]
    for flag in FLAG_COLUMNS:
        assert f'"{flag}"' in kopfstück, (
            f"Flag {flag} fehlt in der dynamischen FLAG_NAMEN-Liste")

    # Bearbeiten pro Zeile + PUT voller Satz (kein Delta):
    assert "Bearbeiten" in block
    assert 'aktion === "flags"' in block
    assert "/admin/users/" in block and "/flags" in block
    assert '"PUT"' in block

    # Editor-Zeile wird ADJAZENT zur Benutzerzeile eingeschoben (inline):
    assert ".after(" in block

    # Backend-Key-Auflösung des Letzter-Admin-Schutzes:
    assert KEY_LETZTER_ADMIN in block


def test_panel_html_flageditor_admin_bypass_anzeige(client):
    """ADR-0003-Admin-Bypass im UI: bei is_admin-Nutzern werden die
    sechs Flag-Regler abgeblendet/disabled (wirksam sind sie ohnehin
    ALLE) und mit dem Hinweis 'implizit alle' versehen; is_admin selbst
    bleibt editierbar (Degradieren), das Backend hält den letzten Admin."""
    from test_admin_panel import EMAIL_ADMIN, als_angemeldet

    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    block = benutzer_script_block(html)

    assert "flags-implizit" in block, "Abblendungs-Klasse fehlt"
    assert "implizit alle" in block, "Bypass-Hinweis fehlt"
    assert ".disabled = !!nutzer.is_admin" in block, (
        "Flag-Regler müssen bei Admins disabled sein")
    # Der Admin-Regler selbst kennt KEINE disabled-Logik (sonst wäre
    # Degradieren unmöglich — das Backend hält den letzten Admin fest):
    assert "adminRegler.disabled" not in block
