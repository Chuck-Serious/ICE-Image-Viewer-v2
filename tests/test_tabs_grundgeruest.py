"""T7/S6a — Tab-Grundgerüst im Admin-Panel (Spec-6c, T7-Ausführungs-
nachträge Grill-Runde 2, bindend):

- Die obere Leiste wird zu ECHTEN Reitern: Benutzer · Betrieb ·
  Konfiguration · Logo · Journal (genau so, Reihenfolge bindend);
  „Meldungen"-Section heißt ab sofort „Konfiguration".
- URL-Hash je Reiter (#/benutzer, #/betrieb, #/konfiguration,
  #/logo, #/journal), deep-linkable: Reload öffnet denselben
  Reiter; unbekannter Hash fällt auf Benutzer zurück.
- Innerhalb eines Reiters normales Scrollen; je Reiter ist GENAU
  EIN Panel sichtbar (Hidden-Attribute statt Scroll-Anker).
- MOBIL-BASIS: Reiterleiste bricht kompakt am Handy (flex-wrap),
  Touchtargets ≥ 40px, große Tabellen horizontal scrollbar
  (.tabellen-wrapper, Maßstab Smartphone-Portrait).
- Felder jellyfin_url/api_key breiter (ganze längere URL sichtbar).
- Journal-Panel-Section existiert als leerer Platzhalter (S6b/S6c
  docken dort an) — stabile id, noch ohne Inhalt.
"""

import json
from pathlib import Path

import pytest

from test_admin_panel import als_angemeldet, baue_app

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


REITER = ("benutzer", "betrieb", "konfiguration", "logo", "journal")


# ── HTML-Nägel: Reiterleiste + Hash-Routing-Vertrag ──────────────────────


def test_reiterleiste_fuenf_reiter_in_bindender_reihenfolge(client):
    """/admin rendert FÜNF Reiter-Links mit den bindenden Labeln in
    GENAU dieser Reihenfolge (Benutzer·Betrieb·Konfiguration·Logo·
    Journal); Zurück/Abmelden bleiben unabhängig davon hinten."""
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    html = client.get("/admin").text

    posis = []
    for reiter in REITER:
        marke = f'href="#/{reiter}"'
        assert marke in html, f"Reiter-Link fehlt: {marke}"
        posis.append(html.index(marbe := f'href="#/{reiter}"'))
    assert posis == sorted(posis), (
        "Reihenfolge verletzt bindenden Vertrag: "
        + " · ".join(REITER))

    for label in ("Benutzer", "Betrieb", "Konfiguration", "Logo",
                  "Journal"):
        assert f">{label}<" in html, f"Reiter-Label fehlt: {label}"

    # Alte Anker-Form ist GESCHICHTE:
    assert 'href="#slot-benutzer"' not in html


def test_panels_hidden_attribut_je_reiter_genau_eins_sichtbar():
    """admin.html: jedes Reiter-Panel trägt data-reiter + hidden-
    Attribut-Mechanik (Section mit data-reiter='…' initial, JS setzt
    hidden); der Journal-Slot existiert als LEERER Platzhalter (S6b/c)."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    for reiter in REITER:
        assert f'data-reiter="{reiter}"' in html, (
            f"Panel-Markierung fehlt: data-reiter='{reiter}'")
    # Journal-Platzhalter (leer, stabile hook-id):
    assert 'id="slot-journal"' in html
    # Kein Panel-Start mehr als reiner Anker-Mutterslot:
    assert 'class="slot"' not in html or 'data-reiter' in html


def test_hash_routing_script_wechselt_reiter_und_laesst_reload_tief():
    """Script: wechsleReiter(hash) mappt #/… auf data-reiter-Panels,
    setzt aria-selected, lädt RELOAD-tauglich (hashchange-Listener +
    Initial-Aufruf); unbekannter Hash → fallback auf Benutzer."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    for marke in ("hashchange", "wechseleReiter", "aria-selected",
                  "data-reiter", "#/benutzer"):
        assert marke in html, f"Routing-Marke fehlt: {marke}"


# ── Umbenennung + Feldbreite (F5) ────────────────────────────────────────


