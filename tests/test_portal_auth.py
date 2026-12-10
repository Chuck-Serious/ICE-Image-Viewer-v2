"""Auth-Flow-Tests über das HTTP-Interface (TB-2, ADR-0003).

Getestet werden ausschließlich die vorgegebenen Nahtstellen des Tickets –
die HTTP-Endpunkte gegen eine echte temporäre SQLite-Datei. Die Settings
werden per Konstruktor-Injektion (create_app(settings=...)) überschrieben,
ohne globale Mutation.
"""

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schema import init_database

#: Flag-Spalten der users-Tabelle (Reihenfolge fix, siehe app/schema.py, ADR-0003).
FLAG_SPALTEN = (
    "download",
    "upload",
    "rotate",
    "mark_private",
    "edit_description",
    "edit_capture_date",
)


def baue_app(verzeichnis):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher (HTTP-Testclient)."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def portal(tmp_path):
    """Liefert Client + DB-Pfad für einen Test."""
    client = baue_app(tmp_path)
    with client:
        yield SimpleNamespace(client=client, db_pfad=tmp_path / "viewer.sqlite3")


def seed_einladung(db_pfad, code, *, email="lisa@example.org", flags=None,
                   abgelaufen=False, benutzt=False):
    """Legt direkt in der DB einen Benutzer samt Invite-Code an (Test-Seeding)."""
    flags = flags or {}
    jetzt = datetime.now(timezone.utc)
    ablauf = jetzt - timedelta(hours=1) if abgelaufen else jetzt + timedelta(days=7)
    platzhalter = ",".join("?" * len(FLAG_SPALTEN))
    spalten = ",".join(FLAG_SPALTEN)
    werte = [1 if flags.get(s) else 0 for s in FLAG_SPALTEN]
    conn = sqlite3.connect(db_pfad)
    try:
        cur = conn.execute(
            f"INSERT INTO users (email, {spalten}, created_at)"
            f" VALUES (?, {platzhalter}, ?)",
            (email, *werte, jetzt.isoformat()),
        )
        conn.execute(
            "INSERT INTO invite_codes (code, user_id, created_at, expires_at, used_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, cur.lastrowid, jetzt.isoformat(), ablauf.isoformat(),
             jetzt.isoformat() if benutzt else None),
        )
        conn.commit()
    finally:
        conn.close()


def test_redeem_abgelaufener_code_wird_abgelehnt(portal):
    """Abgelaufener Code → 410, kein Cookie und keine devices-Zeile (ADR-0003)."""
    seed_einladung(portal.db_pfad, code="eing-alt999", abgelaufen=True)
    resp = portal.client.post("/auth/redeem", json={"code": "eing-alt999", "label": "Alter Laptop"})
    assert resp.status_code == 410
    assert "device_token" not in portal.client.cookies
    assert device_zeilen(portal.db_pfad) == []


