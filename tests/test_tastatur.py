"""TB-27a (#32): Tastatur-Bedienung Home/End/f/i/e — Belegplan + Interlocks.

Wellen-Spec docs/reviews/2026-12-07-wave-spec-adminpanel-i18n.md W0.9,
Issue #32 (via REST, Grilling-finaler Belegplan):

- Home  → erstes Bild (schon am ersten: Wrap-Hinweis TEXTE.wrap_am_anfang)
- End   → letztes Bild (symmetrisch; schon am letzten: TEXTE.wrap_am_ende)
- f     → Favorit-Toggle auf AKTUELLEM Bild (bestehende TB-6-Logik
          wiederverwendet — GENAU EIN Ort der Favorit-Logik, nie dupliziert)
- i     → Metadaten-Zone toggle (Panel-Exklusivität via oeffneZone, ADR-0005)
- e     → Einstellungs-Zone toggle (symmetrisch)
- Esc   → bestehendes Verhalten (nur genagelt, keine Neuimplementierung)

Bindeid-Interlocks (als Negativtests):
(1) Fokus in INPUT/TEXTAREA/SELECT → KEINE globalen Kurzbefehle
    (bestehendes Enter-Interlock-Muster, Review 2026-12-07, verallgemeinert)
(2) body.vor-anmeldung → KEINE Shortcuts
(3) ctrl/meta/alt → Weiterreichen an Browser/OS (keine geklauten
    Browser-Shortcuts); Buchstabentasten case-insensitive (f == F)
(4) Favorit-Toggle wirkt bei offener Metadaten-Zone (kein Konflikt),
    nimmt aber NICHT entgegen während der Bildwechsel-Animation
    (bestehender rutsch-rein-State).

Strategie: property-verankerte String-Asserts nach test_web_ui.py-Muster
(synthetischer Dispatch braucht jsdom und läuft hier nicht); Ankerfenster
grosszügig (>=800 Zeichen), damit die Behauptungen an echten
Programmeigenschaften statt an Fragmente kleben.
"""

import pathlib
import re as _re

WEB_STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"
VIEWER_JS = WEB_STATIC / "js" / "viewer.js"

#: Grosszügiges Ankerfenster (Hausmuster TB-17-Tests: >800 Zeichen)
TASTATUR_FENSTER = 1000


def _js() -> str:
    return VIEWER_JS.read_text(encoding="utf-8")


def _keydown_block(js: str) -> str:
    """Der komplette keydown-Globalhandler (genau einmal vorhanden)."""
    teile = js.split('document.addEventListener("keydown"')
    assert len(teile) == 2, (
        f"keydown-Globalhandler fehlt oder existiert mehrfach "
        f"({len(teile) - 1} Fundstellen)")
    ende = teile[1].find("(async function boot")
    koerper = teile[1] if ende == -1 else teile[1][:ende]
    assert len(koerper) >= TASTATUR_FENSTER, "keydown-Block unerwartet klein"
    return koerper


# ══════════════════ Belegplan: je Key ein Verhaltenstest ══════════════════


def test_home_springt_zum_ersten_bild():
    """Home springt zum ERSTEN Bild der aktuellen Ansicht (Index 0) — über
    dieselben Vorkehrungen wie beim Blättern: offene Einstellungen werden
    committend geschlossen, Lazy-Paging via sicherstelleVorblick,
    Darstellung via darstelleStreifen."""
    js = _js()
    assert 'case "home":' in js, "Home-Taste ist nicht belegt"
    sprung_match = _re.search(
        r"function springeZumRand[\s\S]{0,%d}" % (TASTATUR_FENSTER * 2), js)
    assert sprung_match, "Sprunghelfer springeZumRand() fehlt (Home/End)"
    sprung = sprung_match.group(0)
    assert "_raender" not in sprung and '= "start"' in sprung, (
        "Start-Rand wird nicht adressiert (Home-Landung unbestimmt)")
    assert "? 0 :" in sprung, "Home-Landung ist nicht am Index 0 verankert"
    assert "zustand.index =" in sprung, "Sprung setzt den Streifen-Index nicht"
    # Parität zum Blättern: Bildwechsel schliesst Einstellungen (Commit):
    assert 'schliesseZone("einstellungen")' in sprung, (
        "Sprung zum ersten Bild committet offene Einstellungen nicht "
        "(blaettere-Parität verletzt)")
    # Lazy-Paging + Darstellung wie beim Blättern:
    assert "sicherstelleVorblick" in sprung and "darstelleStreifen" in sprung, (
        "Sprunghelfer umgeht Vorblick/Darstellung (klebriges leeres Ende)")


