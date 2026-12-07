"""TB-23b (#27): Sprachauswahl — Einstellungszone, Persistenz-Endpoint,
Accept-Language-INIT bei Neuanlage.

Abgedeckte Nahtstellen:

(PAIR 1) Backend-Setting-Endpoint ``PUT /auth/me/sprache``
    - 401 ohne gültige Session (Gerätetoken-Cookie),
    - Persistenz: Wahl landet in ``users.sprache``, überlebtLogout/
      Neu-Anmeldung (Neueinlösen eines zweiten Codes desselben Kontos),
      schlägt in ``GET /auth/me`` und im resolver-gerenderten
      ``<html lang>`` von ``GET /`` nieder,
    - Validierung: nur die vier Angebotssprachen (de/fr/en/de-ch),
      Normalisierung (Groß-/Kleinschreibung, '_' vs '-'), sonst 422 und
      keine Mutation.

(PAIR 2) Accept-Language-INIT bei NEUANLAGE (Stufe 2 der Resolver-Kette,
    sonst 'de'): Neuanlage-Pfade ``POST /admin/users`` und
    ``POST /admin/approve`` sowie NULL-Rückstandsbefüllung im
    Signup-/Einlöse-Pfad ``POST /auth/redeem`` (nur wenn users.sprache
    noch NULL ist — niemals Überschreiben einer getroffenen Wahl).

(PAIR 3) Einstellungszone: Select ``#auswahl-sprache`` mit VIER endonymen
    Labels (Deutsch / Français / English / Schwyzerdütsch), Werte
    de/fr/en/de-ch, hartcodiert (KEINE neuen i18n-Keys), initiale
    Auswahl serverseitig aus der resolvieren Sprache. Disjunkt zum
    Filter-Dropdown #auswahl-filter (TB-28-Lane).

(PAIR 4) Commit-Naht: ``committiereEinstellungen`` führt die Sprachwahl
    wie alle anderen Einstellungen erst beim Zuklappen der Zone aus
    (kein Mid-Edit-Flackern), persistiert per ``PUT /auth/me/sprache``,
    führt ``window.I18N.wechsle`` (neue JSON fetchen, Dialogtexte neu)
    aus und lädt die Seite neu, damit die server-seitig gerenderten
    statischen Labels nachziehen (ABWÄGUNG dokumentiert in viewer.js).

Strategie: property-verankerte String-Asserts nach test_tastatur.py-
Muster (Ankerfenster großzügig), Integrationstests über TestClient
(Hausmuster test_portal_auth.py — echte temp-SQLite, kein Mocking).
"""

import pathlib
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

#: Flag-Spalten der users-Tabelle (Reihenfolge fix, siehe app/schema.py).
FLAG_SPALTEN = (
    "download", "upload", "rotate", "mark_private",
    "edit_description", "edit_capture_date",
)


def baue_client(tmp_path) -> TestClient:
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def portal(tmp_path):
    """Liefert Client + DB-Pfad für einen Test."""
    client = baue_client(tmp_path)
    with client:
        yield SimpleNamespace(client=client, db_pfad=tmp_path / "viewer.sqlite3")


