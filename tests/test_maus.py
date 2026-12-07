"""Maus-Bedienung (TB-27b, Spec W0.9): Doppelklick-Favorit + Rad-Blättern.

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) Doppelklick auf der MITTELZELLE (#bild-aktuell) schaltet den Favorit
    um — über die BESTEHENDE Favorit-Aktion (TB-6, change-Handler der
    Checkbox #md-favorit) wiederverwendet; KEIN duplizierter /favorite-POST.
(2) Doppelklick-Echos während einer Ziehbewegung werden über den
    vorhandenen Bewegungs-Threshold (gestures.js 'verschmuepunkt', im
    Viewer als PDMOVE gebunden) ignoriert; die Nachbarzellen behalten
    ihre bestehende Klick-Semantik (Springen, kein Favorit).
(3) Rad: deltaY unter-/überschreitet die Detent-Schwelle WINDELTA →
    blaettere(+1/-1); Throttle (RAD_BREMSE_MS) bewirkt EIN Bildwechsel
    pro Detent, nicht pro Momentum-Ereignisbatch.
(4) Rad-Interlock: Bei offener Zone (Einstellungen ODER Metadaten — deren
    .zoneninhalt ist selbst scrollbar, CSS-Regel) und vor Anmeldung
    (body.vor-anmeldung) wird das Rad ignoriert.
(5) Rechtsklick: keine Belegung, Kontextmenü bleibt (kein preventDefault,
    keine neue Globale — Verhalten stabil wie bestehend).

Strategie: strukturelle Behauptungen am ausgelieferten viewer.js nach dem
bewährten test_web_ui.py-Muster — property-verankerte Regex über große
Ankerfenster (>800 Zeichen), keine brüchigen Fragment-Greps. Synthetisches
dblclick/Wheel-Feuern im echten Browser bleibt der manuelle Prototyp-Check
des Parents (wie bei TB-8-Gesten).
"""

import re
import pathlib

WEB_STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"

#: großzügiges Ankerfenster (property-anchor slices, Muster test_web_ui.py)
MAUS_TESTFENSTER = 900


def lies_viewer_js() -> str:
    return (WEB_STATIC / "js" / "viewer.js").read_text(encoding="utf-8")


def maus_abschnitt(js: str) -> str:
    """Der gesamte, klar gesonderte TB-27b-Abschnitt in viewer.js —
    deterministisch geschnitten vom Abschnittskopf bis zum anschließenden
    Resilienz-Block (kein Char-Window-Raten)."""
    anfang = js.find("TB-27b: Maus-Bedienung")
    assert anfang != -1, "Eigener TB-27b-Maus-Abschnitt fehlt im viewer.js"
    rest = js[anfang:]
    ende = rest.find("Resilienz:")
    assert ende != -1, "Abschnittsende (Resilienz-Block) nicht gefunden"
    return rest[:ende]


# ───────────────────────────── Seam (1): Doppelklick-Favorit ────────────────