def test_home_schon_am_ersten_zeigt_wrap_hinweis():
    """Schon am ersten Bild: Home läuft nicht (still) ins Leere, sondern
    zeigt den gebundenen Wrap-Hinweis TEXTE.wrap_am_anfang."""
    js = _js()
    sprung = js.split("function springeZumRand")[1][:TASTATUR_FENSTER * 2]
    assert "wrapIndex(zustand.index" in sprung, (
        "Jetzigposition wird nicht normalisiert (Wrap-Awareness fehlt)")
    bereits_dort = _re.search(
        r"if\s*\(\s*jetzigPosition\s*===\s*zielPosition\s*\)", sprung)
    assert bereits_dort, (
        "Schon-am-Rand-Fall wird nicht als Positions-Gleichheit erkannt")
    danach = sprung[bereits_dort.end():]
    assert "zeigeToast(" in danach[:400], (
        "Bereits-am-Rand-Zweig zeigt keinen Hinweis (stiller Tastendruck)")
    # Gebundener Hinweistext: Home ⟶ wrap_am_anfang (Belegplan, bindeid):
    home_fall = js.split('case "home":')[1][:TASTATUR_FENSTER]
    assert "TEXTE.wrap_am_anfang" in home_fall, (
        "Home am ersten Bild nutzt nicht den vorgeschriebenen "
        "TEXTE.wrap_am_anfang-Hinweis")


def test_end_symmetrisch_zum_letzten_bild():
    """End springt symmetrisch zum LETZTEN Bild (Index Länge−1); schon am
    letzten: Hinweis-Parität über TEXTE.wrap_am_ende (Spiegel zu Home)."""
    js = _js()
    assert 'case "end":' in js, "End-Taste ist nicht belegt"
    sprung = js.split("function springeZumRand")[1][:TASTATUR_FENSTER * 2]
    assert "laenge - 1" in sprung, "Ende-Landung ist nicht am letzten Bild"
    end_fall = js.split('case "end":')[1][:TASTATUR_FENSTER]
    assert "TEXTE.wrap_am_ende" in end_fall, (
        "End am letzten Bild fehlt der symmetrische Hinweis (Spiegel zu Home)")
    # Rückwärtssprünge animieren in Springrichtung (wie beim Blättern):
    assert '"rueckwaerts"' in sprung, (
        "Sprung animiert nicht in Springrichtung")


