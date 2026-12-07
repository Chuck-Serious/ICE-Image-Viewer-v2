"""FE-Ansichtsfilter 'Nur private' (#34, TB-28).

Nahtstellen des Tickets:

(O1) Dropdown-Option 'privat' im #auswahl-filter — serverseitiges
     Conditional-Render (TB-26b-{% if %}-Muster): sichtbar GENAU für
     is_admin ODER Flag mark_private (Rolle aus derselben Sitzungsquelle
     sitzung_aus_cookie wie TB-26b; Admin-Bypass implizit). KEIN FE-Leak:
     rollfremde/anonyme Browser sehen die Option NICHT im HTML.
     'Nur Geloeschte' bleibt UNVERÄNDERT admin-only (TB-26b-Kontrakt).
(F1) Ladelogik hängt an der BESTEHENDEN ladeNaechsteSeite-Naht: im
     Privat-Modus versehen BEIDE Listen-Endpoints (Einzelalbum +
     Quersicht) ihre URL mit &filter=privat — BACKEND-gefiltert, kein
     FE-Naching; sichtbareItems() lässt die bereits gefilterte Menge
     unangetastet durch.
(F2) Moduswechsel-Klassen (geloeschte / privat / aktive Liste) tauschen
     die ITEM-QUELLE — committiereEinstellungen behandelt den Wechsel
     wie einen Albumwechsel (wähleAlbum-Naht, TB-26b-erweitertes
     filterQuelle-Prädikat).
(B1) Beschriftung via i18n (TB-23a-Mechanik): leeres <option> im
     Template, TEXTE.filter_privat → privat.option nach Bootstrap; Key
     SYNCHRON in allen VIER Sprachdateien (all-Schema-Test greift
     zusätzlich).

Strategie: Renders über echten TestClient (kein FE-Leak beweisbar),
JS-Anker property-verankert mit großzügigen Fenstern
(test_geloeschte_ansicht.py-Muster).
"""

import json
import pathlib
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

REPO = pathlib.Path(__file__).resolve().parents[1]
WEB_DIR = REPO / "app" / "static"
TPL_DIR = REPO / "app" / "templates"
VIEWER_JS = WEB_DIR / "js" / "viewer.js"

TOKEN_ADMIN = "tb28-fe-admin"
TOKEN_MARKERIN = "tb28-fe-markerin"
TOKEN_NORMAL = "tb28-fe-normal"


def _lies(pfad: pathlib.Path) -> str:
    return pfad.read_text(encoding="utf-8")


def _fenster(quelle: str, start_anker: str, end_anker: str, *,
             min_laenge: int = 700) -> str:
    beginn = quelle.index(start_anker)
    ende = quelle.index(end_anker, beginn)
    abschnitt = quelle[beginn:ende]
    assert len(abschnitt) >= min_laenge, (
        f"Ankerfenster unnatürlich klein ({len(abschnitt)} Zeichen) — "
        f"Anker verschoben? ({start_anker!s} … {end_anker!s})"
    )
    return abschnitt


# ───────────────────────────────── O1: Conditional-Render (echtes HTML)


@pytest.fixture()
def options_welt(tmp_path):
    from app.config import Settings
    from app.main import create_app
    from app.schema import FLAG_COLUMNS
    from app.security import hash_token

    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="tb28-fe-admin-token",
        cookie_secure=False,
    )
    (tmp_path / "images").mkdir()
    client = TestClient(create_app(settings=settings))
    with client:
        flags = ",".join(FLAG_COLUMNS)
        rollen = {
            "chef@example.org": (TOKEN_ADMIN, "", 1),
            "clara@example.org": (TOKEN_MARKERIN, "mark_private", 0),
            "lieschen@example.org": (TOKEN_NORMAL, "", 0),
        }
        import sqlite3
        conn = sqlite3.connect(tmp_path / "viewer.sqlite3")
        try:
            for email, (token, aktiv, admin) in rollen.items():
                belegung = ",".join(
                    "1" if name == aktiv else "0" for name in FLAG_COLUMNS
                )
                cur = conn.execute(
                    f"INSERT INTO users (email, {flags}, is_admin, created_at)"
                    f" VALUES (?, {belegung}, ?, '2026-12-07T12:00:00+00:00')",
                    (email, admin),
                )
                conn.execute(
                    "INSERT INTO devices (user_id, token_hash, label,"
                    " created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                    (cur.lastrowid, hash_token(token), "Testgerät",
                     "2026-12-07T12:00:00+00:00", "2026-12-07T12:00:00+00:00"),
                )
            conn.commit()
        finally:
            conn.close()

        def html_fuer(token: str | None) -> str:
            if token is not None:
                client.cookies.set("device_token", token)
            return client.get("/").text

        yield SimpleNamespace(html_fuer=html_fuer)


def _filter_optionen(html: str) -> list[str]:
    """Values der Optionen IM #auswahl-filter (nicht andere Selects)."""
    auswahl = html.split('id="auswahl-filter"', 1)[1]
    block = auswahl.split("</select>", 1)[0]
    return re.findall(r'<option value="([^"]+)"', block)


def test_option_privat_im_admin_html_sechs_optionen(options_welt):
    werte = _filter_optionen(options_welt.html_fuer(TOKEN_ADMIN))
    assert "privat" in werte
    assert "geloeschte" in werte  # TB-26b unverändert
    assert len(werte) == 6  # 4 Basis + geloeschte + privat