def test_doppelklick_mittelzelle_schaltet_favorit():
    """Akzeptanz: dblclick dispatch auf der Mittelzell → Favorit-Toggle
    wird ausgelöst — und zwar über die TB-6-Aktion (Checkbox #md-favorit,
    deren change-Handler den /favorite-POST trägt), NIE als Duplikat."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)

    # Registrierung genau an der Mittelezelle (property-verankert, benannter
    # Handler); die Aktion selbst ist nachweislich im Handler verdrahtet:
    registrierung = re.search(
        r'ELEMENT\["bild-aktuell"\]\.addEventListener\(\s*"dblclick",\s*'
        r'(\w+)\s*\)', abschnitt)
    assert registrierung, (
        "Doppelklick-Lauescher hängt nicht an #bild-aktuell (Mittelzelle)")
    handler_name = registrierung.group(1)
    handler_körper = re.search(
        r"function %s[\s\S]{0,%d}" % (handler_name, MAUS_TESTFENSTER), abschnitt)
    assert handler_körper and "schalteFavorit" in handler_körper.group(0), (
        "dblclick auf der Mittelzelle löst die Favorit-Aktion nicht aus")
    assert 'ELEMENT["md-favorit"]' in abschnitt, (
        "Toggle greift nicht auf die bestehende TB-6-Favorit-Checkbox zu")
    favorit_route_post = re.search(r"/api/images/.*favorite", abschnitt)
    assert not favorit_route_post, (
        "TB-27b dupliziert den Favorit-REST-Aufruf statt den TB-6-Handler "
        "wiederzuverwenden (locate & call, NIE duplicate)")
    nutzung = re.findall(r"\bschalteFavorit\b", js)
    assert len(nutzung) >= 2, (
        "schalteFavorit existiert, wird aber nicht aus dem dblclick-Pfad bemüht")


def test_favorit_toggle_delegiert_an_tb6_change_handler():
    """Die Schalt-Aktion flippt die Checkbox und FEUERT deren change-Event —
    der bestehende TB-6-Handler (Optimistic-Update, Rollback bei Fehler)
    bleibt die einzige Logikquelle für den Favorit-Zustand."""
    js = lies_viewer_js()
    aktion = re.search(
        r"function schalteFavorit[\s\S]{0,%d}" % MAUS_TESTFENSTER, js)
    assert aktion, "Benannte Toggle-Aktion schalteFavorit() fehlt"
    körper = aktion.group(0)
    assert "checked = !" in körper, "Checkbox wird nicht umgeflippt"
    assert 'dispatchEvent(new Event("change"))' in körper, (
        "Toggle feuert nicht das change-Event der TB-6-Checkbox — "
        "der bestehende Handler würde nie laufen (schleichende Duplikat-Falle)")
    # Kein Item → kein Blind-Toggle der Checkbox:
    assert "aktuellerTreffer" in körper, (
        "schalteFavorit toggleblind ohne aktuellen Treffer (Leerzustand)")
    # Der originäre TB-6-Handler bleibt unangetastet:
    tb6 = js.split('ELEMENT["md-favorit"].addEventListener("change"')[1][
        :MAUS_TESTFENSTER]
    assert "/favorite" in tb6, (
        "Bestehender TB-6-Favorit-Handler (POST /favorite) wurde entfernt")


# ─────────────────────── Seam (2): Drag-Echo + Nachbarn ─────────────────────


def test_doppelklick_burst_waehrend_drag_ignoriert():
    """Zustandsinterlock: Ein Doppelklick-Echos-Burst, der aus einer
    Ziehbewegung stammt, togglet NICHT — geprüft über die PORTIERTE
    Bewegungsschwelle (PDMOVE, Quellwert gestures.js 'verschmuepunkt',
    derselbe Mechanismus wie bei der Wischerkennung)."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)
    handler = re.search(r"function beiDoppelklick[\s\S]{0,%d}" % MAUS_TESTFENSTER,
                        abschnitt) or re.search(
        r'ELEMENT\["bild-aktuell"\]\.addEventListener\(\s*"dblclick"'
        r"[\s\S]{0,%d}" % MAUS_TESTFENSTER, abschnitt)
    assert handler, "Doppelklick-Handler fehlt"
    körper = handler.group(0)
    assert "PDMOVE" in körper, "Drag-Echo-Prüfung gegen PDMOVE-Schwelle fehlt"
    assert "ziehStrecke" in körper, (
        "Vergleich gegen die aufsummierte Pointerbewegung fehlt")
    # Die Schwelle ist an die BESTEHENDE Erkner-Konfiguration gekoppelt:
    schwelle = re.search(
        r"PDMOVE\s*=\s*window\.Gesten\.STANDARD_KONFIGURATION\.(\w+)", js)
    assert schwelle and schwelle.group(1) == "verschmuepunkt", (
        "PDMOVE ist nicht an gestures.js-Threshold gekoppelt (eigene Zahl "
        "statt existing check — driftet bei Feinjustierung auseinander)")
    # Bewegungs-Spur wird mit down/move/up auf der Mittelezelle verfolgt:
    for art in ("pointerdown", "pointermove"):
        assert f'addEventListener("{art}"' in abschnitt, (
            f"{art}-Verfolgung für die Ziehstrecke fehlt")
    assert "Math.hypot" in abschnitt, (
        "Bewegungsstrecke wird nicht über die Zeigerpositionen aufsummiert")