def test_favorit_toggle_ueber_bestehende_tb6_aktion():
    """f = Favorit-Toggle auf dem AKTUELLEN Bild — durch die BESTEHENDE
    TB-6-Favorit-Aktion (Checkbox-Handler), NIEMALS dupliziert: genau EIN
    Ort postet /favorite; die Tastatur fährt denselben Codepfad über die
    Checkbox (optimistisches UI wie bei der Maus)."""
    js = _js()
    # Genau EIN Favorit-POST im gesamten Viewer (kein Duplikat):
    poststellen = _re.findall(r"\)}/favorite`", js)
    assert len(poststellen) == 1, (
        f"Favorit-Logik dupliert: {len(poststellen)} POST-Stellen statt 1")
    # Bestehende Checkbox-Logik steckt in EINER benannten Funktion:
    assert "async function schalteFavorit(" in js, (
        "Favorit-Logik ist nicht in eine wiederverwendbare Funktion gezogen")
    assert ('ELEMENT["md-favorit"].addEventListener("change", schalteFavorit)'
            in js), "Checkbox bedient nicht mehr DIE gemeinsame Favorit-Funktion"
    # Tastatur fährt denselben Codepfad (nie zweite Implementierung):
    f_fall = js.split('case "f":')[1][:TASTATUR_FENSTER]
    assert "schalteFavoritPerTastatur()" in f_fall, (
        "Tastatur-f ruft die gemeinsame Favorit-Funktion nicht")
    bruecke = js.split("function schalteFavoritPerTastatur")[1][:TASTATUR_FENSTER]
    assert "md-favorit" in bruecke and "schalteFavorit()" in bruecke, (
        "Tastatur-Brücke umgeht die Checkbox-Semantik (Doppel-Buchhaltung)")
    # Toggle wirkt aufs AKTUELLE Bild (aktuellerTreffer), nicht auf einen Index:
    gemeinsam = js.split("async function schalteFavorit(")[1][:TASTATUR_FENSTER]
    assert "aktuellerTreffer()" in gemeinsam, (
        "Favorit-Toggle wirkt nicht auf das AKTUELLE Bild")


def test_i_toggle_metadaten_zone_mit_panel_exklusivitaet():
    """i toggle die Metadaten-Zone — gleiches Verhalten wie der
    Metadaten-Greifer; Panel-Exklusivität (Öffnen schliesst die
    Einstellungszone vorher, ADR-0005/User-Entscheid 2026-12-07) läuft
    weiter über oeffneZone(), nicht über neue Parallellogik."""
    js = _js()
    i_fall = js.split('case "i":')[1][:TASTATUR_FENSTER]
    assert 'offen-metadaten' in i_fall and 'schliesseZone("metadaten")' in i_fall, (
        "i schliesst eine offene Metadaten-Zone nicht")
    assert 'oeffneZone("metadaten")' in i_fall, (
        "i öffnet die Metadaten-Zone nicht über die bestehende Naht")
    vor_oeffnen = i_fall.split("oeffneZone")[0]
    assert "offen-einstellungen" not in vor_oeffnen, (
        "i baut EIGENE Exklusivitätslogik (Parallellogik statt oeffneZone)")
    # Exklusivität verbleibt zentral in oeffneZone (Gegenzone wird geschlossen):
    oz = js.split("function oeffneZone")[1].split("async function schliesseZone")[0]
    assert "schliesseZone(" in oz, "oeffneZone verliert die Panel-Exklusivität"


def test_e_toggle_einstellungen_symmetrisch():
    """e toggle die Einstellungs-Zone (Spiegel zu i): offene Zone schliessen,
    geschlossene über oeffneZone() öffnen — kein Parallel-Setup."""
    js = _js()
    e_fall = js.split('case "e":')[1][:TASTATUR_FENSTER]
    assert 'offen-einstellungen' in e_fall, (
        "e prüft den Öffnungszustand der Einstellungen nicht")
    assert 'schliesseZone("einstellungen")' in e_fall, "e schliesst nicht"
    assert 'oeffneZone("einstellungen")' in e_fall, (
        "e öffnet nicht über die bestehende Naht")


def test_buchstaben_case_insensitiv():
    """f/F, i/I, e/E schalten identisch (case-insensitiver Belegplan) —
    über EINE Normalisierung der Ein-Zeichen-Tasten vor dem Schalter."""
    js = _js()
    handler = _keydown_block(js)
    assert "toLowerCase()" in handler, (
        "Ein-Zeichen-Tasten werden nicht normalisiert (case-sensitiv)")
    # Kleinbuchstaben-Fälle im Schalter; Grossvarianten laufen über die
    # Normalisierung (keine halben Doppelbelegungen):
    for buchstabe in ("f", "i", "e"):
        assert _re.search(r'case "%s":' % buchstabe, handler), (
            f"Buchstabenfall '{buchstabe}' fehlt im Schalter")
    geschwister = _re.findall(r'case "[FIE]":', handler)
    assert not geschwister, (
        f"Grossbuchstaben doppelt belegt statt normalisiert ({geschwister})")


