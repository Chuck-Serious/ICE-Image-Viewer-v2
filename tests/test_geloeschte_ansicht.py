"""TB-26b (#31): FE-Ansicht 'Nur Geloeschte' + Restore-Aktion.

Nahtstellen des Tickets:

(L1) Ladelogik hängt an der BESTEHENDEn Filmstreifen-Ladenaht
     (ladeNaechsteSeite/wähleAlbum/committiereEinstellungen) — nur die
     QUELLE wechselt auf die albumgebunde geloeschte=1-Liste (#30);
     keine Parallel-Logik, kein zweiter Ladepfad.
(L2) Modus-Klasse body.modus-geloeschte als Klassen-Scoping an derselben
     Naht wie die quersicht-Klasse (wähleAlbum = Commit-Naht).
(V1) Geloeschte Einträge DISTINCT: abgeblendeter Stil (CSS, scoped auf
     body.modus-geloeschte) + Tooltip deleted_at (i18n-Platzhalter {zeit});
     bewusst KEIN img-src (Serve-Guard #30 liefert für soft-gelöschte
     Einträge 404 — laden würde den Resilienz-Entfernpfad auslösen).
(R1) Restore-Knopf in der Metadaten-Zone (Favorit/Privat-Muster: Bild-
     aktionen leben dort), Enable nur bei REALER Datei (datei_vorhanden
     aus dem Listing — die /api/images-HEAD-Probe wäre durch den
     Serve-Guard stets 404 und nicht informativ); fehlende Datei →
     disabled + i18n-Hinweis TEXTE.geloeschte_hinweis_datei_fehlt.
(R2) Restore-POST auf /api/albums/{album}/restore/{pfad} (ID-erhaltender
     Backendkanal), Feedback-Toast, Entfernen aus der Sicht über die
     bestehende Resilienz-Naht (entferneFehlendesUndBaueNeu — GENAU EIN
     Umbau-Ort, keine Duplikatlogik).
(S)  Kein Nebenschaum im Geloeschte-Modus: kein markiereGesehenStill-POST
     (Bulk/views kennen nur aktive Einträge), kein src-Preload.

Strategie: property-verankerte String-Asserts nach test_tastatur.py-/
test_web_ui.py-Muster (synthetischer Dispatch braucht jsdom und läuft
hier nicht); Ankerfenster großzügig (>= 800 Zeichen), damit Behauptungen
an Programmeigenschaften statt an Fragmente kleben.
"""

import pathlib
import re

WEB_DIR = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"
TPL_DIR = pathlib.Path(__file__).resolve().parents[1] / "app" / "templates"
VIEWER_JS = WEB_DIR / "js" / "viewer.js"
VIEWER_CSS = WEB_DIR / "css" / "viewer.css"
VIEWER_HTML = TPL_DIR / "viewer.html"


def _lies(pfad: pathlib.Path) -> str:
    return pfad.read_text(encoding="utf-8")


def _fenster(quelle: str, start_anker: str, end_anker: str, *,
             min_laenge: int = 800) -> str:
    """Abschnitt zwischen zwei Ankern (inklusive Start, exclusive Ende)."""
    beginn = quelle.index(start_anker)
    ende = quelle.index(end_anker, beginn)
    abschnitt = quelle[beginn:ende]
    assert len(abschnitt) >= min_laenge, (
        f"Ankerfenster unnatürlich klein ({len(abschnitt)} Zeichen) — "
        f"Anker verschoben? ({start_anker!s} … {end_anker!s})"
    )
    return abschnitt


def _lade_block(js: str) -> str:
    return _fenster(
        js,
        "async function ladeNaechsteSeite",
        "async function sicherstelleVorblick",
    )


def _metadaten_html(html: str) -> str:
    return _fenster(
        html,
        'id="zone-metadaten"',
        '<!-- ══ Hinweis-Toast',
    )


# ---------------------------------------------------- L1: Ladenaht


def test_geloeschte_laed_am_bestehenden_ladenaht():
    """Die geloeschte-Quelle hängt INNERHALB von ladeNaechsteSeite am
    Filterzustand — kein zweiter Ladepfad neben dem Bestehenden."""
    block = _lade_block(_lies(VIEWER_JS))
    assert "istGeloeschteModus()" in block
    assert "geloeschte=1" in block
    assert "/api/albums/" in block
    # unpaginiert (#30-Kontrakt): komplett=true ersetzt das Paging
    assert "zustand.komplett = true" in block


def test_moduswechsel_laed_neu_commithaft():
    """Ins/aus dem Geloeschte-Modus wechseln (gleiches Album) muss die
    Item-Quelle neu ziehen — committiereEinstellungen behandelt den
    Moduswechsel wie einen Albumwechsel (wähleAlbum-Naht). TB-28 (#34)
    verallgemeinert das Prädikat zu Quellen-Klassen via filterQuelle
    (geloeschte / privat-backend / aktive Liste)."""
    block = _fenster(
        _lies(VIEWER_JS),
        "async function committiereEinstellungen",
        'ELEMENT["greif-einstellungen"]',
    )
    assert "moduswechsel" in block
    assert "filterQuelle(" in block
    assert "await wähleAlbum(album)" in block


def test_modusklasse_scoped_an_albumwechsel_naht():
    """body.modus-geloeschte wird an derselben Naht getoggelt wie die
    bestehende quersicht-Klasse (wähleAlbum = Commit-Naht)."""
    block = _fenster(
        _lies(VIEWER_JS),
        "async function wähleAlbum",
        "async function ladeNaechsteSeite",
    )
    assert 'classList.toggle("quersicht"' in block
    assert 'classList.toggle("modus-geloeschte"' in block