def seed_benutzer_mit_code(db_pfad, code, *, email="lisa@example.org",
                           sprache=None):
    """Legt direkt in der DB einen Benutzer samt ungenutztem Code an.

    ``sprache`` — Startwert für users.sprache (None = ungefragt, Resolver
    fällt dynamisch auf Accept-Language/'de').
    """
    platzhalter = ", ".join("?" * len(FLAG_SPALTEN))
    spalten = ", ".join(FLAG_SPALTEN)
    werte = [0] * len(FLAG_SPALTEN)
    conn = sqlite3.connect(db_pfad)
    jetzt = datetime.now(timezone.utc)
    ablauf = jetzt + timedelta(days=7)
    try:
        cur = conn.execute(
            f"INSERT INTO users (email, sprache, {spalten}, created_at)"
            f" VALUES (?, ?, {platzhalter}, ?)",
            (email, sprache, *werte, jetzt.isoformat()),
        )
        conn.execute(
            "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
            " used_at) VALUES (?, ?, ?, ?, NULL)",
            (code, cur.lastrowid, jetzt.isoformat(), ablauf.isoformat()),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def seed_nur_code(db_pfad, code, *, email="lisa@example.org"):
    """Zusätzlicher Einladecode für BESTEHENDEN Benutzer (Neuanmeldung)."""
    conn = sqlite3.connect(db_pfad)
    jetzt = datetime.now(timezone.utc)
    ablauf = jetzt + timedelta(days=7)
    try:
        benutzer = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
        assert benutzer is not None, f"Seed-Reihenfolge: {email} fehlt"
        conn.execute(
            "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
            " used_at) VALUES (?, ?, ?, ?, NULL)",
            (code, benutzer[0], jetzt.isoformat(), ablauf.isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def users_sprache(db_pfad, email):
    """Direkter DB-Blick: users.sprache des Benutzers (Wahrheitsquelle)."""
    conn = sqlite3.connect(db_pfad)
    try:
        zeile = conn.execute(
            "SELECT sprache FROM users WHERE email = ?", (email,)
        ).fetchone()
        return None if zeile is None else zeile[0]
    finally:
        conn.close()


def melde_an(client, db_pfad, code, *, email="lisa@example.org",
             accept_language=None):
    """Seedet (falls nötig) und löst den Code ein → Cookie im Client."""
    if users_sprache(db_pfad, email) is None and not _user_existiert(db_pfad, email):
        seed_benutzer_mit_code(db_pfad, code, email=email)
    kopf = {"Accept-Language": accept_language} if accept_language else {}
    antwort = client.post("/auth/redeem", json={"code": code, "label": "Test"},
                          headers=kopf)
    assert antwort.status_code == 200, antwort.text
    return antwort


def _user_existiert(db_pfad, email):
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT 1 FROM users WHERE email = ?", (email,)
        ).fetchone() is not None
    finally:
        conn.close()


# ═══════════════ PAIR 1: PUT /auth/me/sprache — Setting-Endpoint ══════════


def test_put_meine_sprache_ohne_sitzung_401(portal):
    """Ohne Gerätetoken-Cookie: 401, keine Mutation möglich."""
    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "fr"})
    assert antwort.status_code == 401, antwort.text


def test_put_meine_sprache_persistiert_in_users_spalte(portal):
    """Wahl landet in users.sprache und schlägt in /auth/me UND im
    resolver-gerenderten <html lang> nieder (Sofort-Wirkung nach Reload)."""
    melde_an(portal.client, portal.db_pfad, "code-spra1")

    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "fr"})
    assert antwort.status_code == 200, antwort.text
    assert antwort.json()["sprache"] == "fr"

    assert portal.client.get("/auth/me").json()["sprache"] == "fr"
    assert users_sprache(portal.db_pfad, "lisa@example.org") == "fr"

    html = portal.client.get("/", headers={"Accept-Language": "de"}).text
    assert '<html lang="fr"' in html, (
        "Persistierte Wahl muss den Server-Renderer an <html lang> führen"
    )


def test_put_meine_sprache_ueberlebt_logout_und_neuanmeldung(portal):
    """Bindend: Wahl überlebt Session-Clear/Neuanmeldung — nach Logout und
    Wiedereinlösen eines ZWEITEN Codes desselben Kontos steht sie erneut."""
    seed_benutzer_mit_code(portal.db_pfad, "code-spra2")
    melde_an(portal.client, portal.db_pfad, "code-spra2")
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "de-ch"}
    ).status_code == 200

    portal.client.post("/auth/logout")
    assert portal.client.get("/auth/me").status_code == 401  # Session tot

    seed_nur_code(portal.db_pfad, "code-spra3")
    melde_an(portal.client, portal.db_pfad, "code-spra3")
    assert portal.client.get("/auth/me").json()["sprache"] == "de-ch"


