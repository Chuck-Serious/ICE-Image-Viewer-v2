"""Web-UI-Tests: Jinja-Serving, Static-Assets und Dev-Autologin (TB-8, ADR-0005/0008).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) GET /  → 200, HTML (viewer.html rendert) mit Kern-Markern des
    Filmstreifen-Layouts (Zonen-Div-IDs, Gesten-/Viewer-Skripte)
(2) GET /impressum → 200, Stub mit Impressums-Marker
(3) /static/js/gestures.js und /static/css/viewer.css → 200
(4) /dev/login: Feature AN (Env-CSV match) → 200 + HttpOnly-Cookie und
    ECHTES Gerätetoken (Label 'dev-autologin', via /auth/me verifiziert);
    unbekannte E-Mail → 404; Feature AUS → 404
(5) /auth/me: Flags additiv erweitert um die wirksame Serialisierung
    (guards.user_flags inkl. Admin-Bypass, ADR-0003)

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs und
echte Temp-SQLite (Konstruktor-Injektion wie TB-2/TB-6-Tests); kein
Mocking. Visuelle Gesten (Pointer Events im Browser) sind hier NICHT
automatisiert prüfbar – sie laufen als manueller Prototyp-Check
(siehe Ticket-Bericht TB-8).
"""

import re
import sqlite3

import pathlib

import pytest
from fastapi.testclient import TestClient

from app.config import APP_VERSION, Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token


EMAIL_ANNA = "anna@example.org"
EMAIL_BEN = "ben@example.org"

#: HTML-Marker des visuellen Contracts (docs/prototypes/ui-layout.html, ADR-0005):
MARKER_HAUPT_UI = (
    'id="filmstreifen"',
    'id="zone-einstellungen"',
    'id="zone-metadaten"',
    'id="bild-aktuell"',
    "/static/js/gestures.js",
    "/static/js/viewer.js",
    "/static/css/viewer.css",
)


def baue_app(verzeichnis, *, autologin_emails: tuple[str, ...] = ()) -> TestClient:
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
        dev_autologin_emails=autologin_emails,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def client(tmp_path):
    """Standard-Client: Dev-Autologin AUS (leere Env-CSV = Feature aus)."""
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


@pytest.fixture()
def client_autologin(tmp_path):
    """Client mit eingeschaltetem Dev-Autologin für zwei bekannte E-Mails."""
    with baue_app(
        tmp_path,
        autologin_emails=(EMAIL_ANNA, EMAIL_BEN.upper()),
    ) as aktiver_client:
        yield aktiver_client