def test_me_mit_cookie_liefert_email_flags_und_geraetelabel(portal):
    """GET /auth/me mit gesetztem Cookie → Flags und Gerätekennung aus der DB (ADR-0003)."""
    seed_einladung(portal.db_pfad, code="eing-abc123",
                   flags={"download": True, "rotate": True})
    portal.client.post("/auth/redeem", json={"code": "eing-abc123", "label": "iPad Familie"})
    resp = portal.client.get("/auth/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "lisa@example.org"
    assert body["device_label"] == "iPad Familie"
    assert body["flags"] == {
        "download": True,
        "upload": False,
        "rotate": True,
        "mark_private": False,
        "edit_description": False,
        "edit_capture_date": False,
    }


def test_me_ohne_oder_mit_ungueltigem_cookie_liefert_401(portal):
    """GET /auth/me ohne bzw. mit ungültigem Cookie → 401 (ADR-0003)."""
    assert portal.client.get("/auth/me").status_code == 401

    seed_einladung(portal.db_pfad, code="eing-abc123")
    portal.client.post("/auth/redeem", json={"code": "eing-abc123", "label": "Gerät A"})
    good = portal.client.cookies.get("device_token")
    portal.client.cookies.set("device_token", "fasel-" + good)
    assert portal.client.get("/auth/me").status_code == 401


def test_logout_loescht_geraetezeile_und_cookie(portal):
    """POST /auth/logout löscht die devices-Zeile und das Cookie (ADR-0003)."""
    seed_einladung(portal.db_pfad, code="eing-abc123")
    portal.client.post("/auth/redeem", json={"code": "eing-abc123", "label": "Tablett Wohnzimmer"})
    assert len(device_zeilen(portal.db_pfad)) == 1

    resp = portal.client.post("/auth/logout")
    assert resp.status_code in (200, 204)
    assert device_zeilen(portal.db_pfad) == []
    assert portal.client.cookies.get("device_token") in (None, "")


def test_request_access_offene_anfrage_ist_idempotent(portal):
    """User-Finding 10.12.: Ein erneuter Antrag fuer DIESELBE E-Mail
    erzeugt KEINE zweite pending-Zeile mehr — der Wiederholungsklick
    bestaetigt nur (Antwort status='haengig'), das Panel zeigt eine
    offene Anfrage, nicht ein Vielfaches; Gross-/Kleinschreibung und
    Whitespace spielen durch die Normalisierung keine Rolle."""
    erst = portal.client.post(
        "/auth/request-access", json={"email": "ida@example.org"}
    )
    assert erst.status_code == 202
    assert erst.json()["status"] == "pending"

    nochmals = portal.client.post(
        "/auth/request-access", json={"email": "IDA@example.org "}
    )
    assert nochmals.status_code == 202
    assert nochmals.json()["status"] == "haengig"

    conn = sqlite3.connect(portal.db_pfad)
    anzahl = conn.execute(
        "SELECT COUNT(*) FROM pending_requests WHERE email = ?",
        ("ida@example.org",),
    ).fetchone()[0]
    conn.close()
    assert anzahl == 1


def test_approve_erzeugt_einloesbaren_code_end_to_end(portal):
    """Anfrage → Freigabe (Code im Antwortbody) → Einlösung, integriert (ADR-0003)."""
    assert portal.client.post(
        "/auth/request-access", json={"email": "max@example.org"}
    ).status_code in (200, 202)

    pending = portal.client.get("/admin/pending", headers={"X-Admin-Token": "test-admin-token"})
    assert pending.status_code == 200
    assert any(e["email"] == "max@example.org" for e in pending.json()["items"])

    resp = portal.client.post(
        "/admin/approve",
        json={"email": "max@example.org"},
        headers={"X-Admin-Token": "test-admin-token"},
    )
    assert resp.status_code == 200
    code = resp.json()["code"]
    assert code

    conn = sqlite3.connect(portal.db_pfad)
    status = conn.execute(
        "SELECT status FROM pending_requests WHERE email = ?", ("max@example.org",)
    ).fetchone()[0]
    conn.close()
    assert status == "approved"

    resp = portal.client.post("/auth/redeem", json={"code": code, "label": "Pixel Max"})
    assert resp.status_code == 200
    assert len(device_zeilen(portal.db_pfad)) == 1


def test_admin_users_voreintrag_flags_wirken_in_me_und_db(portal):
    """Voreintrag via /admin/users: Flags stehen in der DB und wirken in /auth/me (Naht 8, ADR-0006)."""
    resp = portal.client.post(
        "/admin/users",
        json={
            "email": "opa@example.org",
            "download": True,
            "edit_description": True,
            "is_admin": False,
        },
        headers={"X-Admin-Token": "test-admin-token"},
    )
    assert resp.status_code in (200, 201)
    code = resp.json()["code"]
    assert code

    # Schema-Integrität: Flags liegen als 0/1-Integer in users.
    conn = sqlite3.connect(portal.db_pfad)
    zeile = conn.execute(
        "SELECT download, upload, rotate, mark_private, edit_description,"
        " edit_capture_date, is_admin FROM users WHERE email = ?",
        ("opa@example.org",),
    ).fetchone()
    conn.close()
    assert zeile == (1, 0, 0, 0, 1, 0, 0)

    assert portal.client.post(
        "/auth/redeem", json={"code": code, "label": "PC Opa"}
    ).status_code == 200
    body = portal.client.get("/auth/me").json()
    assert body["flags"]["download"] is True
    assert body["flags"]["edit_description"] is True
    assert body["flags"]["upload"] is False
    assert body["is_admin"] is False


def device_zeilen(db_pfad):
    """Alle devices-Zeilen als Tupel (label, token_hash)."""
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute("SELECT label, token_hash FROM devices").fetchall()
    finally:
        conn.close()


def test_redeem_gueltiger_code_setzt_cookie_und_geraetezeile(portal):
    """Gültiger Code → 200, HttpOnly-Cookie, devices-Zeile mit SHA256-Hash statt Klartext (ADR-0003)."""
    seed_einladung(portal.db_pfad, code="eing-abc123")
    resp = portal.client.post("/auth/redeem", json={"code": "eing-abc123", "label": "iPhone Lisa"})
    assert resp.status_code == 200

    cookie_header = resp.headers["set-cookie"].lower()
    assert "device_token=" in cookie_header
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header

    token = portal.client.cookies.get("device_token")
    assert token

    zeilen = device_zeilen(portal.db_pfad)
    assert len(zeilen) == 1
    label, token_hash = zeilen[0]
    assert label == "iPhone Lisa"
    assert token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token_hash != token  # niemals Klartext in der DB


def test_anmeldestatus_eröffnet_die_maskezustaende(portal):
    """User-Design 10.12. (Probe-Endpoint der Progressiv-Enthuellung):
    POST /auth/anmeldestatus meldet dem FE, welcher Folgeschritt fuer
    die E-Mail existiert — 'unbekannt' vor allem, 'haengig' nach Antrag,
    'freigabe' nach Freigabe (unbenutzter, unabgelaufener Code), wieder
    'unbekannt' nach Einloesung. Das dev-login-404 bleibt unangetastet
    (bewusst kein Rueckschluss dort — die Erkundung ist eigener Vertrag)."""
    c = portal.client

    def erkundung(email):
        return c.post("/auth/anmeldestatus",
                      json={"email": email}).json()["status"]

    assert erkundung("erna@example.org") == "unbekannt"

    assert c.post("/auth/request-access",
                  json={"email": "erna@example.org"}).status_code == 202
    assert erkundung("ERNA@example.org ") == "haengig", (
        "Normalisierte Wiederhol-Erkundung sieht die offene Anfrage nicht")

    freigabe = c.post("/admin/approve", json={"email": "erna@example.org"},
                      headers={"X-Admin-Token": "test-admin-token"})
    assert freigabe.status_code == 200
    assert erkundung("erna@example.org") == "freigabe", (
        "Nach der Freigabe bleibt der Einloese-Schritt verborgen")

    c.post("/auth/redeem",
           json={"code": freigabe.json()["code"], "label": "Nagel-Geraet"})
    assert erkundung("erna@example.org") == "unbekannt", (
        "Nach der Einloesung wird der Status nicht neutralisiert "
        "(ein neuer Antrag muss wieder moeglich sein)")


def _maske_rows(db_pfad, ziel):
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM maske_versuche WHERE ziel = ?", (ziel,)
        ).fetchone()[0]
    finally:
        conn.close()


