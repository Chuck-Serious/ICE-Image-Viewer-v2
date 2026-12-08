"""TB-11a (#42): reine Slideshow-Prädikate — JS-Logik-Test (TB-23d-MUSTER).

Die Entscheidungslogik der Diaschau lebt SUBPROZESS-TESTBAR in
app/static/js/slideshow-logik.js (reine Funktionen, KEIN DOM, KEINE
Timer — Hausmuster test_tb23d_exif_fehlerdialoge.NODE_SKRIPT: node
lädt die Datei, window.SlideshowLogik wird mit festen Zahlen gefüttert,
skip-if-node-missing).

Genagelt wird die BINDENDE Semantik von Ticket #42:

- sollLaufen: nie nach Stopp-Klick; offene Zone pausiert DAUERHAFT;
  jede Interaktion pausiert TEMPORÄR — Weiterlaufen erst nach 20 s
  Ruhe (PAUSE_MS = 20000); frischer Start (keine Interaktion) läuft.
- naechsterIndex: ENDLOSSCHLEIFE vorwärts — am Streifenende wieder
  vorn; Einzelbild-Lauf bleibt stehen; leerer Streifen ist harmlos.
- dauerMs: Select-Werte 3/5/10/30 Sekunden → Millisekunden; Müllwerte
  degradieren auf den Produktdefault 3 s.
"""

import json
import pathlib
import shutil
import subprocess

import pytest

APP_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app"
SLIDESHOW_LOGIK_JS = APP_ORDNER / "static" / "js" / "slideshow-logik.js"

NODE_SKRIPT = """
const fs = require("fs");
// Pfad wie im TB-23d-MUSTER: über die Argumentliste finden (-e verschiebt
// process.argv Indexe — nicht argv[2] blind glauben).
const logikPfad = process.argv.filter((a) => a.endsWith(".js")).pop();
if (!logikPfad) { console.error("Pfad zu slideshow-logik.js fehlt"); process.exit(1); }
global.window = {};
require(logikPfad);
const L = window.SlideshowLogik;
if (!L) { console.error("window.SlideshowLogik fehlt"); process.exit(1); }

const resultado = {};

// ── sollLaufen(letzteInteraktionMs, zoneOffen, gestoppt, jetztMs, pauseMs)
resultado.gestoppt = [
  L.sollLaufen(null, false, true, 1000, L.PAUSE_MS),
  L.sollLaufen(0, false, true, 99999, L.PAUSE_MS),
];
resultado.zoneOffenPausiertDauerhaft = [
  // frische Interaktion UND Stunden alte Interaktion: offen bleibt aus
  L.sollLaufen(900, true, false, 1000, L.PAUSE_MS),
  L.sollLaufen(0, true, false, 3.6e6, L.PAUSE_MS),
];
resultado.frischerStartLaeuft = L.sollLaufen(null, false, false, 1000, L.PAUSE_MS);
resultado.anteiligePauseSchweigt = L.sollLaufen(500, false, false, 5000, L.PAUSE_MS);
resultado.ruheNach20s = L.sollLaufen(0, false, false, 20000, L.PAUSE_MS);
resultado.pauseKurzPersonalisiert = [
  L.sollLaufen(0, false, false, 1499, 1500),
  L.sollLaufen(0, false, false, 1500, 1500),
];
resultado.standardPauseOhneArgument = L.sollLaufen(0, false, false, 20000);

// ── naechsterIndex(position, laenge): endloser Vorwärtsloop
resultado.loopUeberDasEnde = L.naechsterIndex(4, 5);
resultado.normalerSchritt = L.naechsterIndex(0, 5);
resultado.einzelbildBleibt = L.naechsterIndex(0, 1);
resultado.leererStreifenHarmlos = L.naechsterIndex(7, 0);
// Endlosrun: 12 Schritte über 5 Bilder landen wieder auf Position 2
let position = 0;
for (let i = 0; i < 12; i++) position = L.naechsterIndex(position, 5);
resultado.endlosRunZwoelfSchritte = position;

// ── dauerMs(wahl)
resultado.dauer = [
  L.dauerMs("3"), L.dauerMs("5"), L.dauerMs("10"), L.dauerMs("30"),
  L.dauerMs(""), L.dauerMs("xyz"), L.dauerMs("-2"), L.dauerMs(undefined),
];

// ── Konstante: bindende 20 s Ruhe
resultado.pauseMs = L.PAUSE_MS;

process.stdout.write(JSON.stringify(resultado));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_slideshow_logik_entscheidungen_am_modul():
    ergebnis = subprocess.run(
        ["node", "-e", NODE_SKRIPT, str(SLIDESHOW_LOGIK_JS)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ergebnis.returncode == 0, ergebnis.stderr
    daten = json.loads(ergebnis.stdout)

    # Stopp-Klick beendet ENDGÜLTIG (egal wie viel Ruhe seitdem).
    assert daten["gestoppt"] == [False, False]

    # OFFENE Zone pausiert DAUERHAFT bis Schliessen.
    assert daten["zoneOffenPausiertDauerhaft"] == [False, False]

    # Frischer Start (keine Interaktion verzeichnet) läuft.
    assert daten["frischerStartLaeuft"] is True

    # Interaktion vor 15 s (Pause 20 s): noch pausiert …
    assert daten["anteiligePauseSchweigt"] is False
    # … exakt 20 s Ruhe: wieder laufen.
    assert daten["ruheNach20s"] is True

    # Personalisierte Pausendauer (Runtime-Proof-Seam) — Grenze inklusive.
    assert daten["pauseKurzPersonalisiert"] == [False, True]

    # Ohne Argument greift die Standardruhe.
    assert daten["standardPauseOhneArgument"] is True

    # ENDLOSSCHLEIFE: über das Streifenende zurück nach vorn, kein Halt.
    assert daten["loopUeberDasEnde"] == 0
    assert daten["normalerSchritt"] == 1
    assert daten["einzelbildBleibt"] == 0
    assert daten["leererStreifenHarmlos"] == 0
    assert daten["endlosRunZwoelfSchritte"] == 2  # 12 mod 5

    # Dauer-Select: Sekunden → ms; Müll → Produktdefault 3000.
    assert daten["dauer"] == [
        3000, 5000, 10000, 30000,
        3000, 3000, 3000, 3000,
    ]

    # Bindende Pausenruhe: 20 000 ms.
    assert daten["pauseMs"] == 20000