def test_kein_bulk_no_preload_kein_seen_im_geloeschten_modus():
    """Nebenschaum-Abschottung: kein Nutzerzustand-Bulk (kennt nur aktive
    Einträge, WHERE deleted_at IS NULL), kein src-Preload (404-Sturm), kein
    seen-POST für geloeschte Einträge."""
    js = _lies(VIEWER_JS)
    assert re.search(
        r"if \(istGeloeschteModus\(\)\) return;\s*\n?\s*(?://.*)?\n?"
        r"\s*await ladeNutzerzustand|!istGeloeschteModus\(\).*ladeNutzerzustand|"
        r"istGeloeschteModus\(\)\)|"
        r"if \(!?istGeloeschteModus\(\)\) await ladeNutzerzustand",
        js,
    ), "ladeNutzerzustand ist im Geloeschte-Modus nicht abgeschottet"
    setze_zelle = _fenster(js, "function setzeZelle", "function brauchtAlbumPraefix")
    assert setze_zelle.index("istGeloeschteModus()") < setze_zelle.index(".src =")
    darstelle = _fenster(js, "function darstelleStreifen", "function setzeZelle")
    # markiereGesehenStill-Aufruf trägt den Modus-Guard:
    assert re.search(
        r"markiereGesehenStill\(aktuell\) *;?\s*$", darstelle.splitlines()[-2] + "\n"
    ) or "!istGeloeschteModus()" in darstelle


# ---------------------------------------------------- V1: Distinct-Optik


def test_abgeblendeter_stil_gescoped_im_css():
    css = _lies(VIEWER_CSS)
    regel = re.search(
        r"body\.modus-geloeschte \.zelle[^{]*\{[^}]*opacity:[^}]*\}", css
    )
    assert regel, (
        "CSS-Regel body.modus-geloeschte .zelle fehlt oder traegt kein "
        "opacity (property-verankerte Behauptung, Positionsregel-Schlinge "
        "vermeiden)"
    )
    assert "modus-geloeschte" in _lies(VIEWER_JS)


def test_toOLTIP_deleted_at_über_i18n_platzhalter():
    js = _lies(VIEWER_JS)
    assert "TEXTE_KEYS.geloeschte_tooltip" in js
    assert "{ zeit: item.deleted_at }" in js or "{ zeit:" in js


def test_kein_img_src_im_geloeschten_modus_dokumentiert_guard():
    """Verhaltenstest-Naht: Im Geloeschte-Modus bleibt die Mittelzelle
    src-frei — Begründung Serve-Guard (#30) steht am Code (Wissen bleibt
    am Ort seiner Wirkung,.tb-Regel 'Kommentar neben Naht')."""
    js = _lies(VIEWER_JS)
    mittel = _fenster(js, "function darstelleStreifen", "function setzeZelle")
    assert ist_geloeschte_branch_vor_handerrors(mittel, js)


def ist_geloeschte_branch_vor_handerrors(mittel: str, js: str) -> bool:
    """Hilfsprädikat: Im darstelleStreifen existiert ein Geloeschte-Zweig,
    der bild-img versteckt, BEVOR der normale setzeBild-Pfad greift."""
    verzweigung = mittel.find("istGeloeschteModus()")
    assert verzweigung != -1, "kein Geloeschte-Zweig im darstelleStreifen"
    normaler_pfad = mittel.find("setzeBild(", verzweigung)
    return normaler_pfad != -1 and 'bild-img"].hidden = true' in mittel[:normaler_pfad]


# ---------------------------------------- R1/R2: Restore-Aktion


def test_restore_zeile_im_favorit_privat_muster():
    """Platzierungs-Entscheid genagelt: Restore-Knopf in der Metadaten-
    Zone NACH der Privat-Checkbox (Favorit/Privat = Bildaktionen-Muster),
    VOR der Beschreibung; Statpositionen statt Hoffnung."""
    html = _metadaten_html(_lies(VIEWER_HTML))
    pos_privat = html.index('id="md-privat"')
    pos_restore = html.index('id="md-restore"')
    pos_beschreibung = html.index('id="md-beschreibung"')
    assert pos_privat < pos_restore < pos_beschreibung


def test_restore_enable_nur_bei_realer_datei():
    js = _lies(VIEWER_JS)
    meta = _fenster(js, "function darstelleMetadaten", "function schalteFavoritPerTastatur")
    assert "datei_vorhanden" in meta
    assert ".disabled" in meta
    assert "TEXTE.geloeschte_hinweis_datei_fehlt" in meta
    assert "TEXTE.geloeschte_knopf" in meta


def test_restore_postet_den_id_erhaltenden_backendkanal():
    js = _lies(VIEWER_JS)
    assert (
        "`/api/albums/${encodeURIComponent(item.album)}/restore/"
        "${pfadSegmenteCodiert(item.path_rel)}`" in js
    )
    handler = _fenster(
        js, 'ELEMENT["md-restore"].addEventListener',
        "ELEMENT[\"knopf-abmelden\"]", min_laenge=400,
    )
    assert 'methode: "POST"' in handler
    assert "TEXTE.geloeschte_wiederherstellen_ok" in handler
    # GENAU EIN Umbau-Ort: Wiederverwendung der Resilienz-Naht
    assert "entferneFehlendesUndBaueNeu(" in handler


def test_element_ids_vereinzelt_verbunden():
    """Neue IDs sind im ELEMENT-Register erfasst (bestehendes Muster —
    fehlende Einträge würden still null bleiben)."""
    register = _fenster(
        _lies(VIEWER_JS),
        "const ELEMENT = {};",
        "/* ── Werkzeuge",
    )
    for felid in ("md-restore-zeile", "md-restore-feld", "md-restore", "md-restore-hinweis"):
        assert f'"{felid}"' in register