def test_esc_verhalten_bleibt_genagelt():
    """Esc (bestehendes Verhalten, keine Neuimplementierung): schliesst eine
    offene Zone — Einstellungen zuerst, sonst Metadaten. Nur genagelt."""
    js = _js()
    handler = _keydown_block(js)
    esc = handler.split('"Escape"')[1][:TASTATUR_FENSTER]
    assert 'schliesseZone("einstellungen")' in esc, (
        "Esc schliesst offene Einstellungen nicht mehr (Verhalten geändert?)")
    assert 'schliesseZone("metadaten")' in esc, (
        "Esc schliesst offene Metadaten nicht mehr")
    assert 'case "escape":' not in handler, (
        "Esc wurde parallel neu implementiert (bestehendes Verhalten genügt)")


# ══════════════════════ Interlocks (Negativ-Evidenz) ══════════════════════


def test_interlock_fokus_in_eingabefeldern_blockiert_alle_shortcuts():
    """(1) Fokus in INPUT/TEXTAREA/SELECT → KEINE globalen Kurzbefehle:
    der Eingabefeld-Guard steht im Handler VOR jedem Dispatch (Pfeile,
    Home/End, Buchstaben, Enter) — das verallgemeinerte Enter-Interlock
    (Review 2026-12-07)."""
    js = _js()
    handler = _keydown_block(js)
    guard = handler.find("if (imEingabefeld)")
    assert guard != -1, "Eingabefeld-Guard fehlt im keydown-Handler"
    kopf = handler[max(0, guard - 300):guard]
    for tag in ("INPUT", "TEXTAREA", "SELECT"):
        assert tag in kopf or tag in handler[guard:guard + 200], (
            f"Eingabefeld-Guard kennt {tag} nicht")
    for anker in ('case "arrowright"', 'case "home"', 'case "f"',
                  'case "i"', 'case "e"', 'case "Enter"'):
        stelle = handler.find(anker)
        assert stelle != -1, f"Dispatch-Anker {anker} fehlt"
        assert stelle > guard, (
            f"Dispatch {anker} liegt VOR dem Eingabefeld-Guard "
            "(Shortcuts feuern aus Eingabefeldern heraus)")


def test_interlock_vor_anmeldung_blockiert_shortcuts():
    """(2) Auf dem Anmeldescreen (body.vor-anmeldung) feuert kein Shortcut:
    der Guard kehrt ab, bevor irgendein Dispatch läuft."""
    js = _js()
    handler = _keydown_block(js)
    stelle = handler.find('contains("vor-anmeldung")')
    assert stelle != -1, "Anmelde-Guard (body.vor-anmeldung) fehlt"
    assert "return" in handler[stelle:stelle + 200], (
        "Anmelde-Guard kehrt nicht ab (Shortcuts laufen auf dem Login-Screen)")
    for anker in ('case "arrowright"', 'case "home"', 'case "f"'):
        pos = handler.find(anker)
        assert pos != -1 and pos > stelle, (
            f"Dispatch {anker} liegt vor dem Anmelde-Guard")


def test_interlock_modifier_werden_weitergereicht():
    """(3) ctrl/meta/alt + Taste = Browser-/OS-Kurzbefehl: der Viewer klaut
    nichts — bei gedrücktem Modifier kehrt der Handler ab, bevor irgendein
    Dispatch läuft (Shift bleibt bewusst erlaubt: case-insensitive Letters)."""
    js = _js()
    handler = _keydown_block(js)
    guard = handler.find("ereignis.ctrlKey")
    assert guard != -1, "Modifier-Guard (ctrl) fehlt"
    fenster = handler[guard:guard + 200]
    for mod in ("metaKey", "altKey"):
        assert mod in fenster, f"Modifier-Guard prüft {mod} nicht mit"
    assert "shiftKey" not in fenster, (
        "Shift wird fälschlich als blocker Modifier behandelt "
        "(case-insensitive Letters brechen)")
    for anker in ('case "home"', 'case "f"', 'case "e"'):
        pos = handler.find(anker)
        assert pos != -1 and pos > guard, (
            f"Dispatch {anker} liegt vor dem Modifier-Guard")