def _saee_versuche(db_pfad, ziel, anzahl, stunden_alt):
    """Legt Versuche zurückliegend an (ISO minus Stunden)."""
    frueher = (datetime.now(timezone.utc) -
               timedelta(hours=stunden_alt)).isoformat()
    conn = sqlite3.connect(db_pfad)
    with conn:
        for _ in range(anzahl):
            conn.execute(
                "INSERT INTO maske_versuche (ip, ziel, ts)"
                " VALUES ('testclient', ?, ?)",
                (ziel, frueher),
            )
    conn.close()


def test_einloesen_hat_eine_unsichtbare_stundensperre(portal):
    """Ergaenzung 10.12. II (User: max. 3 Versuche/h/IP): Ueber der Limite
    antwortet /auth/redeem EXAKT wie bei falschem Code (401, gleicher
    Detailkoerpers) — die Sperre selbst ist nicht ablesbar, kein
    schnellerer/zusaetzlicher Fehlerkoerper. Falschversuche werden auch
    UEber der Limite registriert (versucht ist versucht).

    TESTPHASE-robust: gesaet wird die AKTUELLE Limite-Konstante, nicht
    die magische Zahl 3 — die Semantik (Saen = Limite, Knapp-drueber =
    Riegel) bleibt bei jedem Konstantenstand identisch."""
    from app.maske_limite import EINLOESE_LIMITE

    seed_einladung(portal.db_pfad, "lim-abc123456789")
    _saee_versuche(portal.db_pfad, "einloesen", EINLOESE_LIMITE,
                   stunden_alt=0)

    ueber_limite = portal.client.post(
        "/auth/redeem", json={"code": "ganz-falsch!", "label": "Riegel"})
    frisch = portal.client.post(
        "/auth/redeem", json={"code": "lim-abc123456789", "label": "Riegel"})
    assert ueber_limite.status_code == 401, (
        "Ueber der Limite duerfen Codelaesie nicht anders aussehen als "
        "falsche Codes")
    assert frisch.status_code == 401, (
        "Auch der gueltige Code wird oben angelunken — spaetestens beim "
        "vielleicht nächsten Versuchsslot wieder verdeutlichbar")
    assert _maske_rows(portal.db_pfad, "einloesen") == EINLOESE_LIMITE + 2, (
        "Abgelehnte Versuche müssen mitgezählt werden (Anti-Pendeln)")