def test_option_privat_beim_markerin(options_welt):
    """Flag mark_private OHNE is_admin reicht — die Option ist da
    (global sechster Wert im Dropdown); 'geloeschte' bleibt davon
    UNBERÜHRT admin-only (bindender TB-26b-Kontrakt, Endpoint 404-
    guarded): der Markierer erhält die Optionen alle/ungesehen/gesehen/
    favoriten + privat (5 dargestellte), NICHT ein geloeschte, dessen
    Backend ihm 404en würde."""
    werte = _filter_optionen(options_welt.html_fuer(TOKEN_MARKERIN))
    assert "privat" in werte
    assert "geloeschte" not in werte
    assert len(werte) == 5


def test_kein_fe_leak_rollfremd_und_anonym(options_welt):
    """Rollfremde sehen GENAU den bisherigen Satz (ohne privat, ohne
    geloeschte) und anonyme Browser ebenso — Conditional-Render, kein
    FE-Leak."""
    werte = _filter_optionen(options_welt.html_fuer(TOKEN_NORMAL))
    assert "privat" not in werte
    assert werte == ["alle", "ungesehen", "gesehen", "favoriten"]
    anonym = _filter_optionen(options_welt.html_fuer(None))
    assert "privat" not in anonym
    assert "geloeschte" not in anonym
    assert anonym == ["alle", "ungesehen", "gesehen", "favoriten"]


# ─────────────────────────── F1/F2: viewer.js-Naht (property-verankert)


def test_texte_key_filter_privat_verweist_auf_privat_option():
    js = _lies(VIEWER_JS)
    assert 'filter_privat: "privat.option"' in js


def test_lade_naht_verichtet_filter_privat_auf_beide_endpoints():
    """Im Privat-Modus versehen BEIDE Listen-URLs (Einzelalbum wie
    Quersicht) den bestehenden Aufruf mit &filter=privat — an EINER
    Stelle (filterZusatz, der auf istPrivatModus() hört), kein zweiter
    Ladepfad."""
    js = _lies(VIEWER_JS)
    block = _fenster(
        js,
        "async function ladeNaechsteSeite",
        "async function sicherstelleVorblick",
    )
    assert "filterZusatz()" in block
    assert "`/api/images/all?page=" in block
    assert "`/api/albums/" in block
    zusatz = _fenster(
        js, "function filterZusatz", "/* ── Zustand", min_laenge=300)
    assert "istPrivatModus()" in zusatz
    assert '"&filter=privat"' in js  # der einzige Filterzusatz im JS


def test_sichtbarkeits_filter_laesst_backend_menge_durch():
    """Geloeschte UND privat: die Quelle liefert bereits die finale
    Menge — sichtbareItems() reicht sie durch (kein clientseitiges
    Nachfiltern, das die Backend-Filterung still umgehen würde)."""
    js = _lies(VIEWER_JS)
    block = _fenster(js, "function sichtbareItems()", "function wrapIndex")
    assert re.search(
        r"if \(istGeloeschteModus\(\) \|\| istPrivatModus\(\)\) return true;",
        block,
    ), "Privat-Modus wird in sichtbareItems() nicht durchgereicht"


def test_committiere_behandelt_privat_wechsel_als_quellenklassen_wechsel():
    """Wechsel privat↔alle (gleiches Album) muss die Item-Quelle neu
    ziehen (Backend-Menge!), wie TB-26b es für geloeschte etabliert
    hat — filterQuelle ordnet JEDEN Filter einer Quellen-Klasse zu."""
    js = _lies(VIEWER_JS)
    block = _fenster(
        js,
        "async function committiereEinstellungen",
        'ELEMENT["greif-einstellungen"]',
    )
    assert "moduswechsel" in block
    assert "filterQuelle(" in block
    assert "await wähleAlbum(album)" in block
    quellemapping = _fenster(js, "function filterQuelle", "/* ── Zustand")
    assert '"geloeschte"' in quellemapping
    assert '"privat"' in quellemapping
    assert '"aktiv"' in quellemapping


def test_bootstrap_beschrifft_die_leere_privat_option():
    js = _lies(VIEWER_JS)
    assert 'option[value="privat"]' in js
    assert "TEXTE.filter_privat" in js
    boot = js[js.index("(async function boot()"):]
    assert "beschriftePrivatOption()" in boot


# ───────────────────────────────────── B1: i18n-Key in VIER Sprachen


def test_i18n_privat_option_synchron_in_alle_vier_sprachen():
    for sprache in ("de", "fr", "en", "de-ch"):
        daten = json.loads(
            (WEB_DIR / "i18n" / f"{sprache}.json").read_text(encoding="utf-8"))
        assert isinstance(daten["privat"].get("option"), str) \
            and daten["privat"]["option"], (
            f"privat.option fehlt/leer in {sprache}.json")
        # Kein hardcoded-DE-Literal im Template:
        template = _lies(TPL_DIR / "viewer.html")
        zeile = [
            z for z in template.splitlines() if 'value="privat"' in z
        ]
        assert len(zeile) == 1
        assert "<option" in zeile[0] and "</option>" in zeile[0], (
            "Privat-Option trägt ein Template-Literal statt i18n-Bootstrap")