def test_put_meine_sprache_weist_unbekannte_marke_ab(portal):
    """Nur die vier Angebotssprachen: 422, users.sprache unangetastet."""
    melde_an(portal.client, portal.db_pfad, "code-spra4")
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "fr"}
    ).status_code == 200

    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "xx"})
    assert antwort.status_code == 422, antwort.text
    assert users_sprache(portal.db_pfad, "lisa@example.org") == "fr"


def test_put_meine_sprache_normalisiert_marke(portal):
    """Groß-/Kleinschreibung und '_' → '-' werden akzeptiert (Hauskonven­tion
    der Resolver-Normalisierung, app/i18n._normalisiere-Equivalent)."""
    melde_an(portal.client, portal.db_pfad, "code-spra5")

    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": " EN "}
    ).json()["sprache"] == "en"
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "de_ch"}
    ).json()["sprache"] == "de-ch"


# ═══════════ PAIR 2: Accept-Language-INIT bei NEUANLAGE (Stufe 2 → 'de') ═══


def _schreibe_pending(db_pfad, email):
    conn = sqlite3.connect(db_pfad)
    try:
        conn.execute(
            "INSERT INTO pending_requests (email, requested_at, status)"
            " VALUES (?, datetime('now'), 'pending')", (email,))
        conn.commit()
    finally:
        conn.close()


def test_neuanlage_admin_users_initialisiert_aus_accept_language(portal):
    """POST /admin/users (Neuanlage mit Flags): users.sprache startet mit
    dem Stufe-2-Match des Accept-Language-Headers ('fr-CH' → 'fr')."""
    antwort = portal.client.post(
        "/admin/users",
        json={"email": "max@example.org", "is_admin": False},
        headers={"X-Admin-Token": "test-admin-token",
                 "Accept-Language": "fr-CH,fr;q=0.8,en;q=0.5"},
    )
    assert antwort.status_code == 201, antwort.text
    assert users_sprache(portal.db_pfad, "max@example.org") == "fr"


def test_neuanlage_ohne_header_faellt_auf_de(portal):
    """Sonst-Klausel: fehlt der Kopf, gilt der Resolver-Fallback 'de'
    (nicht NULL — die Initialisierung ist Teil der Neuanlage)."""
    antwort = portal.client.post(
        "/admin/users",
        json={"email": "ohne@example.org", "is_admin": False},
        headers={"X-Admin-Token": "test-admin-token"},
    )
    assert antwort.status_code == 201, antwort.text
    assert users_sprache(portal.db_pfad, "ohne@example.org") == "de"


def test_neuanlage_freigabe_kern_initialisiert_aus_accept_language(portal):
    """Zweiter Neuanlage-Pfad: POST /admin/approve (freigabe_kern) erzeugt
    den Benutzer — derselbe INIT-Vertrag mit dem requestseitigen Header."""
    _schreibe_pending(portal.db_pfad, "frey@example.org")
    antwort = portal.client.post(
        "/admin/approve",
        json={"email": "frey@example.org"},
        headers={"X-Admin-Token": "test-admin-token",
                 "Accept-Language": "en-US,en;q=0.9"},
    )
    assert antwort.status_code == 200, antwort.text
    assert users_sprache(portal.db_pfad, "frey@example.org") == "en"


def test_redeem_fillt_nur_null_rueckstaende(portal):
    """Signup-/Einlöse-Pfad: Der EINLÖSENDE spricht mit eigenem Browser —
    genau hier darf der INIT nachziehen, aber NUR für users.sprache NULL
    (Vorschreib-/Altbestand-Fall). Eine getroffene Wahl bleibt unberührt."""
    seed_benutzer_mit_code(portal.db_pfad, "code-null1", email="anna@example.org")
    melde_an(portal.client, portal.db_pfad, "code-null1", email="anna@example.org",
             accept_language="en-GB,en;q=0.9")
    assert users_sprache(portal.db_pfad, "anna@example.org") == "en"

    seed_benutzer_mit_code(portal.db_pfad, "code-vorr2", email="berta@example.org",
                           sprache="fr")
    melde_an(portal.client, portal.db_pfad, "code-vorr2", email="berta@example.org",
             accept_language="en-GB,en;q=0.9")
    assert users_sprache(portal.db_pfad, "berta@example.org") == "fr", (
        "INIT darf keine bestehende Wahl überschreiben"
    )