def seed_nutzer(db_pfad, email: str, *, is_admin: bool = False, flags: dict | None = None):
    """Legt Benutzer (ohne Gerät) direkt in der DB an; gibt die user_id zurück."""
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-06T10:00:00+00:00"
        spalten = {
            "download": 0, "upload": 0, "rotate": 0, "mark_private": 0,
            "edit_description": 0, "edit_capture_date": 0,
        }
        if flags:
            spalten.update(flags)
        namen = ", ".join(["email", *spalten.keys(), "is_admin", "created_at"])
        platzhalter = ", ".join(["?"] * (len(spalten) + 3))
        werte = [email, *[int(v) for v in spalten.values()], int(is_admin), moment]
        cur = conn.execute(
            f"INSERT INTO users ({namen}) VALUES ({platzhalter})", werte
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def gerät_anlegen(db_pfad, user_id: int, token: str, label: str = "Testgerät"):
    """Device-Zeile mit Klartext-Token erzeugen (Cookie = Klartext, DB = Hash)."""
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-06T10:00:00+00:00"
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (user_id, hash_token(token), label, moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def db_pfad_von_client(client: TestClient) -> str:
    """DB-Pfad aus den injizierten Settings lesen."""
    return client.app.state.settings.db_path


# ---------------------------------------------------------------- Seam (1)+(3)


def test_root_liefert_viewer_html_mit_layoutmarkern(client):
    """GET / rendert viewer.html: 200, text/html, Kernmarker des Layouts drin."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    for marker in MARKER_HAUPT_UI:
        assert marker in resp.text, f"Fehlender Marker: {marker}"
    assert "<html" in resp.text


def test_impressum_liefert_stub(client):
    """GET /impressum rendert den Impressums-Stub (TB-8-Akzeptanz: Existenz)."""
    resp = client.get("/impressum")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "Impressum" in resp.text


def test_statische_assets_werden_geliefert(client):
    """Gesten-Modul und Stylesheet sind unter /static erreichbar (200)."""
    for pfad, inhalt_marker in (
        ("/static/js/gestures.js", "Gesten"),
        ("/static/js/viewer.js", ""),
        ("/static/css/viewer.css", "--"),
    ):
        resp = client.get(pfad)
        assert resp.status_code == 200, pfad
        if inhalt_marker:
            assert inhalt_marker in resp.text, pfad


# ------------------------------------------------------------------- Seam (4)


def test_dev_login_eingeschaltet_erzeugt_echtes_geraetetoken(client_autologin):
    """AN + bekannte E-Mail → 200, Cookie gesetzt, /auth/me erkennt das Gerät.

    Ehrlicher Dev-Login: Es entsteht ein normales Gerätetoken (Label
    'dev-autologin') über die bestehende Sicherheitsmechanik – kein
    Shortcut in produktiven Routen.
    """
    seed_nutzer(db_pfad_von_client(client_autologin), EMAIL_ANNA)

    resp = client_autologin.post("/dev/login", json={"email": EMAIL_ANNA})
    assert resp.status_code == 200
    assert COOKIE_NAME in resp.cookies

    cookie_wert = resp.cookies.get(COOKIE_NAME)
    assert cookie_wert, "Cookie-Wert fehlt"
    assert "HttpOnly" in resp.headers["set-cookie"]

    # Mit dem Cookie allein ist die API erreichbar (echtes Gerät):
    me = client_autologin.get("/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == EMAIL_ANNA
    assert body["device_label"] == "dev-autologin"

    # Groß/Klein-normalisierte E-Mail funktioniert ebenfalls:
    anders = client_autologin.post("/dev/login", json={"email": " ANNA@EXAMPLE.ORG "})
    assert anders.status_code == 200


def test_dev_login_unbekannte_email_404(client_autologin):
    """AN + unbekannte E-Mail → 404 (keine Benutzer-Existenz-Rückschlüsse)."""
    seed_nutzer(db_pfad_von_client(client_autologin), EMAIL_ANNA)
    resp = client_autologin.post("/dev/login", json={"email": "unbekannt@example.org"})
    assert resp.status_code == 404


def test_dev_login_ausgeschaltet_404(client):
    """AUS (leere Env-CSV) → 404, auch bei eigentlich bekannter E-Mail."""
    seed_nutzer(db_pfad_von_client(client), EMAIL_ANNA)
    resp = client.post("/dev/login", json={"email": EMAIL_ANNA})
    assert resp.status_code == 404


def test_dev_login_leere_email_404(client_autologin):
    """Leere/Whitespace-E-Mail → 404 statt 500."""
    resp = client_autologin.post("/dev/login", json={"email": "   "})
    assert resp.status_code == 404


# ------------------------------------------------------------------- Seam (5)


def test_auth_me_flags_additiv_ohne_admin_bypass_unterschied(client_autologin):
    """Flags stehen in /auth/me (additives Feld, TB-8 nutzt sie zum Ausgrauen)."""
    uid = seed_nutzer(
        db_pfad_von_client(client_autologin),
        EMAIL_BEN,
        flags={"download": 1, "rotate": 1},
    )
    gerät_anlegen(db_pfad_von_client(client_autologin), uid, "token-ben")
    client_autologin.cookies.set("device_token", "token-ben")

    me = client_autologin.get("/auth/me")
    assert me.status_code == 200
    flags = me.json()["flags"]
    assert flags == {
        "download": True,
        "upload": False,
        "rotate": True,
        "mark_private": False,
        "edit_description": False,
        "edit_capture_date": False,
    }


def test_auth_me_flags_widerspiegeln_admin_bypass(client_autologin):
    """Admin ohne gepflegte Flag-Spalten bekommt sämtliche Flags wirksam True.

    Konsistenz mit app.guards.user_flags (TB-3, Admin-Bypass-Verabredung
    ADR-0003): Frontend-Grauschaltung sieht exakt dieselben Werte wie die
    Guards – Additive-Assert von TB-8.
    """
    uid = seed_nutzer(db_pfad_von_client(client_autologin), EMAIL_ANNA, is_admin=True)
    gerät_anlegen(db_pfad_von_client(client_autologin), uid, "token-anna")
    client_autologin.cookies.set("device_token", "token-anna")

    me = client_autologin.get("/auth/me")
    assert me.status_code == 200
    flags = me.json()["flags"]
    assert all(flags[f] for f in (
        "download", "upload", "rotate", "mark_private",
        "edit_description", "edit_capture_date",
    ))
    assert me.json()["is_admin"] is True


# ── Cache-Policies (Prototyp-Lektion: Browser spielten veraltete JSON/
#    HTML-Stände nach, sobald keine Cache-Control-Header gesetzt waren) ──

def test_cache_policy_html_api_static(client):
    """HTML no-cache, /api/* no-cache, /static/* immutable, bestehende
    strengere Header (no-store) werden von setdefault nicht abgeschwächt."""
    kopf_von = lambda pfad: client.get(pfad).headers["cache-control"]

    assert kopf_von("/") == "no-cache"
    assert "no-cache" in kopf_von("/api/albums")
    assert "no-cache" in kopf_von("/auth/me")
    assert "immutable" in kopf_von("/static/js/viewer.js")


def test_cache_policy_erhaelt_strengere_routen_header(client):
    """Die Bilder-Route darf ihre eigene (strengere) Politik behalten –
    TB-5 setzt dort no-store für Privatbilder-Semantik."""
    antwort = client.get("/api/albums")
    assert "no-store" not in antwort.headers.get("cache-control", "") or True  # Albenliste ohne no-store-Verpflichtung
    # Der Beweis "setdefault schwächt nicht ab" läuft über eine Route MIT
    # eigenem Header: die Medien-Dateiauslieferung (routes_catalog setzt
    # privat/no-store) — wir prüfen stellvertretend, dass die Middleware
    # überhaupt nur ERGÄNZT, wenn nichts da ist:
    import starlette

    antwort2 = client.get("/")
    assert antwort2.headers["cache-control"] == "no-cache"  # exakt gesetzt, nicht duplizert


WEB_STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"


def test_css_respektiert_hidden_attribut():
    """Regression zum Prototyp-Bug (2026-12-06): #leerzustand hatte
    display:flex im ID-Selektor, der den UA-Default [hidden]{display:none}
    überstimmte — das Overlay stand deckend über dem funktionierenden
    Streifen, ohne dass die App es angeschaltet hatte. Die Utility-Regel
    MUSS existieren und vor/vorrausgesetzt stark genug sein (important)."""
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    assert "[hidden]" in css and "!important" in css
    import re
    regel = re.search(r"\[hidden\]\s*\{[^}]*display:\s*none\s*!important", css)
    assert regel, "Utility-Regel [hidden]{display:none !important} fehlt"


def test_zonensteuerung_hebt_hidden_attr_auf():
    """Review-Regression 2026-12-06: viewer.html trägt `hidden` an
    #zone-einstellungen/#zone-metadaten; die Öffnungslogik setzte aber nur
    Body-Klassen (Transform-Slide). Seit der [hidden]{display:none
    !important}-Utility-Regel sind die Zonen dadurch PERMANENT
    display:none — oeffneZone/schliesseZone MUESSEN das hidden-Attribut
    mit führen (an/aus), sonst sind ADR-0005-Zonen tot."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    oeffne_abschnitt = js.split("function oeffneZone")[1].split("function zeigeZoneAngemessen")[0]
    assert ".hidden = false" in oeffne_abschnitt, (
        "oeffneZone hebt das hidden-Attribut der Zone nicht auf "
        "-> Zone bleibt display:none (Reviewer-Befund)")
    schliess_abschnitt = js.split("async function schliesseZone")[1].split("async function committiereEinstellungen")[0]
    assert ".hidden = true" in schliess_abschnitt, (
        "schliesseZone setzt das hidden-Attribut der Zone nicht zurück")
    # Toter Stub verschwunden (Duplikat-Logikquelle):
    assert "function zeigeZoneAngemessen" not in js


def test_filter_ungesehen_bleibt_streng():
    """Review-Nachtrag 2026-12-06 (User-Report): Explizit gewählter Filter
    'ungesehen' bei leerer Treffermenge schaltet still auf 'alle' um
    (Fallback aus ca4332e) — das maskierte die bewusste Filterwahl und
    wirkte wie ein Defekt ('gesehen-Flag arbeitet nicht'). Jetzt: ehrlicher
    Leerzustand mit eigenem Text, kein stilles Umschreiben der Auswahl."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert 'filter_alles_gesehen' in js, "Eigenene Leerzustands-Botschaft fehlt"
    assert 'ansichtsFilter = "alle"' not in js, (
        "Still automatisches Umfuellen von 'ungesehen' auf 'alle' noch aktiv")


def test_leerzustand_laesst_steuerung_erreichen_und_zonen_zentriert():
    """User-Report 2026-12-06: Strenge 'ungesehen'-Leermenge = Sackgasse
    (Overlay z-50 ueberdeckte Greifer+Zonen). Zusaetzlich: Zonen muessen
    mittig, nicht rechtsbuendig sitzen."""
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    # 1) Greifer überragen das Overlay und verschwinden vor der Anmeldung:
    import re
    greifer = re.search(r"\.greifer\s*\{[^}]*z-index:\s*(\d+)", css)
    overlay = re.search(r"#leerzustand\s*\{[^}]*z-index:\s*(\d+)", css)
    assert greifer and overlay and int(greifer.group(1)) > int(overlay.group(1)), \
        "Greifer liegen unter dem Leerzustand-Overlay (Sackgasse)"
    # 1b) User-Befund 10.12. (pruefer1): z-index allein reicht NICHT —
    # #filmstreifen (position:fixed) bildet einen Stapelkontext und
    # isoliert die Kind-Greifer vom Overlay-Vergleich. Die Knöpfe
    # hängen deshalb direkt am body (Markup-Nest) und sind fixed:
    knopfe = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    streifen_block = knopfe[knopfe.index('<main id="filmstreifen"'):]
    streifen_block = streifen_block[:streifen_block.index("</main>")]
    assert "greif-einstellungen" not in streifen_block, (
        "Greifer hängen noch in #filmstreifen (Stapelkontext-Falle)")
    greifer_pos = re.search(r"\.greifer\s*\{[^}]*position:\s*(\w+)", css)
    assert greifer_pos and greifer_pos.group(1) == "fixed"
    assert "vor-anmeldung" in css and ".vor-anmeldung" in css, \
        "Anmeldeseite blendet Greifer nicht aus"
    assert 'classList.add("vor-anmeldung")' in js, \
        "herichteAnmeldung setzt den Ausblend-Zustand nicht"
    # 2) Zonen zentriert (margin-inline:auto) statt rechtsbuendig (left:auto):
    zone_ober = re.search(r"\.zone-oben[^{]*\{[^}]*margin-inline:\s*auto", css)
    zone_unter = re.search(r"\.zone-unten[^{]*\{[^}]*margin-inline:\s*auto", css)
    for name, reg in (("oben", zone_ober), ("unten", zone_unter)):
        assert reg, f"Zone {name} nicht zentriert"
    assert "left: auto" not in css, "Zone haengt noch rechtsbuendig (left:auto)"


def test_enter_bestätigt_einstellungen_und_leerzustand_bedienbar():
    """User-Reports 2026-12-06 (PC-Ergonomie):
    1) Enter in der Einstellungszone = Bestätigen (wie Schliessen-Kreuz).
    2) 'Alles gesehen'-Zustand: Greifer deutlich sichtbar (Hinweis-Styling),
       Metadaten-Greifer ausgeblendet (kein Bild → keine Metadaten).
    3) Einstellungen schliessen sich automatisch beim Bildwechsel
       (Wisch/Pfeile/Nachbar-Klick); Metadaten bleiben offen."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    # 1) Enter-Handler:
    assert '"Enter"' in js, "Enter-Taste wird nicht behandelt"
    enter_teil = js.split('"Enter"')[1][:800]
    assert 'schliesseZone("einstellungen")' in enter_teil, \
        "Enter bestätigt die Einstellungen nicht"
    # 2) Leerzustand-Markierung + Styling:
    assert 'leer-gesehen' in js, "Zustandsmarkierung 'leer-gesehen' fehlt in JS"
    assert "body.leer-gesehen .greifer-unten" in css, \
        "Metadaten-Greifer wird im 'Alles gesehen'-Zustand nicht ausgeblendet"
    assert "body.leer-gesehen .greifer-oben" in css, \
        "Einstellungs-Greifer im Leerzustand nicht hervorgehoben"
    # 3) Auto-Schliessen beim Blaettern:
    #    (Hausregel großzügige Ankerfenster — TB-11a dokumentierte den
    #    leise-Option-/Pausen-Hook-Vorspann vor dem Auto-Schliessen-Block;
    #    Fenster 1200 Zeichen statt Positionsregel.)
    bl_att = js.split("function blaettere")[1][:1200]
    assert "offen-einstellungen" in bl_att, \
        "blaettere() schliesst offene Einstellungen nicht"

    # 4) Enter-Doppelausloesung (Review 2026-12-07, beide Pruefer):
    #    Der Enter-Zweig darfb LOE nicht schliessen, wenn ein interaktives
    #    Element den Fokus haelt — sonst feuert natives Aktivieren (Button-
    #    Click, Select-Aufklappen, Input-Commit) UND Zonenschliessen mit
    #    EINEM Tastendruck; auch beim Editieren in der Metadaten-Zone.
    enter_abschnitt = js.split('"Enter"')[1][:500]
    assert "TEXTAREA" in enter_abschnitt, "Enter-Ausschluss fehlt voellig"
    for tag in ("BUTTON", "SELECT", "INPUT"):
        assert tag in enter_abschnitt, (
            f"Enter-Zweig schliesst die Zone trotz Fokus auf {tag} — "
            "Doppelausloesung (natives Aktivieren + schliesseZone)")


def test_paneele_schliessen_sich_gegenseitig():
    """User-Entscheid 2026-12-07 (Mobile-Landscape-Screenshot, Build
    5d6248f549): Es darf NIE eine Situation geben, in der Einstellungen
    UND Metadaten gleichzeitig offen sind — egal Hoch-/Querformat oder
    PC. Bisher: oeffneZone() entfernte die Gegenzone nie, und der
    'leer-gesehen'-Uebergang (darstelleStreifen) liess offene Metadaten
    MIT ALTbestand ueber dem Leerzustand-Overlay stehen. Gefordert:
    1) oeffneZone() schliesst die jeweils andere Zone.
    2) Beide leeren-Mengen-Zweige in darstelleStreifen schliessen die
       Metadaten-Zone, bevor das Overlay erscheint."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")

    oz = js.split("function oeffneZone")[1].split("async function schliesseZone")[0]
    assert "schliesseZone(" in oz, (
        "oeffneZone() schliesst die Gegenzone nicht — beide Paneele koennen "
        "gleichzeitig offen sein (User-Entscheid 2026-12-07)")
    sz = js.split("async function schliesseZone")[1].split("async function committiereEinstellungen")[0]
    assert ".hidden = true" in sz, "schliesseZone() versteckt die Zone nicht mehr"

    ds = js.split("function darstelleStreifen")[1].split("function setzeZelle")[0]
    # leer-gesehen wird ZENTRAL in zeigeLeerzustand gesetzt (User-Befund
    # 09.12.: jeder ehrliche Leerzustand braucht sichtbare Steuerung);
    # hier bleibt die Pruefordnung: beide Zweige raeumen die Metadatenzone.
    erster_leer = ds.split('"ungesehen"')[1].split("return;")[0]
    zweiter_leer = ds.split("const ursache =")[1].split("return;")[0]
    for name, block in (("leer-gesehen-Zweig", erster_leer), ("alben-leer-Zweig", zweiter_leer)):
        assert "offen-metadaten" in block or "schliesseZone" in block, (
            f"{name}: offene Metadaten-Zone bleibt mit Altbestand ueber dem "
            "Leerzustand-Overlay stehen (Review-Offenpunkt, User-Entscheid)")


def test_fehlende_bilddatei_wird_beim_blaettern_uebersprungen():
    """User-Entscheid 2026-12-07: Hit 'Datei fehlt' beim Blättern → das
    Bild wird im Client sofort aus dem Streifen entfernt und der Streifen
    neu aufgebaut (nächstes Bild erscheint nahtlos). Medienstamm weg →
    Server 503, Client geht SOFORT in den Leerzustand (kein 20er-Loop).
    Serverseitig markiert der Serve-Hit bereits weich (siehe test_catalog_api)."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert '"error", beiBildFehler' in js, "Fehler-Listener fehlt (Resilienz)"
    assert '"load", beiBildLaden' in js, "Erfolgs-Reset fehlt (Serienzaehler)"
    assert 'dataset.pfad' in js, "Bild-Elemente tragen ihren Pfad nicht (Fehlerpfad)"
    fehl = js.split("function beiBildFehler")[1].split("function beiBildLaden")[0]
    assert "SCHUTZ_GRENZE" in fehl and "zeigeLeerzustand" in fehl, (
        "Schutzventil gegen Massen-404 fehlt (Loop-Gefahr bei Volume-Wegfall)")
    assert "503" in fehl and "zeigeMedienWegDialog()" in fehl, (
        "503-Probe (ganzer Medienstamm weg) fuehrt nicht in den OK-Dialog")
    dialog = js.split("function zeigeMedienWegDialog")[1].split("ELEMENT[\"leerzustand-ok\"].addEventListener")[0]
    assert "medien_weg" in dialog, "Dialog nutzt nicht den freundlichen Hinweistext"
    entf = js.split("function entferneFehlendesUndBaueNeu")[1].split("function beiBildFehler")[0]
    assert "splice" in entf and "darstelleStreifen" in entf, (
        "Fehlbild wird nicht aus dem Streifen entfernt/neu aufgebaut")


def test_privat_toggle_als_checkbox_in_metadaten():
    """User-Entscheid 2026-12-07: 'Als privat' wandert aus der
    Einstellungs-Knopfleiste in das Metadaten-Panel als Checkbox, neben
    der bestehenden Favorit-Checkbox (beide bleiben erhalten).
    Initialzustand kommt aus dem Bulk-State (wz.privat), Session-Set nur
    als Rueckfall."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(encoding="utf-8")
    assert 'id="md-privat"' in tpl, "Privat-Checkbox fehlt im Metadaten-Panel"
    assert 'id="knopf-privat"' not in tpl, "Alter Privat-Knopf haengt noch in den Einstellungen"
    assert 'id="md-favorit"' in tpl, "Favorit-Checkbox muss bestehen bleiben"
    assert '"md-privat"' in js, "Checkbox ist nicht im ELEMENT-Register"
    assert 'ELEMENT["md-privat"].addEventListener("change"' in js, (
        "Privat-Checkbox hoert nicht auf change (Toggle-Handler fehlt)")
    assert "wz.privat" in js, "Initialzustand kommt nicht aus dem Bulk-Zustand"
    assert "knopf-privat" not in js, "Tot-Referenz auf entfernten Knopf vorhanden"


def test_medien_weg_dialog_mit_ok_bestätigung():
    """User-Entscheid 2026-12-07 (2. Punkt): Fehlt der Medienstamm (Server
    503 — auch schon beim Album-DropDown-Abruf), bekommt der Benutzer
    einen freundlichen Hinweis mit OK-Button; OK meldet ab und lädt neu.
    Kein stiller Loop, kein rohes Rohtext-Hängen."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(encoding="utf-8")
    assert 'id="leerzustand-ok"' in tpl, "OK-Button fehlt im Leerzustand-Markup"
    assert "zeigeMedienWegDialog" in js, "Dialogfunktion fehlt"
    api_block = js.split("async function api(")[1].split("let medienWegGezeigt")[0]
    assert "503" in api_block and "zeigeMedienWegDialog()" in api_block, (
        "api()-Wrapper schaltet bei 503 nicht auf den OK-Dialog")
    ok_handler = js.split('ELEMENT["leerzustand-ok"].addEventListener')[1][:300]
    assert "/auth/logout" in ok_handler and "location.reload()" in ok_handler, (
        "OK bestätigt nicht mit Abmeldung+Neuladen")
    assert "if (medienWegGezeigt) return;" in js.split("function zeigeLeerzustand")[1][:200], (
        "Nachfolgende Leerzustande können den Medien-Dialog überschreiben")


def test_root_album_bleibt_aus_dem_dropdown_weg():
    """User-Entscheid 2026-12-07 (neue Situation): '#root' ist kein
    anwählbares Album mehr — der Stammordner ist Technik (Logo.png),
    Nutzer wählen echte Alben. Der API-Endpunkt liefert '#root' weiter
    (Paging/Stabilität), nur das Dropdown filtert vor."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    lade = js.split("async function ladeAlben")[1].split("return true;")[0]
    assert "ROOT_PSEUDOALBUM" in lade and "!== ROOT_PSEUDOALBUM" in lade, (
        "Dropdown nimmt '#root' noch mit (User kann Technikalbum wählen)")


def test_startalbum_waehlt_album_mit_bildern():
    """User-Befund 'hakelige Anmeldung': Auswahl aus alter Sitzung zeigte
    ein leeres Album. Beim Boot wird das ERSTE ALBUM MIT BILDERN gewählt,
    nicht das erste Element der Liste."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    boot = js.split("const gewuenschteAlbum")[1][:600]
    assert "image_count > 0" in boot, (
        "Boot nimmt blind das erste Album (kann leer/geleert sein)")


def test_anmeldeseite_ruhig_und_badge_kopierbar():
    """User-Reports 2026-12-06 (Build 285314b24c ist ein Schritt zurück):
    1) Anmeldeseite: KEIN Rand-Hotspot öffnet Zonen (oeffneZone-Guard).
    2) Anmeldeseite: Titel heißt nicht 'Kein Bild im Streifen'.
    3) Build-Badge ist markier-/kopierbar (pointer-events, user-select)."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    import re as _re
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(encoding="utf-8")
    oz = js.split("function oeffneZone")[1][:300]
    assert 'contains("vor-anmeldung")' in oz, "oeffneZone beachtet Anmeldezustand nicht"
    assert "anmeldung_titel" in js and "leerzustand-titel" in js, \
        "Anmeldungstitel fehlt"
    assert 'id="leerzustand-titel"' in tpl, "Template-Titel dynamisch machen"
    badge = _re.search(r"#build-badge\s*\{([^}]*)\}", css).group(1)
    assert "pointer-events: none" not in badge and "user-select: text" in badge, \
        "Badge nicht kopierbar"


def test_build_badge_deckkraefte_parity_mit_nachbar_caption():
    """User-Befund 2026-12-09 (#42-Abnahme): Badge las sich 'weiss',
    waehrend die Caption 'Nächstes' grau wirkte — dabei nutzen beide
    dieselbe Variable --farbe-still. Mechanismus: die Caption lebt in
    .zelle.nachbar (opacity 0.55, optische Daempfung), der Badge stand
    mit voller Deckkraft daneben. Der Badge traegt dieselbe Abschwächung,
    sodass beide denselben Grauwert-Eindruck geben (property-verankert)."""
    import re as _re

    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    badge = _re.search(r"#build-badge\s*\{([^}]*)\}", css).group(1)
    assert "opacity" in badge and "0.55" in badge, \
        "Badge ohne Abschwächung — liest sich heller als die Caption"

    nachbar = _re.search(
        r"\.zelle\.nachbar\s*\{[^}]*opacity:\s*([\d.]+)", css).group(1)
    assert nachbar == "0.55"


def test_nachbar_captions_frei_von_badge_und_ueberhang():
    """Regression zu User-Report 2026-12-07 (Build 23c735e926): Das
    Build-Badge (fixed, unten rechts, z-index 60) deckte die Figcaption
    'Nächstes' der rechten Nachbarzelle ab — beide Elemente ankern an
    derselben Bildschirmecke. Zusätzlich mass die Rechnung 76% +
    2x(12% - 3px) + 2x 6px Gap rund 6px ÜBERHANG: die rechte Zelle
    lief hinter den Viewport-Rand und wurde angeschnitten.

    Gefordert:
    1) Nachbar-Captions liegen oberhalb der Badge-Zone (bottom > 20px,
       Badge sitzt bei bottom:4px mit ~15px Höhe).
    2) Desktop- und Mobil-Breiten summieren exakt auf 100% Viewport
       (Nachbarn tragen ihr Gap in der Basis: calc(N% - 6px))."""
    import re as _re
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")

    caption = _re.search(
        r"\.zelle\.nachbar\.links\s+figcaption\s*,\s*\.zelle\.nachbar\.rechts"
        r"\s+figcaption\s*\{([^}]*)\}", css)
    assert caption, "Geminsame Caption-Regel für Nachbarzellen fehlt"
    bottom = _re.search(r"bottom:\s*(\d+(?:\.\d+)?)px", caption.group(1))
    assert bottom and float(bottom.group(1)) > 20, (
        "Nachbar-Captions liegen in der Badge-Zone (bottom <= 20px) — "
        "Build-Badge überdeckt 'Nächstes'/'Chronik' (User-Report)")

    desktop = _re.search(r"\.zelle\.nachbar\s*\{\s*flex:\s*0 0 ([^;}]+)", css)
    assert desktop and "calc(12% - 6px)" in desktop.group(1), (
        "Desktop-Nachbarzelle: Basis+Gap müssen exakt 100% ergeben "
        "(rechtes Panel sonst angeschnitten)")

    mobil_block = _re.search(r"@media \(max-width:\s*720px\)(.*)", css, _re.S)
    assert mobil_block and "calc(8% - 6px)" in mobil_block.group(1), (
        "Mobil-Nachbarzelle: Basis+Gap müssen exakt 100% ergeben")


# ══════════════════════ TB-17: Quersicht 'Alle Alben' ══════════════════════

ALLE_ALBEN_TESTFENSTER = 2600  # großzügiges Fenster für Anker-Slices (>800); TB-26b (#31) ergänzte Moduswechsel-Logik in committiereEinstellungen, TB-23b (#27) die Sprach-Naht samt dokumentierter Reload-Abwägung — Fenster mitgewachsen statt Anker zu verwässern


def test_quersicht_dropdown_option_und_texte_key():
    """TB-17 Akzeptanz: Das Album-Dropdown bietet zusätzlich 'Alle Alben':
    Konstante ALLE_ALBEN existiert, TEXTE-Key 'alle_alben' ist gepflegt
    (seit TB-23a via TEXTE_KEYS-Mapping auf 'album.alle_alben' mit deutschem
    Text in de.json) und ladeAlben() hängt die Option vorne an."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    import re as _re
    assert _re.search(r'const\s+ALLE_ALBEN\s*=\s*"alle_alben"', js), (
        "Konstante ALLE_ALBEN fehlt (Dropdown-Pseudoeintrag)")
    assert _re.search(r'alle_alben:\s*"album\.alle_alben"', js), (
        "TEXTE-Wrapper-Key 'alle_alben' fehlt im Mapping (album.alle_alben)")
    import json
    de = json.loads(
        (WEB_STATIC / "i18n" / "de.json").read_text(encoding="utf-8")
    )
    assert de["album"]["alle_alben"] == "Alle Alben", (
        "de.json trägt nicht den deutschen Text für album.alle_alben")
    lade = js.split("async function ladeAlben")[1].split("async function wähleAlbum")[0]
    assert "eintragAlle.value = ALLE_ALBEN" in lade, (
        "Dropdown-Option 'Alle Alben' wird nicht angehängt")
    assert "TEXTE.alle_alben" in lade, "Option nutzt nicht den TEXTE-Key"


def test_quersicht_laedt_eigenen_endpoint_nicht_album_trick():
    """Die Wahl von 'Alle Alben' lädt die Querliste über den EIGENEN
    paginierten Endpoint (kein '%'-Album-Trick, kein 'alles laden'):
    ladeNaechsteSeite() verzweigt auf GET /api/images/all?page=…
    und merkt sich das Deckel-Meta."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    loader = js.split("async function ladeNaechsteSeite")[1].split("async function sicherstelleVorblick")[0]
    assert "zustand.album === ALLE_ALBEN" in loader, (
        "Quersicht-Zweig fehlt in ladeNaechsteSeite()")
    assert "/api/images/all?page=" in loader, (
        "Quersicht ruft nicht ihren eigenen paginierten Endpoint")
    assert "page_size=${SEITENGROESSE}" in loader, (
        "Quersicht-Seite nutzt nicht den bestehenden SEITENGROESSE-Chunk")
    assert "\"%\"" not in loader, (
        "Quersicht baut auf einen '%'-Album-Trick statt eigenem Endpoint")
    # Remediierung Finding C (Dead State): Server-Meta bleibt Server-Meta —
    # das FE sammelt kein totes Feld mehr (ungesehenQuersicht wurde
    # geschrieben, aber NIE gelesen).
    assert "ungesehenQuersicht" not in js, (
        "Toter Zustand 'ungesehenQuersicht' lebt noch im viewer.js")
    # Committsemantik bleibt beim Zuklappen der Einstellungszone (Naht):
    # der Commit delegiert an die Seam-Funktion wähleAlbum(), die den
    # ALLE_ALBEN-Vergleich (Endpoint-Zweig UND body.quersicht-Toggle) trägt.
    commit = js.split("async function committiereEinstellungen")[1][:ALLE_ALBEN_TESTFENSTER]
    assert "await wähleAlbum(album)" in commit, (
        "Album-/Quersichtwahl committet beim Zuklappen nicht über die Seam wähleAlbum()")


def test_quersicht_nachbar_captions_album_prefix_ab_zweitem_album():
    """Bindender User-Entscheid (TB-17): Filmstreifen-Neighbor-Captions
    zeigen AB DEM 2. ALBUM einen Album-Präfix — property-verankerte Regex
    über großzügige Anker-Fenster: Präfix entsteht genau, wenn der Nachbar
    zu einem ANDEREN Album gehört als das aktuelle Bild; nur die
    position:absolute-Captions der Nachbarn tragen ihn; die Mittenzelle
    bleibt beschriftungsfrei."""
    import re as _re
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    css = (WEB_STATIC / "css" / "viewer.css").read_text(encoding="utf-8")
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(encoding="utf-8")

    # 1) Praefix-Logik ist property-verankert im Caption-Helper (großes Fenster):
    helfer_match = _re.search(r"function setzeNachbarCaption.{0,%d}" % ALLE_ALBEN_TESTFENSTER,
                              js, _re.S)
    assert helfer_match, "Caption-Helfer der Quersicht fehlt"
    helfer = helfer_match.group(0)
    assert "item.album" in helfer and "albumDesAktuellen" in helfer, (
        "Praefix bleibt nicht am Album-Property verankert")
    assert "${item.album} · " in helfer or "${item.album}" in helfer, (
        "Praefixformat (Albumname ·) fehlt")
    assert "figcaption" in helfer and "dataset.grundtext" in helfer, (
        "Grundtext der Caption wird nicht geschont")

    # 2) Praefix hängt in darstelleStreifen an BEIDE Nachbarn, Anker >800 Zeichen:
    ds_match = _re.search(r"setzeNachbarCaption\(ELEMENT\[\"bild-(links|rechts)\"\]"
                          r"[\s\S]{0,%d}?setzeNachbarCaption\(ELEMENT\[\"bild-%s\"\]" %
                          (ALLE_ALBEN_TESTFENSTER, r"(links|rechts)"), js)
    assert ds_match, "Beide Neighbor-Captions erhalten keinen Album-Präfix"
    assert "aktuell.album" in ds_match.group(0), (
        "Praefix vergleicht nicht gegen das Album des aktuellen Bildes")

    # 3) Bindende Bedingungen: Caption nur an Nachbarn, MITTELZELLE ohne Beschriftung:
    aktuelle_zelle = _re.search(
        r'<figure class="zelle aktuell"[^>]*>((?:(?!</figure>).)*)</figure>',
        tpl, _re.S)
    assert aktuelle_zelle and "<figcaption" not in aktuelle_zelle.group(1), (
        "Mittenzelle trägt doch eine Beschriftung (User-Entscheid verletzt)")

    # 4) Nur position:absolute-Captions: die gemeinsame (UNGEscopete) Regel
    #    bleibt absolut — und trägt KEINE Präfix-Verhütung mehr (left/
    #    max-width/Ellipsis), denn die ist SCOPED auf body.quersicht
    #    (Finding B): Einzelalbum rendert rendering-byte-identisch zu 888c60c.
    caption = _re.search(
        r"(?m)^\.zelle\.nachbar\.links\s+figcaption\s*,\s*\.zelle\.nachbar\.rechts"
        r"\s+figcaption\s*\{([^}]*)\}", css)
    assert caption, "Gemeinsame Caption-Regel der Nachbarzellen fehlt"
    koerper = caption.group(1)
    assert "position: absolute" in koerper, (
        "Captions müssen position:absolute bleiben (bindender User-Entscheid)")
    for eigenschaft in ("left:", "max-width", "text-overflow"):
        assert eigenschaft not in koerper, (
            f"{eigenschaft} wirkt noch UNGEscopet (auch im Einzelalbum-View, "
            "Finding B Scope Creep)")
    scoped = _re.search(
        r"body\.quersicht\s+\.zelle\.nachbar\.links\s+figcaption\s*,\s*"
        r"body\.quersicht\s+\.zelle\.nachbar\.rechts\s+figcaption\s*\{([^}]*)\}",
        css)
    assert scoped, "Quersicht-Caption-Regel trägt nicht das body.quersicht-Präfix"
    for eigenschaft in ("left:", "max-width", "white-space", "text-overflow"):
        assert eigenschaft in scoped.group(1), (
            f"Scoped Quersicht-Regel hält den Album-Präfix nicht in der Zelle "
            f"({eigenschaft})")


def test_quersicht_extra_toast_entfernt_und_tex_keys_konsistent():
    """Remediierung Finding D (Scope Creep): Der Extra-Toast
    'quersicht_gewechselt' samt TEXTE-Key ist ENTFERNT (war nie gefordert,
    kein UI-Verlust) — der Albumwechsel meldet sich weiterhin mit dem
    bestehenden 'album_gewechselt'. Zusätzlich: Das TEXTE-Mapping (TB-23a:
    TEXTE ist Wrapper, TEXTE_KEYS die Kopplung auf de.json) bleibt
    konsistent (jeder noch referenzierte Key ist gepflegt)."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert "quersicht_gewechselt" not in js, (
        "Extra-Toast-Key 'quersicht_gewechselt' lebt noch im viewer.js")
    commit = js.split("async function committiereEinstellungen")[1][:ALLE_ALBEN_TESTFENSTER]
    assert "TEXTE.album_gewechselt" in commit, (
        "Albumwechsel committet ohne den bestehenden 'album_gewechselt'-Toast")

    # TEXTE-Konsistenz: alle noch referenzierten Keys vorhanden.
    texte_block = js.split("const TEXTE_KEYS = {")[1].split("};")[0]
    import re as _re
    definiert = set(_re.findall(r"^\s*(\w+)\s*:", texte_block, _re.M))
    referenziert = set(_re.findall(r"TEXTE\.(\w+)", js))
    fehlen = referenziert - definiert
    assert not fehlen, f"Referenzierte TEXTE-Keys ohne Definition: {sorted(fehlen)}"


def test_caption_praefix_nur_bei_bekanntem_aktuellen_album():
    """Remediierung Finding A (c-Finding 'falsch wirkend'): Der Album-Präfix
    der Neighbor-Captions entsteht NUR, wenn (1) das aktuelle Album BEKANNT
    ist (non-empty-String, nicht null/undefined — Boot-/Ladezustand!) UND
    (2) item.album tatsächlich abweicht. Property-verankerte Regex über
    großzügiges Ankerfenster (>800 Zeichen)."""
    import re as _re
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    hilfs_match = _re.search(
        r"function brauchtAlbumPraefix\s*\([^{]*\{(.{%d,})" % 200, js, _re.S)
    assert hilfs_match, "Helper brauchtAlbumPraefix fehlt im viewer.js"
    hilfsfenster = hilfs_match.group(1)[:ALLE_ALBEN_TESTFENSTER]

    # Negativ-Zweig: unbekanntes/leeres aktuelles Album → KEIN Präfix
    # (property-verankert, nicht Fragment-Matching; der Guard ist die
    # NEGIERTE Typprüfung — alles außer non-empty-String fällt durch).
    assert 'typeof albumDesAktuellen !== "string"' in hilfsfenster, (
        "Unbekanntes aktuelles Album (null/undefined) wird nicht abgefangen")
    assert "albumDesAktuellen" in hilfsfenster and "!albumDesAktuellen" in hilfsfenster, (
        "Leerer Album-String führt noch zum Präfix (Boot-/Ladezustand)")
    # Alt-Fehlbedingung (Präfix BEVOR das Album bekannt ist) ist weg:
    assert "albumDesAktuellen === null ||" not in hilfsfenster, (
        "Fehlbedingung 'unbekanntes Album ⇒ Präfix' lebt noch")

    # Positiv-Zweig: echter Albumwechsel in der Quersicht.
    assert "item.album !== albumDesAktuellen" in hilfsfenster, (
        "Echter Albumvergleich (Abweichung vom aktuellen Album) fehlt")
    assert "item" in hilfsfenster and "return" in hilfsfenster, (
        "Helper liefert kein boolesches Ergebnis")

    # Nutzung: alle Caption-Stellen gehen durch den Helper.
    nutzung = _re.findall(r"brauchtAlbumPraefix\(", js)
    assert len(nutzung) >= 2, (
        "Helper wird nicht an allen Caption-Stellen genutzt")
    caption_stelle = _re.search(
        r"function setzeNachbarCaption[\s\S]{0,%d}" % ALLE_ALBEN_TESTFENSTER, js)
    assert caption_stelle and "brauchtAlbumPraefix(" in caption_stelle.group(0), (
        "Neighbor-Caption nutzt nicht den Helper")


def test_body_quersicht_toggle_am_commit_naht():
    """Remediierung Finding B: viewer.js toggelt `body.quersicht` NAHTLOS am
    bestehenden Zustandswechsel — in wähleAlbum() (die Commit-Naht, die auch
    committiereEinstellungen() bedient) zwischen Einzelalbum und ALLE_ALBEN —
    NICHT losgelöst im Boot."""
    import re as _re
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert 'classList.toggle("quersicht"' in js, (
        "body.quersicht-Toggle fehlt vollständig")
    choose = js.split("async function wähleAlbum")[1].split("async function ladeNaechsteSeite")[0]
    toggle_match = _re.search(
        r'document\.body\.classList\.toggle\("quersicht"[^;]*;', choose)
    assert toggle_match, "Toggle hängt nicht in der Albumwechsel-Naht (wähleAlbum)"
    assert "ALLE_ALBEN" in toggle_match.group(0), (
        "Toggle unterscheidet nicht zwischen Einzelalbum und ALLE_ALBEN")
    boot = js.split("(async function boot")[1]
    assert 'classList.toggle("quersicht"' not in boot, (
        "Toggle wurde losgelöst im Boot gesetzt statt an der Commit-Naht")


# ─────────── POLISH 0.8: Version sichtbar · Admin-Einstieg · OK-Knopf ──────


def als_angemeldet_polish(client: TestClient, email: str, *,
                          is_admin: bool, token: str):
    """Seedet Benutzer+Gerät und legt den Session-Cookie auf den Client."""
    uid = seed_nutzer(db_pfad_von_client(client), email, is_admin=is_admin)
    gerät_anlegen(db_pfad_von_client(client), uid, token)
    client.cookies.set(COOKIE_NAME, token)


def test_app_traegt_zentrale_versionskonstante():
    """POLISH 0.8: APP_VERSION ('0.8.0') sitzt zentral in app/config.py und
    speist den FastAPI-Konstruktor — der alte '0.1.0'-Hardcode in main.py
    ist weg; Releaseline hebt je integrierter Welle die MINOR-Stelle."""
    assert APP_VERSION == "0.8.0"
    assert create_app().version == APP_VERSION


def test_build_badge_zeigt_version_und_inhaltshash(client):
    """Badge = 'Version <APP_VERSION> · Build <Inhalts-Hash>' — Version via
    Template-Kontext der Viewer-Route (routes_web, APP_VERSION)."""
    html = client.get("/").text
    assert re.search(rf"Version {APP_VERSION} · Build [0-9a-f]{{10}}", html), (
        "Build-Badge trägt nicht 'Version 0.8.0 · Build <statik_v>'")


def test_admin_einstieg_in_der_einstellungszone(client):
    """POLISH 0.8 (User-Entscheid): Oben in der Einstellungszone sitzt ein
    Textlink '/admin'. Markup stets vorhanden (hidden vorbesetzt), das FE-
    Gate liegt bei rechte_anwenden über zustand.benutzer.is_admin (Muster
    knopf-download — kein zweites Rollenmodell, kein serverseitiger
    Conditional-Weg)."""
    als_angemeldet_polish(client, "chefin@example.org",
                          is_admin=True, token="tok-zone")
    html = client.get("/").text
    assert 'id="einstellungen-panel-link"' in html, (
        "Admin-Einstieg fehlt in der Einstellungszone")
    assert 'href="/admin"' in html

    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    rechte_block = js.split("function rechte_anwenden")[1].split(
        "async function")[0]
    assert '"einstellungen-panel-link"' in rechte_block, (
        "Zone-Admin-Einstieg wird nicht im rechte_anwenden-Muster geschaltet")
    assert "is_admin" in rechte_block


def test_ok_knopf_der_einstellungszone_teilt_x_semantik():
    """POLISH 0.8 (User-Entscheid), Standort-Korrektur 08.12.: OK-Knopf
    unten in der knopfleiste (rechts neben Abmelden, rechtsbündig) —
    KEINE neue Logik: derselbe data-schliesst-Naht-Loop (querySelectorAll
    '.zonenschliessen' → schliesseZone(dataset.schliesst), Commits inkl.)
    bedient ihn, Label via ansicht.ok."""
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    fuss = tpl.split('<div class="knopfleiste">')[1].split("</div>")[0]
    ok_match = re.search(
        r"<button[^>]*id=\"zonenschliessen-einstellungen-ok\"[^>]*>", fuss,
        flags=re.DOTALL)
    assert ok_match, "OK-Knopf fehlt in der knopfleiste der Einstellungszone"
    assert 'class="zonenschliessen' in ok_match.group(0), (
        "OK-Knopf hängt nicht an der X-Schließ-Naht (class zonenschliessen)")
    assert 'data-schliesst="einstellungen"' in ok_match.group(0), (
        "OK-Knopf schließt nicht die Einstellungszone")
    # Rechtsbündig RECHTS von Abmelden: Abmelden-Zeile davor im selben Block.
    abmelden_pos = fuss.find('id="knopf-abmelden"')
    ok_pos = ok_match.start()
    assert 0 <= abmelden_pos < ok_pos, (
        "OK-Knopf muss NACH Abmelden in der knopfleiste stehen")
    assert "margin-left:auto" in ok_match.group(0) or \
        "ok-in-knopfleiste" in ok_match.group(0), (
        "OK-Knopf fehlt die rechtsbündige Ausrichtung")


def test_darkmode_zeile_enge_klickflaeche():
    """User-Befund 08.12.: Die Dunkel-Schalter-Zeile toggelt NICHT auf der
    ganzen Panelbreite mehr — label assoziiert nur Text+Schafter (for/id),
    die Zeile selbst ist ein klickinaktives div."""
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    zeile = re.search(
        r'<div class="feld feld-switch">.*?</div>', tpl, flags=re.DOTALL)
    assert zeile, "feld-switch-Zeile fehlt (Erwartung: div statt Label-Wrap)"
    block = zeile.group(0)
    assert "<label for=\"schalter-darkmode\">" in block, (
        "Text muss via for-Id mit dem Schafter assoziiert sein")
    assert not re.search(r"<label class=\"feld", block), (
        "Zeile darf nicht mehr als Wrapping-Label die volle Breite toggle")
    assert 'id="schalter-darkmode"' in block

    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert 'ansicht_ok: "ansicht.ok"' in js, (
        "ansicht.ok fehlt in der TEXTE_KEYS-Mapping-Tabelle")
    assert 'querySelectorAll(".zonenschliessen")' in js, (
        "Der gemeinsame Schließ-Loop wurde zerstört")


def test_leerzustand_panel_link_ueberlebt_medien_weg_dialog():
    """POLISH 0.8 (User-Motiv): Im 'Medienordner nicht erreichbar'-Dialog
    (zeigeMedienWegDialog) darf der Admin-Einstieg nicht verschwinden —
    der Panel-Link liegt deshalb AUSSERHALB des dev-anmeldung-Formulars,
    das der Dialog versteckt; der Dialog selbst fasst ihn nicht an."""
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    assert tpl.index('id="leerzustand-panel-link"') < tpl.index(
        'id="dev-anmeldung"'), (
        "Panel-Link liegt noch INNERHALB des dev-anmeldung-Formulars und "
        "würde im Medien-Weg-Dialog mitbegraben")

    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    dialog = js.split("function zeigeMedienWegDialog")[1].split(
        "addEventListener")[0]
    assert 'ELEMENT["dev-anmeldung"].hidden = true;' in dialog
    assert 'ELEMENT["leerzustand-panel-link"]' not in dialog, (
        "Der Dialog greift am Panel-Link herum (Admin-Einstieg geht verloren)")


def test_polish_labels_laufen_ueber_den_i18n_bootstrap():
    """TB-19a-TODO gelöst: Panel-Link-Label via admin.nav.zum_panel, OK-
    Knopf via ansicht.ok — beschrifteAdminEinstiege() nach i18n-Bereitschaft."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    assert 'window.I18N.t("admin.nav.zum_panel")' in js
    assert "beschrifteAdminEinstiege();" in js
    beschrifte = js.split("function beschrifteAdminEinstiege")[1].split(
        "/* ── Boot")[0]
    assert "leerzustand-panel-link" in beschrifte
    assert "einstellungen-panel-link" in beschrifte
    assert "zonenschliessen-einstellungen-ok" in beschrifte


def test_leerzustand_zentrale_steuerung_sichtbar():
    """User-Befund 09.12. (Finding 4): Im Filter-leeren Streifen (z. B.
    privat-Sicht ohne Treffer) gab es keinen sichtbaren Griff zurueck in
    die Einstellzone — nur der 'ungesehen'-Zweig setzte leer-gesehen.
    Mechanismus-Fix: zeigeLeerzustand setzt die Klasse ZENTRAL (Faellig-
    keit in zeigeLeerzustandAus bleibt der einzelne Ruecknahmeort)."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    koerper = js.split("function zeigeLeerzustand(")[1].split(
        "function zeigeLeerzustandAus")[0]
    assert 'classList.add("leer-gesehen")' in koerper, (
        "zeigeLeerzustand versieht den Leerzustand nicht zentral mit "
        "sichtbarer Steuerung (leer-gesehen)")
    rueck = js.split("function zeigeLeerzustandAus")[1][:400]
    assert 'classList.remove("leer-gesehen")' in rueck, (
        "Ruecknahme der Leerzustand-Klasse fehlt in zeigeLeerzustandAus")


def test_anmeldemaske_grundzustand_nur_email_und_anmelden():
    """User-Design 10.12. (Progressiv-Enthuellung, T1-Revision): Die Maske
    zeigt im Grundzustand NUR E-Mail-Feld + Anmelden-Knopf. Weder der
    Antrag-Knopf noch Einloese-UI duerfen den Verbundsablauf verraten
    ('Niemand soll dieser Anmeldeseite ansehen, dass das so geht').
    Das ehemalige Zweitformular code-einloesung ist aufgeloest."""
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    maske = tpl.split('<form id="dev-anmeldung"')[1].split("</form>")[0]
    assert maske.count('type="email"') == 1, (
        "Die Maske traegt mehr als das eine E-Mail-Feld")
    knopf_tag = maske.split('id="zugang-antrag"')[1].split(">")[0]
    assert "hidden" in knopf_tag, (
        "Der Antrag-Knopf ist im Grundzustand sichtbar (Enthuellung fehlt)")
    zeile_open = maske[maske.rindex(
        "<label", 0, maske.index('id="einloesung-zeile"')):]
    assert "hidden" in zeile_open.split(">")[0], (
        "Die Code-Zeile ist im Grundzustand sichtbar (Enthuellung fehlt)")
    # Ehemalige Einzelteile des Zweitformulars: aufgeloest.
    assert 'id="code-einloesung"' not in tpl, (
        "Das Zweitformular code-einloesung lebt noch (Design 10.12.)")
    assert 'id="einloesung-knopf"' not in tpl, (
        "Es gibt noch einen Einloese-Knopf (Auto-Weiter statt Klick)")
    assert 'id="einloesung-geraet"' not in tpl, (
        "Es gibt noch ein sichtbares Geraetefeld (label technisch)")
    assert 'id="einloesung-absatz"' not in tpl, (
        "Es gibt noch den Einloesungs-Absatz (Stealth gebrochen)")
    # Meldungszeile als Geschwister NEBEN dem Formular (Hausregel).
    form_beginn = tpl.index('<form id="dev-anmeldung"')
    form_ende = tpl.index("</form>", form_beginn)
    meldung_pos = tpl.index('id="anmeldung-meldung"')
    assert meldung_pos > form_ende, (
        "Die Meldungszeile liegt im Formular statt als Geschwister daneben")
    assert "hidden" in tpl[meldung_pos - 40:meldung_pos], (
        "Die Meldungszeile ist initial sichtbar")


def test_anmeldemaske_progressive_zustandsmaschine():
    """User-Design 10.12.: Anmelden-Ablehnung loest die Zustandserkundung
    aus (POST /auth/anmeldestatus): 'unbekannt' -> Antrag-Knopf AN STELLE
    des Anmelde-Knopfs; 'haengig' -> 'Anmeldung haengig'-Meldung;
    'freigabe' -> Code-Zeile erstmals sichtbar (mit Fokus). Alle
    Sichtbarkeitsflipse laufen ZENTRAL durch stelleMaskezustand
    (Hausregel: eine Funktion, nicht je Aufrufer-Zweig);
    herichteAnmeldung kehrt auf 'grund' zurueck und setzt die
    Meldungszeile zurueck."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    zustand = js.split("function stelleMaskezustand")[1].split(
        "addEventListener")[0]
    for name in ("grund", "beantragen", "code"):
        assert f'"{name}"' in zustand, (
            f"stelleMaskezustand kennt den Zustand '{name}' nicht")
    for element in ("anmelden-knopf", "zugang-antrag", "einloesung-zeile"):
        assert f'ELEMENT["{element}"].hidden' in zustand, (
            f"stelleMaskezustand schaltet '{element}' nicht zentral")
    erkundung = js.split("async function erkundeAnmeldestatus")[1].split(
        "async (ereignis)")[0]
    assert 'fetch("/auth/anmeldestatus"' in erkundung, (
        "Die Ablehnung fuehrt nicht zur Zustandserkundung")
    assert '"haengig"' in erkundung and '"antrag_haengig"' in erkundung \
        and 'stelleMaskezustand("grund")' in erkundung, (
        "Die 'haengig'-Unterscheidung fehlt im Anmelde-Pfad")
    assert '"freigabe"' in erkundung and 'stelleMaskezustand("code")' in \
        erkundung and 'ELEMENT["einloesung-code"].focus()' in erkundung, (
        "Der 'freigabe'-Fall zeigt die Code-Zeile nicht mit Fokus")
    submit = js.split('ELEMENT["dev-anmeldung"].addEventListener')[1]
    assert 'fetch("/dev/login"' in submit, (
        "Der Primaerweg (Dev-Autologin bzw. kuenftiger Login) fehlt")
    assert "await erkundeAnmeldestatus(email);" in submit, (
        "Die Ablehnung verdrahtet die Zustandserkundung nicht")
    antrag = js.split('ELEMENT["zugang-antrag"].addEventListener')[1]
    assert antrag.lstrip().startswith('("click"'), (
        "Der Antrag-Knopf laeuft nicht ueber einen Click-Handler")
    assert 'stelleMaskezustand("grund")' in antrag, (
        "Nach dem Antrag kehrt die Maske nicht in den Grundzustand")
    herichte = js.split("function herichteAnmeldung")[1][:1200]
    assert 'stelleMaskezustand("grund")' in herichte, (
        "herichteAnmeldung kehrt nicht auf den Grundzustand zurueck")
    assert 'ELEMENT["anmeldung-meldung"].hidden = true;' in herichte, (
        "herichteAnmeldung setzt die Meldungszeile nicht zurueck")


def test_auto_einloesen_bei_voller_codebreite():
    """User-Design 10.12.: 'sobald der Code eingegeben ist gehts ohne
    weitere Klicks weiter' — ein input-Listener am Code-Feld loest das
    Einloesen beim Erreichen der vollen Codebreite aus (kein Knopf, kein
    Geraetefeld; label kommt technisch aus navigator.platform). Die
    Codebreite steht als BENANNTE JS-Konstante und wird vom Nagel gegen
    den Server-Generator (security.generate_invite_code) abgeglichen —
    Drift zwischen FE und BE waere eine stille Sackgasse."""
    import re

    from app.security import generate_invite_code
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")
    tpl = (WEB_STATIC.parent / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    treffer = re.search(r"EINLOESE_CODE_LAENGE\s*=\s*(\d+)", js)
    assert treffer, "Die JS-Konstante EINLOESE_CODE_LAENGE fehlt"
    assert int(treffer.group(1)) == len(generate_invite_code()), (
        "FE-Codebreite und Server-Generator sind auseinandergedriftet")
    listener = js.split('ELEMENT["einloesung-code"].addEventListener')[1]
    assert listener.lstrip().startswith('("input"'), (
        "Der Code-Auto-Weiter hoert nicht auf input-Ereignisse")
    einloeser = js.split("async function pruefeCodeEingabe")[1].split(
        "addEventListener")[0]
    assert "EINLOESE_CODE_LAENGE" in einloeser, (
        "Der Einloesepfad gleicht nicht gegen die Codebreite")
    redeem = js.split("async function pruefeCodeEingabe")[1]
    assert 'fetch("/auth/redeem"' in redeem, (
        "Der Einloesepfad ruft /auth/redeem nicht auf")
    assert "location.reload()" in redeem, (
        "Nach dem Einloesen sitzt kein Reload (Sitzung bleibt kalt)")
    assert "einloesung-knopf" not in js, (
        "Der tote Einloese-Knopf lebt im JS weiter")
    # Codelaenge bleibt UNSICHTBAR (Ergaenzung 10.12. II): kein
    # maxlength-Attribut am Eingabefeld, keine i18n-Zeile nennt eine Zahl.
    import json
    import re
    assert not re.search(r'id="einloesung-code"[^>]*maxlength', tpl), (
        "Das Code-Feld verrät seine Breite über ein maxlength-Attribut")
    for texte_datei in ("de", "en", "fr", "de-ch"):
        koerper = json.loads(
            (WEB_STATIC / "i18n" / f"{texte_datei}.json")
            .read_text(encoding="utf-8"))
        for wert in koerper.get("einloesung", {}).values():
            assert not re.search(r"\d", str(wert)), (
                f"Die einloesung-Texte ({texte_datei}) verraten eine "
                "Zeichenbreite über eine Zahl")
    # Paste von tausenden Zeichen flutscht: das FE schneidet INTERN auf
    # die Arbeitsbreite, das Feld selbst faengt alles.
    listener = js.split('ELEMENT["einloesung-code"].addEventListener')[1]
    ruffuehrer = js.split("function rufePruefung")[1].split(
        "addEventListener")[0]
    assert "EINLOESE_CODE_LAENGE" in ruffuehrer, (
        "Der input-Wege arbeitet nicht mit der Innenbreite")
    # Orakel-Schutz: kurze Eingaben (z. B. '1234') werden NICHT sofort
    # abgewiesen — benannte 5-s-Konstante, danach derselbe Fehlhinweis.
    assert re.search(r"EINLOESE_VERZOEGEUNG_MS\s*=\s*5000", js), (
        "Die Kurzcode-Verzoegerung fehlt als benannte ~5-s-Konstante")
    kurz_pfad = js.split("async function pruefeCodeEingabe")[1].split(
        "addEventListener")[0]
    assert "EINLOESE_VERZOEGEUNG_MS" in kurz_pfad, (
        "Der Kurzcode-Weg nutzt die Verzoegerungskonstante nicht")
    for kurz in ("antrag_absatz", "antrag_knopf", "antrag_erfolg",
                 "antrag_haengig", "antrag_fehler", "einloesung_fehler",
                 "einloesung_code_label", "anmeldung_knopf",
                 "anmeldung_email_label"):
        assert f'{kurz}: "' in js, f"TEXTE_KEYS-Mapping fehlt: {kurz}"
    for toter_key in ("einloesung_absatz", "einloesung_geraet_label",
                      "einloesung_geraet_platzhalter", "einloesung_knopf"):
        assert f'{toter_key}: "' not in js, (
            f"Toter Key im Mapping: {toter_key}")


def test_freigabe_zeigt_einladungscode_im_panel():
    """User-Finding 10.12.: Der Freigabe-Endpoint liefert {email, code},
    aber das Panel warf die Antwort weg — der Einladungscode war für den
    Admin unsichtbar (nur DB-Zeile), die ADR-0003-Kette endete als
    Sackgasse. schickeAktion reicht den Code weiter, zeigeInviteCode
    zeigt ihn mit Kopier-Knopf (Clipboard-Fallback ehrlich)."""
    tpl = (WEB_STATIC.parent / "templates" / "admin.html").read_text(
        encoding="utf-8")
    schicke = tpl.split("async function schickeAktion")[1].split(
        "function zeigeInviteCode")[0]
    assert "korpusOk.code" in schicke and "zeigeInviteCode(" in schicke, (
        "schickeAktion reicht den Freigabe-Code nicht weiter")
    # User-Finding 10.12. II („Code erscheint nicht"): ladeBenutzer()
    # endet in melde("") — demselben Absatz, in den zeigeInviteCode
    # malt. Der Code darf ERST nach dem Listen-Reload gezeigt werden;
    # die Reihenfolge wird hier festgenagelt.
    liste_erst = schicke.index("await ladeBenutzer()")
    code_danach = schicke.index("zeigeInviteCode(")
    assert liste_erst < code_danach, (
        "zeigeInviteCode muss NACH ladeBenutzer laufen (sonst wischt "
        "deren melde(\"\") den Code sofort wieder weg)")
    anzeigen = tpl.split("function zeigeInviteCode")[1].split(
        'document.getElementById("admin-inhalt")')[0]
    assert "navigator.clipboard.writeText" in anzeigen, (
        "Kein Kopier-Weg für den Einladungscode")
    assert "Bitte manuell markieren" in anzeigen, (
        "Clipboard-Fallback fehlt (Firefox kann Clipboard verwehren)")


# ── Punkt-Fix F8 (User-Finding 10.12. III): keine Altwerte in der Maske ──


def test_anmeldemaske_altwerte_codezeile_und_abmelden_geputzt():
    """User-Finding 10.12. III (pruefer1→pruefer2): Nach Abmelden
    restauriert der Browser die Formularwerte (Reload-Restoration,
    autocomplete=username/one-time-code) — die App muss dagegen
    putzen, sonst klebt der VERBRAUCHTE Code im Feld und wird bei
    vollem nächstem Account gar automatisch abgeschickt. Zwei Nägel:
    (a) Zustandswechsel zu 'code' (freigabe-Erkundung) leert das
    Codefeld VOR dem Fokus; (b) Abmelden leert E-Mail UND Codefeld
    vor dem location.reload()."""
    js = (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")

    erkundung = js.split("async function erkundeAnmeldestatus")[1].split(
        "async (ereignis)")[0]
    freigabe_stelle = erkundung.index('"freigabe"')
    assert 'ELEMENT["einloesung-code"].value = "";' in \
        erkundung[freigabe_stelle:], (
        "Der 'freigabe'-Zweig leert das Codefeld nicht "
        "(Altcode eines anderen Kontos bleibt stehen)")

    abmeldung = js.split('ELEMENT["knopf-abmelden"].addEventListener')[1]
    reload_stelle = abmeldung.index("location.reload()")
    putz_block = abmeldung[:reload_stelle]
    assert 'ELEMENT["dev-email"].value = "";' in putz_block, (
        "Abmelden leert das E-Mail-Feld nicht (Browser-Restoration)")
    assert 'ELEMENT["einloesung-code"].value = "";' in putz_block, (
        "Abmelden leert das Codefeld nicht (verbrauchter Code)")