def test_einloesen_regelmassige_arbeit_bleibt_unbegrenzt(portal):
    """Aeltere als eine Stunde fischen nicht mehr ins Kontingent — die
    rollierende Stunde ist Stabilzustand, kein Kalendertags-Damm."""
    seed_einladung(portal.db_pfad, "alt-abc123456789")
    _saee_versuche(portal.db_pfad, "einloesen", 7, stunden_alt=2)
    resp = portal.client.post(
        "/auth/redeem", json={"code": "alt-abc123456789", "label": "Aktiv"})
    assert resp.status_code == 200, (
        "Vor-stunden alte Versuche liegen ausserhalb des Fensters und "
        "duerfen nicht bremsen")


def test_anmelden_max_drei_pro_stunde_je_ip(portal):
    """Ergaenzung 10.12. II: Mehr als 3 Anmeldeversuche je Stunde und IP
    (auch mit unterschiedlichen Adressen) — der vierte wird genauso 404
    wie jeder andere Ausschluss, NUR eben registriert. Eigener Client
    mit EINGESCHALTETEM Dev-Gate: der Feature-aus-Fruh-404 kostet
    bewusst nichts (toter Endpunkt ist kein Anmeldeversuch)."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        media_path=str(portal.db_pfad.parent / "images"),
        db_path=str(portal.db_pfad),
        admin_token="test-admin-token",
        cookie_secure=False,
        dev_autologin_emails=(
            "probe-x@example.org", "probe-y@example.org"),
    )
    from app.maske_limite import ANMELDEN_LIMITE

    _saee_versuche(portal.db_pfad, "anmelden", ANMELDEN_LIMITE, stunden_alt=0)
    mit_gate = TestClient(create_app(settings=settings))
    with mit_gate:
        for mail in ("probe-x@example.org", "probe-y@example.org"):
            mit_gate.post("/dev/login", json={"email": mail})
    assert _maske_rows(portal.db_pfad, "anmelden") >= ANMELDEN_LIMITE + 2, (
        "Ueber der Limite laeuft die Registrierung weiter (Anti-Pendeln)")


def test_erfolgserkundung_und_antrag_haben_breite_riegel(portal):
    """Ergaenzung 10.12. II: Adressen-Kundschaft über anmeldestatus /
    request-access wird begrenzt (Riegel 9 je Stunde/IP) —
    im Überschreitfall verhält sich BEIDES wie 'unbekannt'/normale
    202-Annahme, ohne INSERT: fuer die eigentliche Unterscheidung in keinem Fall lesbar.

    TESTPHASE-robust: Riegel-Konstanten statt magischer Neunen."""
    from app.maske_limite import ANMELDESTATUS_RIEGEL, ANTRAG_RIEGEL

    _saee_versuche(portal.db_pfad, "anmeldestatus", ANMELDESTATUS_RIEGEL,
                   stunden_alt=0)
    status = portal.client.post(
        "/auth/anmeldestatus", json={"email": "lauscher@example.org"})
    assert status.status_code == 200
    assert status.json()["status"] == "unbekannt", (
        "Der Anmeldestatus-Riegel muss als 'unbekannt' durchscheinen")

    _saee_versuche(portal.db_pfad, "antrag", ANTRAG_RIEGEL, stunden_alt=0)
    antrag = portal.client.post(
        "/auth/request-access", json={"email": "lauscher@example.org"})
    assert antrag.status_code == 202, (
        "Der Antrag-Riegel muss wie die normale Annahme wirken")
    conn = sqlite3.connect(portal.db_pfad)
    zeilen = conn.execute(
        "SELECT COUNT(*) FROM pending_requests WHERE email = ?",
        ("lauscher@example.org",),
    ).fetchone()[0]
    conn.close()
    assert zeilen == 0, (
        "Im Riegel-Fall duldet die Stillannahme keinen INSERT "
        "(sonst waere Spam trotz Limite durchgelassen)")


def _outbox_zeilen(db_pfad, ereignis=None):
    """Outbox-Inhalt kompakt lesen ((ereignis, empfaenger_json, parameter_dict))."""
    conn = sqlite3.connect(db_pfad)
    try:
        if ereignis is None:
            zeilen = conn.execute(
                "SELECT ereignis, empfaenger, parameter FROM melden_outbox"
            ).fetchall()
        else:
            zeilen = conn.execute(
                "SELECT ereignis, empfaenger, parameter FROM melden_outbox"
                " WHERE ereignis = ?", (ereignis,)
            ).fetchall()
        return [
            (ereignis_, json.loads(empfaenger), json.loads(parameter))
            for ereignis_, empfaenger, parameter in zeilen
        ]
    finally:
        conn.close()


def test_redeem_erfolg_reiht_genau_eine_einloesung_ein(portal):
    """T4-POSITIV-Nagel (Spec-Anschluss): nach dem Token-INSERT reiht
    /auth/redeem genau EINE 'einloesung'-Meldung ein — Parameter: E-Mail
    normalisiert, Geraetelabel aus dem Body."""
    seed_einladung(portal.db_pfad, "eing-hook1", email="Hook@example.org")
    portal.client.post(
        "/auth/redeem", json={"code": "eing-hook1", "label": "iPad Küche"})

    zeilen = _outbox_zeilen(portal.db_pfad, "einloesung")
    assert len(zeilen) == 1, (
        "Ein gelungener Einloesefeuert exakt eine Meldung")
    parameter = zeilen[0][2]
    assert parameter["email"] == "hook@example.org", (
        "Die E-Mail geht normalisiert in die Meldung")
    assert parameter["geraet"] == "iPad Küche", (
        "Das Geraetelabel stammt aus dem Einloese-Body")


def test_redeem_misserfolg_reiht_nichts_ein(portal):
    """T4-NEGATIV-Nagel: ein scheiterndes Einloesen (unbekannter Code)
    erzeugt KEINE Meldung — Einreihung haengt am Erfolgszyclus."""
    seed_einladung(portal.db_pfad, "eing-hook2", email="lisa@example.org")
    portal.client.post(
        "/auth/redeem", json={"code": "voellig-falsch", "label": "Testgeraet"})

    assert _outbox_zeilen(portal.db_pfad) == [], (
        "Ein Misserfolg darf die Outbox nicht beruehren")


def _gate_client(tmp_path, adressen):
    """Portal-Client mit EINGESCHALTETEM Dev-Autologin (T2-Muster:
    Settings-Feld als Tupel; lifespan via Kontextmanager)."""
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
        dev_autologin_emails=tuple(adressen),
    )
    return TestClient(create_app(settings=settings))


def test_devlogin_erfolg_reiht_genau_eine_einloesung_ein(tmp_path):
    """T4-POSITIV-Nagel: nach dem Token-INSERT reiht /dev/login genau
    EINE 'einloesung'-Meldung ein (Geraetelabel = dev-autologin)."""
    client = _gate_client(tmp_path, ["gate@example.org"])
    with client:
        # Erst der lifespan-Start legt das Portalschema an — danach seeden.
        seed_einladung(tmp_path / "viewer.sqlite3", "eing-gate1",
                       email="gate@example.org")
        client.post("/dev/login", json={"email": "gate@example.org"})

    zeilen = _outbox_zeilen(tmp_path / "viewer.sqlite3", "einloesung")
    assert len(zeilen) == 1, "Autologin feuert exakt eine Meldung"
    assert zeilen[0][2]["email"] == "gate@example.org"
    assert zeilen[0][2]["geraet"] == "dev-autologin"


def test_devlogin_misserfolg_reiht_nichts_ein(tmp_path):
    """T4-NEGATIV-Nagel: Ablehnungsfaelle (unbekannte Adresse trotz
    eingeschaltetem Feature) erzeugen KEINE Meldung."""
    client = _gate_client(tmp_path, ["gate@example.org"])
    with client:
        seed_einladung(tmp_path / "viewer.sqlite3", "eing-gate2",
                       email="gate@example.org")
        client.post("/dev/login", json={"email": "fremd@example.org"})

    assert _outbox_zeilen(tmp_path / "viewer.sqlite3") == [], (
        "Abgelehnte Autologins duerfen die Outbox nicht beruehren")


def test_cross_hook_redeem_dann_devlogin_eine_meldung(tmp_path):
    """T4-CROSS-Nagel (Spec: 'redeem+devlogin gleiche Mail < 60 s ->
    1 Meldung'): der reale Ablauf — Einlösen, Neuladen, Autologin —
    produziert trotz natuerlich verschiedener Geraetelabels GENAU EINE
    'einloesung'-Zeile (T4-Auslegung: geraet ist Metrik, die Dedupe-
    Identitaet ist die E-Mail)."""
    client = _gate_client(tmp_path, ["cross@example.org"])
    with client:
        seed_einladung(tmp_path / "viewer.sqlite3", "eing-cross",
                       email="cross@example.org")
        client.post(
            "/auth/redeem",
            json={"code": "eing-cross", "label": "Pixel Max"})
        client.post("/dev/login", json={"email": "cross@example.org"})

    zeilen = _outbox_zeilen(tmp_path / "viewer.sqlite3", "einloesung")
    assert len(zeilen) == 1, (
        "Cross-Hook-Doppel Feuer muss auf EINE Meldung gekuerzt werden")
    # Das Label der ERSTEN Zeile bleibt Rendermetrik (Payloaderbe des
    # Einloesens), nicht das zweite:
    assert zeilen[0][2]["geraet"] == "Pixel Max"


# ══════════ T5 — Zulassungs-Hooks (anfrage_neu + freigabe) ══════════

def test_antrag_erfolg_reiht_genau_eine_anfrage_neu_ein(portal):
    """T5-POSITIV-Nagel: ein FRISCHER Antrag (202, INSERT) reiht genau
    EINE 'anfrage_neu'-Meldung ein — E-Mail normalisiert."""
    antwort = portal.client.post(
        "/auth/request-access", json={"email": "Neu.Antrag@Example.org"})
    assert antwort.status_code == 202

    zeilen = _outbox_zeilen(portal.db_pfad, "anfrage_neu")
    assert len(zeilen) == 1, "Ein neuer Antrag = eine Meldung"
    assert zeilen[0][2]["email"] == "neu.antrag@example.org", (
        "Die E-Mail geht normalisiert in die Meldung")


def test_antrag_wiederholung_laesst_es_bei_einer_meldung(portal):
    """T5-DEDUPE-Nagel über den Endpunkt: der idempotente Zweitklick
    (Antwort 'haengig') feuert NICHTS nach — binnen 60 s bleibt es bei
    EINER Meldung (T4-Auslegung Dedupe, hier über den echten Weg)."""
    portal.client.post("/auth/request-access",
                       json={"email": "doppelt@example.org"})
    zweiter = portal.client.post(
        "/auth/request-access", json={"email": "doppelt@example.org"})
    assert zweiter.status_code == 202

    assert len(_outbox_zeilen(portal.db_pfad, "anfrage_neu")) == 1, (
        "Wiederholungsantrag bleibt meldungsstumm")


def test_freigabe_reiht_meldung_mit_code_und_admin_empfaenger_ein(portal):
    """T5-POSITIV-Nagel (über /admin/approve — der GETEILTE Kern
    TB-19b bedient auch die Panel-Route): die Freigabe reiht eine
    'freigabe'-Meldung MIT dem Klartext-Code ein; Empfänger sind die
    Admins MIT signal_nummer (hier: der vorab geseedete)."""
    conn = sqlite3.connect(portal.db_pfad)
    conn.execute(
        "INSERT INTO users (email, created_at, is_admin, signal_nummer)"
        " VALUES ('pult@example.org', '2026-12-10T10:00:00+00:00', 1,"
        " '+4179000111')")
    conn.commit()
    admin_id = conn.execute(
        "SELECT id FROM users WHERE email = 'pult@example.org'"
    ).fetchone()[0]
    conn.close()

    portal.client.post("/auth/request-access",
                       json={"email": "Zulas@Example.org"})
    antwort = portal.client.post(
        "/admin/approve",
        json={"email": "Zulas@Example.org"},
        headers={"X-Admin-Token": "test-admin-token"})
    assert antwort.status_code == 200
    code = antwort.json()["code"]

    zeilen = _outbox_zeilen(portal.db_pfad, "freigabe")
    assert len(zeilen) == 1, "Eine Freigabe = eine Meldung"
    assert zeilen[0][2]["email"] == "zulas@example.org"
    assert zeilen[0][2]["code"] == code, (
        "Der Code geht im KLARTEXT in die Meldung (Spec: privater Kanal)")
    assert zeilen[0][1] == [admin_id], (
        "Empfängerkreis = Admins mit signal_nummer")


def test_freigabe_ungueltige_email_nichts_in_der_outbox(portal):
    """T5-NEGATIV-Nagel: eine abgewiesene Freigabe (422) berührt die
    Outbox nicht."""
    antwort = portal.client.post(
        "/admin/approve", json={"email": ""},
        headers={"X-Admin-Token": "test-admin-token"})
    assert antwort.status_code == 422
    assert _outbox_zeilen(portal.db_pfad) == [], (
        "Abgewiesene Freigaben duerfen die Outbox nicht beruehren")
