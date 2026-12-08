/*
 * slideshow-logik.js – reine Entscheidungsfunktionen der Diaschau
 * (TB-11a, Ticket #42).
 *
 * KEIN DOM-Zugriff, KEINE Timer, KEINE Texte: Die Datei ist bewusst
 * node-ladbar (Hausmuster TB-23d-JS-Logik-Test in
 * tests/test_slideshow_logik.py) — viewer.js füttert die Prädikate mit
 * Live-Zahlen, der Test mit festen. ENTScheidungen des Tickets #42
 * leben hier an EINER Stelle:
 *
 * - Stopp-Klick beendet ENDGÜLTIG (gestoppt).
 * - OFFENE Zone (offen-einstellungen/offen-metadaten) pausiert
 *   DAUERHAFT bis zum Schliessen.
 * - Jede Interaktion pausiert TEMPORÄR: Weiterlaufen erst nach
 *   PAUSE_MS (bindend 20 s) RUHE.
 * - Takt: ENDLOSSCHLEIFE vorwärts — am Streifenende wieder vorn.
 */
(function () {
  "use strict";

  /* Interaktionspause: nach 20 s RUHE läuft die Schau weiter (bindend,
     Ticket #42); bewusst KEINE konfigurierbaren Feinschalter in der
     Erstfassung (Wellen-Entscheid zu TB-11). */
  const PAUSE_MS = 20000;

  /**
   * Läuft der Takt in diesem Herzschlag weiter?
   *
   * @param {?number} letzteInteraktionMs Timestamp der letzten
   *     Interaktion (performance.now-Basis) oder null/undefined bei
   *     frischem Start ohne Interaktion.
   * @param {boolean} zoneOffen true, sobald offen-einstellungen/
   *     offen-metadaten am body hängen (dauerhafte Pause).
   * @param {boolean} gestoppt true nach Stopp-Klick (endgültig).
   * @param {number} jetztMs aktueller Timestamp.
   * @param {number} [pauseMs] Pausenruhe in ms (Default PAUSE_MS;
   *     Runtime-Proof-Harness übergibt hier kürzere Werte).
   * @returns {boolean}
   */
  function sollLaufen(letzteInteraktionMs, zoneOffen, gestoppt, jetztMs,
                      pauseMs = PAUSE_MS) {
    if (gestoppt) return false;                 // Stopp: endgültig aus
    if (zoneOffen) return false;                // Zone offen: dauerhaft aus
    if (letzteInteraktionMs === null || letzteInteraktionMs === undefined) {
      return true;                              // frischer Start ohne Interaktion
    }
    return jetztMs - letzteInteraktionMs >= pauseMs; // nach 20 s RUHE weiter
  }

  /**
   * Nächste Position im Filmstreifen: ENDLOSSCHLEIFE vorwärts — am
   * Ende wieder vorn. Laenge <= 0 (leerer Streifen) bleibt harmlos
   * stehen; der Aufrufer entscheidet dann über einen sauberen Stopp.
   *
   * @param {number} position aktuelle Position (wrapIndex-Konvention).
   * @param {number} laenge Anzahl sichtbarer Bilder.
   * @returns {number}
   */
  function naechsterIndex(position, laenge) {
    if (laenge <= 0) return 0;
    return (position + 1) % laenge;
  }

  /**
   * Selektwert (3/5/10/30) → Takt in Millisekunden. Müllwerte
   * degradieren auf den Produktdefault 3 s (ADR-0005-Naht).
   *
   * @param {string|number|undefined} wahl Wert des Dauer-Selects.
   * @returns {number} Millisekunden.
   */
  function dauerMs(wahl) {
    const sekunden = Number(wahl);
    if (!Number.isFinite(sekunden) || sekunden <= 0) return 3000;
    return sekunden * 1000;
  }

  window.SlideshowLogik = { PAUSE_MS, sollLaufen, naechsterIndex, dauerMs };
})();