# ══════════ PAIR 3: Einstellungszone — Select mit vier endonymen Labels ════

VIEWER_HTML_PFAAD = pathlib.Path(__file__).resolve().parents[1] / \
    "app" / "templates" / "viewer.html"


def _zone_einstellungen_html():
    html = VIEWER_HTML_PFAAD.read_text(encoding="utf-8")
    anfang = html.index('id="zone-einstellungen"')
    ende = html.index("Filmstreifen", anfang)
    return html[anfang:ende]


def test_einstellungszone_hat_sprach_select_mit_vier_endonymen_labels():
    """Vier Optionen, Werte de/fr/en/de-ch, Labels ENDONYM und bewusst
    hardcodet (KEINE neuen i18n-Keys — der JSON-Schema-Test bleibt unberührt)."""
    zone = _zone_einstellungen_html()
    assert 'id="auswahl-sprache"' in zone, (
        "Einstellungszone führt kein Sprach-Select #auswahl-sprache"
    )
    for wert, endonym in [
        ("de", ">Deutsch<"),
        ("fr", ">Français<"),
        ("en", ">English<"),
        ("de-ch", ">Schwyzerdütsch<"),
    ]:
        mustersuche = f'value="{wert}"'
        assert mustersuche in zone, f"Wert {wert} fehlt im Sprach-Select"
        assert endonym in zone, f"Endonymes Label {endonym} fehlt"
    assert 'aria-label="Sprache"' in zone or "Sprache" in zone


def test_sprach_select_disjunkt_vom_filter_dropdown():
    """Merge-Kollisionssicherheit: #auswahl-filter (TB-28-Lane) bleibt
    unangetastet — zwei GETRENNT Felder, keine Verschränkung, das neue
    Feld sitzt NICHT im Filter-label."""
    zone = _zone_einstellungen_html()
    filter_feld_anfang = zone.index('id="auswahl-filter"')
    filter_feld_ende = zone.index("</label>", filter_feld_anfang)
    filter_feld = zone[filter_feld_anfang:filter_feld_ende]
    assert "auswahl-sprache" not in filter_feld
    sprache_position = zone.index('id="auswahl-sprache"')
    assert sprache_position > zone.index("</label>", filter_feld_ende)


def test_sprach_select_initialwaerter_kommt_vom_resolver():
    """Initiale Auswahl wird SERVERSEITIG aus der resolvieren Sprache
    ({{ sprache }}-Kontextvariable) als selected gerendert — kein JS-
    Nachziehen der Startstellung nötig."""
    zone = _zone_einstellungen_html()
    assert "{% if sprache == 'fr' %}selected{% endif %}" in zone
    assert "{% if sprache == 'de' %}selected{% endif %}" in zone


def test_route_rendert_gewaehlte_option_selected(portal):
    """Integration: persistierte users.sprache='fr' → Server rendert die
    fr-Option mit selected-Markierung im Zonen-HTML."""
    seed_benutzer_mit_code(portal.db_pfad, "code-sel1")
    melde_an(portal.client, portal.db_pfad, "code-sel1")
    portal.client.put("/auth/me/sprache", json={"sprache": "fr"})
    html = portal.client.get("/", headers={"Accept-Language": "de"}).text
    choice_fragment = html[html.index('id="auswahl-sprache"'):]
    assert 'value="fr" selected' in choice_fragment
    assert 'value="de" selected' not in choice_fragment


# ═══════════ PAIR 4: Commit-Naht — committiereEinstellungen + I18N.wechsle ═

VIEWER_JS_PFAAD = pathlib.Path(__file__).resolve().parents[1] / \
    "app" / "static" / "js" / "viewer.js"
I18N_JS_PFAAD = pathlib.Path(__file__).resolve().parents[1] / \
    "app" / "static" / "js" / "i18n.js"