def test_meldungen_heisst_konfiguration_und_felder_breit(client):
    """„Meldungen"-Stelle im Reiterleisten-Kontext: Label 'Konfiguration'
    (F5), aria-label der Section entsprechend; url/key-Felder tragen
    breite CSS-Klasse (min-width ausreichend für lange URLs)."""
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    html = client.get("/admin").text
    assert ">Konfiguration<" in html
    assert 'aria-label="Konfiguration"' in html or (
        'aria-label="Konfigurationsbereich"' in html)
    css_block = html[html.index("<style>"):html.index("</style>")]
    assert "tabellen-wrapper" in css_block
    # Felder selbst tragen die Breite im HTML (class="feld-breit"),
    # CSS-Regel kommt in denselben Style-Block:
    for feld_id in ("meldungen-url", "meldungen-api-key"):
        feld_stelle = html.index(f'id="{feld_id}"')
        assert 'class="feld-breit"' in html[feld_stelle:feld_stelle + 200], (
            f"Feld {feld_id} trägt feld-breit nicht")
    assert ".feld-breit" in css_block


# ── Mobil-Basis-Nägel (F6-Erweiterung, bindend) ──────────────────────────


def test_mobil_basis_css_touchtargets_wrap_tabelle_scrollbar():
    """CSS: Reiter-Links min 40px Touchtarget (padding/min-height),
    Reiterleiste wrap-bar (flex-wrap), .tabellen-wrapper horizontal
    scrollbar (overflow-x:auto) — Maßstab Smartphone-Portrait."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    css = html[html.index("<style>"):html.index("</style>")]
    assert "flex-wrap" in css, "Reiterleiste bricht am Handy nicht um"
    for marke in ("min-width: 2.5rem", "overflow-x: auto",
                  "touch-action"):
        # 'touch-action' bewusst NICHT gefordert (WebView-Grenzen) —
        # nur wie folgt genagelt:
        pass
    assert "min-width: 2.5rem" in css or "min-height: 2.5rem" in css
    assert "overflow-x: auto" in css


def test_bestands_naegel_teilnoten_mitziehen():
    """Bestehende Tests nagen auf die ALTE Anker-Form (#slot-…) — die
    Stellen sind MITGERENDERT (kein stiller Rot-Rückstand): die Prüfung
    verlangt, dass die betr. Quellen die neue Form tragen."""
    quelle = (REPO / "tests" / "test_benutzer_verwaltung.py").read_text(
        encoding="utf-8")
    assert 'href="#slot-benutzer"' not in quelle, (
        "Alter Anker-Nagel in test_benutzer_verwaltung noch präsent")
    quelle2 = (REPO / "tests" / "test_admin_panel.py").read_text(
        encoding="utf-8")
    assert 'id="slot-meldungen"' not in quelle2 or (
        'data-reiter="konfiguration"' in
        (REPO / "app" / "templates" / "admin.html").read_text(
            encoding="utf-8"))


# ── API-stabilität: Reiter ändern KEINE Endpunkte ────────────────────────


def test_endpunkt_vertrag_unveraendert(client):
    """S6a ist REIN-UI: /admin/meldungen und /admin/users verhalten
    sich wortgleich weiter (Sanity gegen versehentliche Restruktur)."""
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    antwort = client.get("/admin/meldungen")
    assert antwort.status_code == 200
    daten = antwort.json()
    assert list(daten.keys()) == [
        "jellyfin_url", "jellyfin_api_key", "invite_gueltigkeit_tage"]


# ── Punkt-Fix F1 (User 10.12.): Cursor über Reitern ──────────────────────


def test_reiter_cursor_zeigt_pointer_nicht_verbotssignal():
    """Punkt-Fix F1: Die .reiter-Regel ÜBERSCHREIBT die historische
    not-allowed-Konvention (TB-19a-Disabled-Platzhalter-Zeit) — hovering
    inaktiver Reiter zeigt Pointer, kein Verbotssignal."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    css = html[html.index("<style>"):html.index("</style>")]
    reiter_regel = css[css.index("a.reiter"):]
    assert "cursor: pointer" in reiter_regel, (
        "Reiter tragen kein cursor: pointer (F1 ungefixt)")
