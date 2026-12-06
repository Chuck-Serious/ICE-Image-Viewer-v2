/*
 * gestures.js – Gestenerkennung als isoliertes Modul (TB-8, ADR-0005).
 *
 * Architektur (testbarer Kern): Der REINKERN ist eine pure function –
 * er nimmt eine Sequenz einfacher Pointer-Ereignisobjekte entgegen und
 * gibt die erkannten Gesten zurück. Kein DOM, keine Bibliothek, konfig-
 *urierbar über ein Threshold-Objekt. Die reale App bindet ihn in
 * viewer.js an echte PointerEvent-Listener an (Adapter dort: mengt die
 * DOM-Ereignisse auf {type,x,y,pointerId}).
 *
 * ── Beispieltrace (dokumentierter Ereignisablauf, unit-testbare Referenz):
 *
 *   const spur = [
 *     { type: "pointerdown", x: 200, y: 300, pointerId: 1 },
 *     { type: "pointermove", x: 150, y: 305, pointerId: 1 },   // dx=-50, dy=+5
 *     { type: "pointerup",   x: 150, y: 305, pointerId: 1 },
 *   ];
 *   Gesten.interpretiere(spur) === [{ richtung: "links", dx: -50, dy: 5 }]
 *
 *   Vertikales Gegenstück (dy dominiert, |dy| ≥ minLaenge):
 *   [{type:"pointerdown",x:200,y:300},{type:"pointermove",x:203,y:230},
 *    {type:"pointerup",x:203,y:230}]
 *   → [{ richtung: "oben", dx: 3, dy: -70 }]
 *
 * ── Disambiguierung horizontal vs. vertikal (Edge-Case, ADR-0005):
 * Die Achse mit dem GROSSEN Absolutdelta gewinnt (dominantAxis), zusätzlich
 * muss das Delta der Gewinner-Achse ≥ minLaenge sein. Diagonale Wischer
 * (< Verhältnis verschmierpunkt) gelten als keins.
 */
(function (globalScope) {
  "use strict";

  /** Standardkonfiguration (Pixelwerte); prototypeFirst-Feinjustierung offen. */
  const STANDARD_KONFIGURATION = Object.freeze({
    /** Mindestdelta in Pixel für eine anerkannte Geste. */
    minLaenge: 48,
    /** Quotient, ab dem die dominante Achse klar gewinnt (z. B. 1.3). */
    achsenVerhaeltnis: 1.3,
    /** Deviation in px, unterhalb dessen der Finger gilt als ruhig. */
    verschmierpunkt: 6,
  });

  /**
   * Führt Ereignislisten je pointerId zu Sammlungen zusammen (pure).
   *
   * @param {Array<{type:string,x:number,y:number,pointerId:number}>} ereignisse
   * @returns {Array<Array>} Liste von Unterfolgen (eine je Zeiger).
   */
  function gruppiereNachZeiger(ereignisse) {
    const muehlen = new Map();
    for (const e of ereignisse) {
      if (!muehlen.has(e.pointerId)) muehlen.set(e.pointerId, []);
      muehlen.get(e.pointerId).push(e);
    }
    return [...muehlen.values()];
  }

  /**
   * Interpretiert EINEN Pointer-Abschnitt (down…up) als Geste oder null (pure).
   *
   * Down+Move+Up-Paare: Start am Down, Delta = up − down (letzter Move
   * fließt nicht ein, Up ist maßgeblich). Ohne Up: keine Geste.
   */
  function interpretiereAbschnitt(abschnitt, konfiguration) {
    const unten = abschnitt.find((e) => e.type === "pointerdown");
    const rauf = [...abschnitt].reverse().find((e) => e.type === "pointerup");
    if (!unten || !rauf) return null;

    const dx = rauf.x - unten.x;
    const dy = rauf.y - unten.y;

    const quer = Math.abs(dx);
    const laengs = Math.abs(dy);

    // Edge-Case Disambiguierung: dominante Achse wählen, sonst nichts.
    if (quer >= laengs * konfiguration.achsenVerhaeltnis) {
      if (quer >= konfiguration.minLaenge) {
        return { richtung: dx < 0 ? "links" : "rechts", dx, dy };
      }
      return null;
    }
    if (laengs >= quer * konfiguration.achsenVerhaeltnis) {
      if (laengs >= konfiguration.minLaenge) {
        return { richtung: dy < 0 ? "oben" : "unten", dx, dy };
      }
    }
    return null;
  }

  /**
   * Puristische Hauptfunktion: Ereignissequenz → Gestenliste.
   *
   * @param {Array} ereignisse Siehe Beispieltrace im Modulkopf.
   * @param {typeof STANDARD_KONFIGURATION} [konfiguration]
   * @returns {Array<{richtung:string,dx:number,dy:number,pointerId:number}>}
   */
  function interpretiere(ereignisse, konfiguration = STANDARD_KONFIGURATION) {
    const auswertungen = [];
    for (const spur of gruppiereNachZeiger(ereignisse)) {
      const gest = interpretiereAbschnitt(spur, konfiguration);
      if (gest) {
        const letzter = spur[spur.length - 1];
        auswertungen.push({ ...gest, pointerId: letzter.pointerId });
      }
    }
    return auswertungen;
  }

  /**
   * Streaming-Adapter: liefert einen inkrementellen Erkner für Live-DOM.
   * feed(Ereignis) → Gestenarray (meist [], höchstens eine final pro down/up).
   */
  function erzeugeErkenner(konfiguration = STANDARD_KONFIGURATION) {
    const spuren = new Map();
    return {
      konfiguration,
      feed(e) {
        if (e.type === "pointercancel" ||
            (e.type === "pointerdown" && spuren.has(e.pointerId))) {
          // Review-Befund: bei pointercancel blieb die alte Spur liegen und
          // ein spaeterer pointerdown hing an ihr an (Phantomgesten,
          // unbeschraenktes Map-Wachstum). Auch ein neuer down desselben
          // Zeigers startet daher KONSEQUENT eine frische Spur.
          spuren.delete(e.pointerId);
        }
        if (e.type === "pointercancel") return [];
        let spur = spuren.get(e.pointerId);
        if (!spur) {
          spur = [];
          spuren.set(e.pointerId, spur);
        }
        spur.push(e);
        if (e.type !== "pointerup") return [];
        const gest = interpretiereAbschnitt(spur, konfiguration);
        spuren.delete(e.pointerId);
        return gest ? [gest] : [];
      },
    };
  }

  const Gesten = Object.freeze({
    STANDARD_KONFIGURATION,
    interpretiere,
    erzeugeErkenner,
    /* intern (für Modultests sichtbar): */
    _interpretiereAbschnitt: interpretiereAbschnitt,
  });

  globalScope.Gesten = Gesten;
  if (typeof module !== "undefined" && module.exports) {
    // Optionaler Node-Export – ermöglicht nebenbei Node-basierte Kernchecks.
    module.exports = Gesten;
  }
})(typeof window !== "undefined" ? window : globalThis);