def test_doppelklick_nachbarzellen_springen_nicht_favoriten():
    """Akzeptanz: dblclick auf NACHBARZELLEN triggert KEINEN Favorit — die
    Nachbarn behalten ihre bestehende Klick-Semantik (Springen). Nur die
    Mittelzelle trägt den dblclick-Lauescher (abgesehen vom alt-eingerichteten
    Datum-Doppelklick in der Metadatenzone)."""
    js = lies_viewer_js()
    # Bestehende Spring-Semantik unverändert:
    assert re.search(
        r'ELEMENT\["bild-links"\]\.addEventListener\("click"[^;]*blaettere\(-1\)', js
    ), "Linke Nachbarzelle springt nicht mehr (bestehende Semantik angetastet)"
    assert re.search(
        r'ELEMENT\["bild-rechts"\]\.addEventListener\("click"[^;]*blaettere\(1\)', js
    ), "Rechte Nachbarzelle springt nicht mehr (bestehende Semantik angetastet)"
    # Und kein Favorit im Spring-Pfad:
    nachbarn = js.split("Nachbarn sind auch anklickbar")[1].split(
        "TB-27b: Maus-Bedienung")[0]
    assert "schalteFavorit" not in nachbarn, (
        "Nachbar-Klickpfad berührt die Favorit-Aktion")
    # Der einzige NEUE dblclick-Lauescher sitzt an der Mittelzelle:
    abschnitt = maus_abschnitt(js)
    dblclicks = re.findall(r'addEventListener\(\s*"dblclick"', abschnitt)
    assert len(dblclicks) == 1, (
        "Maus-Abschnitt hängt mehr als einen dblclick-Lauescher ein "
        "(Nachbarn dürften keinen Favorit-Doppelklick bekommen)")


# ───────────────────────── Seam (3): Rad-Blättern ───────────────────────────


def test_wheel_blaettert_richtung_gemaeß_delta():
    """wheel-down (deltaY > Schwelle) → nächstes Bild; wheel-up → vorheriges.
    Die Detent-Schwelle heißt WINDELTA (test-adjustabel, benannte Konstante),
    nicht Magiezahl im Handler."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)
    konstante = re.search(r"const\s+WINDELTA\s*=\s*(\d+)", abschnitt)
    assert konstante, "Benannte Detent-Schwelle WINDELTA fehlt"
    assert 1 <= int(konstante.group(1)) <= 200, (
        "WINDELTA außerhalb eines sinvollen Pixelbereichs")

    handler = re.search(r"function beiMausrad[\s\S]{0,%d}" % (MAUS_TESTFENSTER * 2),
                        abschnitt)
    assert handler, "Rad-Handler beiMausrad fehlt"
    körper = handler.group(0)
    assert "ereignis.deltaY" in körper, "Handler liest das deltaY nicht aus"
    assert "WINDELTA" in körper, "Delta wird nicht gegen WINDELTA gerastet"
    # Richtung: positives deltaY (runter) = vorwärts, negatives = zurück:
    richtung = re.search(r"blaettere\(\s*\S+\s*>?\s*0\s*\?\s*(-?1)\s*:\s*(-?1)",
                         körper)
    assert richtung, "Richtungsabbildung auf blaettere(±1) fehlt"
    assert richtung.group(1) == "1" and richtung.group(2) == "-1", (
        "wheel-down muss zum NÄCHSTEN Bild blättern (+1), wheel-up zum "
        "vorigen (-1)")
    assert 'document.addEventListener("wheel"' in abschnitt, (
        "Rad-Handler ist gar nicht ans Dokument angebunden")


def test_wheel_throttle_ein_wechsel_pro_rasterung():
    """THROTTLED: Zwei rapide Rad-Ereignisse (Momentum-Batch) → nur EIN
    Bildwechsel. Akkumulator rastet pro Detent, danach bremsen
    RAD_BREMSE_MS zwischen den Schaltungen; Rest-Akkumulator wird verworfen."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)
    bremse = re.search(r"const\s+RAD_BREMSE_MS\s*=\s*(\d+)", abschnitt)
    assert bremse, "Benannte Throttle-Bremse RAD_BREMSE_MS fehlt"
    assert int(bremse.group(1)) > 0, "Bremse von 0 ms throttlet gar nicht"

    handler = re.search(r"function beiMausrad[\s\S]{0,%d}" % (MAUS_TESTFENSTER * 2),
                        abschnitt)
    assert handler, "Rad-Handler beiMausrad fehlt"
    körper = handler.group(0)
    assert "performance.now()" in körper, "Bremse misst nicht die Zeit"
    assert re.search(r"jetzt\s*-\s*radLetztFeuer\s*<\s*RAD_BREMSE_MS", körper), (
        "Zeitbremse wird im Handler nicht geprüft (Momentum-Batch feuert "
        "mehrere Bildwechsel hintereinander)")
    assert re.search(r"radLetztFeuer\s*=", körper), (
        "Bremsschwelle wird nach dem Feuer nicht neu gesetzt")
    assert "radRasterung = 0" in körper, (
        "Akkumulator wird nicht zurückgesetzt (Rest-Delta feuert verzögert nach)")