def _viewer_js():
    return VIEWER_JS_PFAAD.read_text(encoding="utf-8")


def _i18n_js():
    return I18N_JS_PFAAD.read_text(encoding="utf-8")


def test_commit_naht_liest_sprach_select_beim_zuklappen():
    """Wie alle Einstellungen: Auswahl wird erst beim Zuklappen der Zone
    wirksam (kein Mid-Edit-Flackern) — committiereEinstellungen liest das
    Feld; das Element ist in der ELEMENT-Registry registriert."""
    js = _viewer_js()
    anfang = js.index("async function committiereEinstellungen")
    Fenster = js[anfang:anfang + 2500]
    assert '"auswahl-sprache"' in js[:js.index("function zeigeToast")], (
        "#auswahl-sprache fehlt in der ELEMENT-Registry"
    )
    assert 'ELEMENT["auswahl-sprache"]' in Fenster, (
        "Commit-Naht liest das Sprach-Feld nicht"
    )


def test_commit_naht_persistiert_per_put_auth_me_sprache():
    """Sprachwechsel persistiert SOFORT bei der Commit-Naht über den
    Setting-Endpoint (PUT /auth/me/sprache, JSON-Body {sprache})."""
    js = _viewer_js()
    anfang = js.index("async function committiereEinstellungen")
    Fenster = js[anfang:anfang + 3500]
    assert '"/auth/me/sprache"' in Fenster, (
        "Sprach-Commit schlägt nicht auf PUT /auth/me/sprache zu"
    )
    assert 'methode: "PUT"' in Fenster or "methode: 'PUT'" in Fenster
    assert "bodyJson: { sprache:" in Fenster or "{ sprache:" in Fenster


def test_commit_naht_wechsle_vor_seitenzug_in_ruecke_sprache_nach():
    """Sofort-Wirkung: In rueckeSpracheNach wird die neue Sprachdatei
    bezogen (window.I18N.wechsle — dynamische Texte ohne Bilder-Reload)
    BEVOR der Seitenzug die serverseitig gerenderten statischen Labels
    nachzieht; die dokumentierte Abwägung (ABWÄGUNG) steht an der Naht."""
    js = _viewer_js()
    koerper = js.split("async function rueckeSpracheNach")[1][:700]
    assert "window.I18N.wechsle(" in koerper
    assert "location.reload();" in koerper
    assert koerper.index("window.I18N.wechsle(") < koerper.index(
        "location.reload();")
    anfang = js.index("async function committiereEinstellungen")
    assert "ABWÄGUNG" in js[anfang:], (
        "Die Reload-Abwägung muss an der Commit-Naht dokumentiert sein"
    )


def test_commit_naht_leeres_filter_album_bleibt_erstrebenswert_unveraendert():
    """Regressionssicherung des bestehenden Vertrags: Filter/Album-Sortier-
    Bearbeitung committet WIE BISHER — die Sprachnaht ist ADDITIV, sie darf
    den frühen Return für 'nichts geändert (ohne Sprache)' nicht aufheben."""
    js = _viewer_js()
    anfang = js.index("async function committiereEinstellungen")
    Fenster = js[anfang:anfang + 2500]
    assert "if (!geaendert && !spracheGespeichert) return;" in Fenster, (
        "Früh-Return-Vertrag (nichts geändert, keine Sprachwahl) beschädigt"
    )


def test_i18n_js_bietet_wechsle_an_ohne_zweiten_fetch():
    """I18N.wechsle = Laufzeitsprachwechsel: neuer Dateipfad durch DENSELBEN
    lade()-Pfad (weiterhin GENAU EIN fetch-Statement je Datei; in-memory
    Cache je Sprache bleibt sinnvoll erhalten — deployübergreifende Frische
    liefert der ?v=-Inhalts-Hash)."""
    js = _i18n_js()
    assert "function wechsle" in js, "I18N.wechsle fehlt"
    assert js.count("fetch(") == 1, "langsames Zweit-fetch erschienen"
    assert "wechsle," in js, "wechsle ist nicht am window.I18N-Export"