def test_favorit_wirkt_bei_offener_metadaten_zone():
    """(4a) Favorit-Toggle und offene Metadaten-Zone sind KEIN Konflikt:
    der f-Fall enthält keinerlei offen-metadaten-Ausschluss — die Zone darf
    offen bleiben, der Toggle wirkt aufs aktuelle Bild."""
    js = _js()
    f_fall = js.split('case "f":')[1][:TASTATUR_FENSTER]
    assert 'case "i":' in f_fall, "f-Fall-Fenster verfehlt (Anker versetzt)"
    f_kern = f_fall.split('case "i":')[0]
    assert "schalteFavoritPerTastatur()" in f_kern, "f-Fall beschädigt"
    assert "offen-metadaten" not in f_kern, (
        "Favorit-Toggle wird bei offener Metadaten-Zone ausgebremst "
        "(Interlock 4a verletzt — kein Konflikt vorgesehen)")


def test_favorit_nicht_waehrend_bildwechsel_animation():
    """(4b) Favorit-Toggle nimmt NICHT entgegen während der Bildwechsel-
    Animation (bestehender rutsch-rein-State) — sonst landet der Toggle
    auf dem schon weggeschobenen Bild. animationend schliesst das Fenster."""
    js = _js()
    assert "bildwechselAnimationLaeuft" in js, (
        "Animationsfenster-Zustand fehlt (bestehender rutsch-rein-State)")
    f_fall = js.split('case "f":')[1][:600]
    assert "!bildwechselAnimationLaeuft()" in f_fall, (
        "f feuert mitten in der Bildwechsel-Animation (Toggle aufs "
        "falsche Bild)")
    helfer = js.split("function bildwechselAnimationLaeuft")[1][:400]
    assert "rutsch-rein-links" in helfer and "rutsch-rein-rechts" in helfer, (
        "Animationsfenster hängt nicht am bestehenden Slide-State")
    # Fenster schliesst sich wieder (sonst Sackgasse nach dem ersten Slide):
    assert 'addEventListener("animationend"' in js, (
        "animationend-Räumer fehlt — das Fenster schlösse nie wieder")


# ══════════════════════════ keine i18n-Berührung ═══════════════════════════


def test_neue_texte_hardcoded_de_mit_todo_i18n():
    """Neue (Toast-)Texte bleiben hardcoded-DE und tragen den TODO(i18n)-
    Vermerk; TEXTE bleibt konsistent (jeder referenzierte Key gepflegt —
    Hausregel aus TB-17)."""
    js = _js()
    texte = js.split("const TEXTE = Object.freeze({")[1].split("});")[0]
    if "favorit_an:" in texte or "favorit_aus:" in texte:
        assert "TODO(i18n)" in texte, (
            "Neue favorit_*-Texte ohne TODO(i18n)-Vermerk (Wellen-Spec W0.9)")
        naehe_index = texte.find("favorit_an:")
        naehe = texte[max(0, naehe_index - 200):naehe_index + 200]
        assert "TODO(i18n)" in naehe, (
            "TODO(i18n)-Vermerk schwebt fernab der neuen favorit_*-Keys")
        assert "Favorit markiert" in texte and "Favorit entfernt" in texte, (
            "favorit_*-Texte nicht deutsch")
    # TEXTE-Konsistenz (wie test_web_ui.test_quersicht_extra_toast_...):
    definiert = set(_re.findall(r"^\s*(\w+)\s*:", texte, _re.M))
    referenziert = set(_re.findall(r"TEXTE\.(\w+)", js))
    fehlen = referenziert - definiert
    assert not fehlen, (
        f"Referenzierte TEXTE-Keys ohne Definition: {sorted(fehlen)}")