def test_wheel_ignored_bei_offener_zone_oder_vor_anmeldung():
    """BINDEND: Rad wird IGNORIERT, wenn eine Zone offen ist (Einstellungen
    ODER Metadaten — deren .zoneninhalt scrollt selbst: Panel-Scroll hat
    Vorfahrt) und wenn body.vor-anmeldung (Anmeldescreen)."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)
    handler = re.search(r"function beiMausrad[\s\S]{0,%d}" % (MAUS_TESTFENSTER * 2),
                        abschnitt)
    assert handler, "Rad-Handler beiMausrad fehlt"
    körper = handler.group(0)
    for zustandsklasse in ("offen-einstellungen", "offen-metadaten",
                           "vor-anmeldung"):
        assert f'"{zustandsklasse}"' in körper, (
            f"Rad-Interlock fehlt für body.{zustandsklasse}")
    # Alle drei über denselben Mechanismus (Klassenliste) — property-anchored:
    prüfungen = re.findall(r'classList\.contains\("([\w-]+)"\)', körper)
    for zustandsklasse in ("offen-einstellungen", "offen-metadaten",
                           "vor-anmeldung"):
        assert zustandsklasse in prüfungen, (
            f"Interlock für {zustandsklasse} läuft nicht über classList.contains")
    # Panel-interne Scrollbarkeit ist dokumentiert (Spec-Lage):
    assert ".zoneninhalt" in abschnitt or "zoneninhalt" in js.split(
        "TB-27b: Maus-Bedienung")[0][-MAUS_TESTFENSTER:], (
        "Entscheidung 'Panel scroll hat Vorfahrt' ist nicht begründet/hinterlegt")


# ───────────────────────── Seam (5): Rechtsklick ruhig ──────────────────────


def test_rechtsklick_verhalten_stabil_ohne_neue_belegung():
    """Rechtsklick: NICHTS ändern — kein contextmenu-Lauescher, kein
    preventDefault-Grabbing im Maus-Abschnitt; Kontextmenü bleibt."""
    js = lies_viewer_js()
    abschnitt = maus_abschnitt(js)
    assert "contextmenu" not in abschnitt, (
        "TB-27b legt sich auf das Kontextmenü (keine Belegung im Ticket)")
    assert "preventDefault" not in abschnitt, (
        "Maus-Abschnitt greift in die Standard-Ereignisbehandlung ein "
        "(preventDefault) — Rad/Doppelklick brauchen das nicht")


def test_maus_abschnitt_klar_getrennt_von_der_tastatur_flaeche():
    """Merge-Hygiene (TB-27a parallel in viewer.js): Der gesamte
    TB-27b-Umfang liegt in EINEM gesonderten Abschnitt mit eigenem
    Funktionssatz — keine Streuverweise in keydown/Dispatcher-Regionen,
    das tastaturseitige Gegenstück bleibt konfliktfrei."""
    js = lies_viewer_js()
    anfang = js.find("TB-27b: Maus-Bedienung")
    ende = js.find("function zeigeLeerzustand", anfang)
    assert anfang != -1 and ende != -1, (
        "Maus-Abschnitt nicht lokalisierbar zwischen Gestenteil und Leerzustand")
    probe = js[anfang:ende]
    # Eigener Funktionssatz, nicht in bestehende Handler hineinfriemelt:
    for eigene in ("schalteFavorit", "beiDoppelklick", "beiMausrad"):
        assert f"function {eigene}" in probe, f"Eigene Funktion {eigene} fehlt"
    wheel_anbindung = js.count('addEventListener("wheel"')
    assert wheel_anbindung == 1, "Rad-Lauescher doppelt oder gar nicht angebunden"
