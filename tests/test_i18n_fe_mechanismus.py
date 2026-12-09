"""TB-23a (#26): FE-Mechanismus — Nachladen, html lang, TEXTE-Wrapper.

Abgedeckte Nahtstellen (Akzeptanzkriterien des Issues):

(1) FE lädt NUR die aktive Sprache: i18n.js leitet die Sprache aus
    <html lang> ab, holt GENAU EINE JSON-Datei (`/static/i18n/<sprache>.
    json`) und hält sie in einem in-memory Cache — strukturell genagelt:
    Cache-Check VOR dem fetch, GENAU EIN fetch-Statement je Datei.
    Damit steht der Request-Count-Erfahrungswert „1 Datei je Sprache und
    Seitensitzung" im Code selbst, nicht nur im Testlauf.
(2) document.documentElement.lang wird dynamisch gesetzt/geführt.
(3) TEXTE-Objekt in viewer.js ist nur noch ein WRAPPER auf den i18n-
    Lookup (Proxy, Kurzname → Namespaced-Key); die deutschen Urtexte
    leben AUSSCHLIESSLICH in de.json (Extraktionsquelle) — viewer.js
    enthält kein hartcodiertes TEXTE-Literal mehr.
(4) Wrapperschlüssel decken die de.json-Keymenge 1:1 ab (weder fehlend
    noch überzählig — Merge-Kollisionen/-vergessenheiten klingen hier an).
(5) Route '/' rendert html lang aus der RESOLVIERTEN Sprache (Resolver-
    Kette am echten TestClient, Accept-Language sowie gespeicherte
    users.sprache; kein Mocking — Hausmuster test_admin_panel.py).

Strategie: property-verankerte String-Asserts nach test_tastatur.py-
Muster (Ankerfenster großzügig), Integrationstests über TestClient.
"""

import json
import pathlib
import re
import sqlite3

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token

APP_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app"
VIEWER_JS = APP_ORDNER / "static" / "js" / "viewer.js"
I18N_JS = APP_ORDNER / "static" / "js" / "i18n.js"
VIEWER_HTML = APP_ORDNER / "templates" / "viewer.html"
DE_JSON = APP_ORDNER / "static" / "i18n" / "de.json"

#: Deutsche Urtexte, die NACH der Migration in viewer.js verschwunden
#: sein müssen (jetzt alleinige Heimat: app/static/i18n/de.json).
VORMALS_HARTCODIERT = (
    "Es sind keine Alben",
    "Dieses Album enthält keine sichtbaren Bilder",
    "Bitte am Portal anmelden",
    "Das war das letzte Bild",
    "– Einbinden (LUKS) und Seite neu laden",
    "Aktion fehlgeschlagen",
    "Favorit markiert",
    "Wieder am Anfang der Übersicht",
)


def _viewer_js() -> str:
    return VIEWER_JS.read_text(encoding="utf-8")


def _i18n_js() -> str:
    return I18N_JS.read_text(encoding="utf-8")


def _viewer_html() -> str:
    return VIEWER_HTML.read_text(encoding="utf-8")


# ════════════════ (1)+(2): i18n.js — Nachladen nur aktive Sprache ════════


def test_i18n_js_leitet_sprache_aus_html_lang_ab():
    js = _i18n_js()
    assert 'getAttribute("lang")' in js, (
        "i18n.js liest die aktive Sprache nicht aus <html lang>"
    )


def test_i18n_js_cached_und_laedt_genau_eine_datei():
    """Request-Count-Nagel: Cache-Prüfung VOR fetch, GENAU EIN fetch,
    Cache ist eine Map im Speicher (kein localStorage-Zweitpfad)."""
    js = _i18n_js()
    assert js.count("fetch(") == 1, (
        "i18n.js enthält mehr als einen fetch — Nachladen muss auf die "
        "AKTIVE Sprache begrenzt bleiben (genau eine Datei)"
    )
    cache_pos = js.index("CACHE")
    fetch_pos = js.index("fetch(")
    assert "CACHE.has(" in js and cache_pos < fetch_pos, (
        "Fetch erfolgt ohne vorherigen Cache-Check (in-memory Cache "
        "würde umgangen)"
    )
    assert "new Map()" in js, "in-memory Cache (Map) fehlt"
    assert "`/static/i18n/${" in js, (
        "Sprachdatei-URL ist nicht auf die aktive Sprache templatiert"
    )
    assert "localStorage" not in js and "sessionStorage" not in js, (
        "Zweit-Cache außerhalb des Speichers unerwartet"
    )


def test_i18n_js_setzt_html_lang_dynamisch():
    js = _i18n_js()
    assert "document.documentElement.lang = sprache" in js, (
        "<html lang> wird nach dem Laden der aktiven Sprache nicht gesetzt"
    )


def test_i18n_js_rendernt_platzhalter_syntax():
    js = _i18n_js()
    assert js.count(".replace(") == 1, (
        "Es gibt nicht GENAU EINE Ersetzungsstelle für '{name}'-Platzhalter"
    )
    assert re.search(r"/\\\{\((.+?)\\\}/g", js), (
        "'{name}'-Platzhalter-Ersetzung fehlt (Vertrag Backend: Key + "
        "Platzhalterdict, FE rendert)"
    )


def test_boot_wartet_auf_die_sprachdatei_bevor_TEXTE_laeuft():
    js = _viewer_js()
    boot_pos = js.index("(async function boot")
    bootstrap = js[boot_pos : boot_pos + 600]
    assert "I18N.bereit" in bootstrap, (
        "Boot startet ohne i18n-Bereitschaft — TEXTE-Lookups könnten "
        "gegen ungeladene Sprachdaten rennen"
    )


# ════════════════════ (2): viewer.html — dynamisches html lang ═══════════


def test_viewer_html_lang_ist_dynamisch_gerendert():
    html = _viewer_html()
    assert '<html lang="{{ sprache }}"' in html, (
        "viewer.html rendert lang nicht aus der resolvieren Sprache"
    )
    assert 'data-statik-v="{{ statik_v }}"' in html, (
        "Statik-Versions-Handle fehlt — Sprachdatei-fetch hätte keinen "
        "?v=Inhalts-Hash (immutable-Cache-Falle)"
    )


def test_i18n_js_laeuft_vor_viewer_js():
    html = _viewer_html()
    pos_i18n = html.index('src="/static/js/i18n.js')
    pos_viewer = html.index('src="/static/js/viewer.js')
    assert pos_i18n < pos_viewer, (
        "i18n.js muss vor viewer.js geladen sein (Sprachzustand für den "
        "TEXTE-Wrapper"
    )


# ═══════════════ (3)+(4): TEXTE-Wrapper + Keymenge 1:1 ═══════════════════


def test_viewer_texte_ist_proxy_wrapper_auf_i18n_lookup():
    js = _viewer_js()
    assert "new Proxy(" in js, "TEXTE ist kein Lookup-Wrapper mehr?"
    assert "window.I18N.t(" in js, "Wrapper delegiert nicht an I18N.t"
    for urtext in VORMALS_HARTCODIERT:
        assert urtext not in js, (
            f"Urtext '{urtext}…' steht noch hartcodiert in viewer.js — "
            "Extraktion in de.json unvollständig"
        )


def test_texte_wrapperschluessel_decken_de_json_keymenge_ab():
    wrappings = dict(
        re.findall(
            r"^    ([a-z_0-9]+): \"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)\"",
            _viewer_js(),
            flags=re.MULTILINE,
        )
    )
    assert wrappings, "Keine TEXTE_KEYS-Mapping-Tabelle gefunden"
    de_flach: dict[str, str] = {}

    def flach(objekt, praefix=""):
        for schluessel, wert in objekt.items():
            pfad = f"{praefix}{schluessel}"
            if isinstance(wert, dict):
                flach(wert, pfad + ".")
            else:
                de_flach[pfad] = wert

    flach(json.loads(DE_JSON.read_text(encoding="utf-8")))
    # TB-19d (#22): Panel-Keys (Namespace 'admin.') leben für die
    # BENUTZERVERWALTUNG in admin.html (direkt via window.I18N.t, kein
    # viewer.js-Proxy) — sie sind bewusst KEINE TEXTE_KEYS-Einträge:
    panel_keys = {key for key in de_flach if key.startswith("admin.")}
    # #36 (Welle 6b, Block 3): Wartungs-Keys (Namespace 'wartung.') leben
    # auf dem Voll-503-Wartungsbildschirm (app/wartung.py — eigener
    # IIFE-Kontext OHNE viewer.js) — ebenfalls bewusst KEINE
    # TEXTE_KEYS-Einträge, aber ebenso NUTZERSICHT (vier Locales):
    panel_keys |= {key for key in de_flach if key.startswith("wartung.")}
    # #41 (Welle 6b): Nachtbericht-Keys (Namespace 'nachtbericht.*') leben
    # im Betriebsbereich-IIFE des admin.html (direkt via window.I18N.t mit
    # deutschem Fallback, KEIN viewer.js-Proxy) — gleiche Ausnahme wie
    # admin./wartung. über:
    panel_keys |= {key for key in de_flach if key.startswith("nachtbericht.")}
    # Spec 6c (Meldewesen, 2026-12-09): Meldungstexte (Namespace 'melden.*')
    # leben SERVERSEITIG in app/melden.py (Signal-Versand, reise_ein/
    # Worker-Rendering) — sie sind Nutzersicht per MESSENGER, nie via
    # viewer.js; gleiche Ausnahmeklasse wie admin./wartung./nachtbericht.
    panel_keys |= {key for key in de_flach if key.startswith("melden.")}
    viewer_keys = set(de_flach) - panel_keys
    assert set(wrappings.values()) == viewer_keys, (
        "TEXTE_KEYS deckt die de.json-Keymenge nicht 1:1 ab "
        f"(fehlen: {sorted(viewer_keys - set(wrappings.values()))}, "
        f"überzählig: {sorted(set(wrappings.values()) - viewer_keys)})"
    )


# ═════════════════════ (5): Route '/' resolvier lang echt ════════════════


def _baue_app(verzeichnis) -> TestClient:
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def _seed_nutzer(db_pfad, email: str, sprache: str | None) -> int:
    conn = sqlite3.connect(str(db_pfad))
    try:
        cur = conn.execute(
            "INSERT INTO users (email, is_admin, sprache, created_at)"
            " VALUES (?, 0, ?, '2026-12-07T10:00:00+00:00')",
            (email, sprache),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _geraet_anlegen(db_pfad, user_id: int, token: str) -> None:
    conn = sqlite3.connect(str(db_pfad))
    try:
        moment = "2026-12-07T10:00:00+00:00"
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at,"
            " last_seen_at) VALUES (?, ?, 'Testgerät', ?, ?)",
            (user_id, hash_token(token), moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def test_route_rendert_lang_nach_accept_language(tmp_path):
    """Schritt (2) der Kette am echten Request: ohne gespeicherten Wert
    entscheidet der Accept-Language-Kopf (q-Werte)."""
    with _baue_app(tmp_path) as client:
        antwort = client.get(
            "/", headers={"Accept-Language": "fr-CH,fr;q=0.9,en;q=0.8"}
        )
        assert antwort.status_code == 200
        assert '<html lang="fr" data-statik-v' in antwort.text
        # Ohne Kopf: Fallback (Schritt 3)
        basis = client.get("/")
        assert '<html lang="de" data-statik-v' in basis.text


def test_route_respektiert_gespeicherte_nutzersprache(tmp_path):
    """Schritt (1) der Kette am echten Request: users.sprache gewinnt
    gegen den Accept-Language-Kopf."""
    with _baue_app(tmp_path) as client:
        db_pfad = client.app.state.settings.db_path
        uid = _seed_nutzer(db_pfad, "nutzer@example.org", "de-ch")
        _geraet_anlegen(db_pfad, uid, "geraet-token-1")
        client.cookies.set(COOKIE_NAME, "geraet-token-1")
        antwort = client.get(
            "/", headers={"Accept-Language": "fr,en;q=0.9"}
        )
        assert '<html lang="de-ch" data-statik-v' in antwort.text
