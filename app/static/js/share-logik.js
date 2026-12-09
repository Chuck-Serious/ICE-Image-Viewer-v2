/*
 * share-logik.js – reine Share-/Varianten-Prädikate (Ticket #40 Teil 2).
 *
 * TB-11a-MUSTER (slideshow-logik.js): DIE ENTSCHEIDUNGSLOGIK des Teilen-/
 * Download-Pfads lebt DOM-frei und node-getestet in diesem Modul;
 * viewer.js bleibt dünn (Verdrahtung: Click-Naht, Dialog sichtbar/hidden,
 * Speicher-I/O). Genagelt in tests/test_share_logik.py.
 *
 * Entscheidungen (dokumentiert):
 * - navigator.share LEVEL 2 mit FILES: "Teilen" heißt hier
 *   Datei-Weitergabe (iOS-Teilblatt), nicht nur ein Link. Verfügbarkeit
 *   darum zweistufig geprüft: typeof share/canShare und EIN positively
 *   beantwortetes canShare({files:[…]}) — wer nur Link-Share kann,
 *   fällt auf den Download-Weg zurück.
 * - VARIANTENWAHL: ohne Zwilling gibt es nichts zu wählen (eine Datei,
 *   kein Dialog); mit Zwilling entscheidet die gespeicherte Wahl der
 *   SITZUNG — ungültige/unvollständige Wahl ⇒ Dialog.
 * - MERKUNG: localStorage-Schlüssel im Hauspräfix 'ice.' (wie
 *   ice.theme, viewer.js) — Konsistenz mit der bestehenden Preferenz-
 *   Mechanik; Sitzungs-Scope (Räumen beim Abmelden) lebt im viewer.js.
 */
(function () {
  "use strict";

  const SPEICHER_SCHLUESSEL = "ice.download.variante";

  function istShareFaehig(navigatorLike) {
    return !!navigatorLike
      && typeof navigatorLike.share === "function"
      && typeof navigatorLike.canShare === "function";
  }

  function kannDateiTeilen(navigatorLike, datei) {
    if (!istShareFaehig(navigatorLike) || !datei) return false;
    try {
      return !!navigatorLike.canShare({ files: [datei] });
    } catch (_) {
      return false; // NotSupportedError-Schranke etc. → Fallback-Pfad
    }
  }

  /**
   * varianteFuer(hasZwilling, gespeichert) → {dialog, variante}:
   * - ohne Zwilling: {dialog:false, variante:null} (eine Datei, egal was
   *   in der Merkung steht — sie beschreibt keine existierende Wahl).
   * - mit Zwilling + gültiger Wahl ('jpg'/'heic'): dialogfrei.
   * - mit Zwilling ohne/mit Müllwahl: {dialog:true} ('JPG oder HEIC?',
   *   Default-Vorschlag JPG beim FE).
   */
  function varianteFuer(hasZwilling, gespeichert) {
    if (!hasZwilling) return { dialog: false, variante: null };
    if (gespeichert === "jpg" || gespeichert === "heic") {
      return { dialog: false, variante: gespeichert };
    }
    return { dialog: true, variante: null };
  }

  /**
   * Payload für navigator.share: die DATEI (Level 2) samt Vorschlags-
   * titel (der Dateiname — iOS zeigt ihn im Teilblatt).
   */
  function teilenPayload(datei, titel) {
    return { files: [datei], title: titel };
  }

  /**
   * Dateiname der GEWÄHLTEN Variante: Extensiontausch am letzten Punkt,
   * Pfad-/Basisnamen bleiben; ohne Variante (einzige Datei) unverändert.
   */
  function dateinameFuer(pfad, variante) {
    const punkt = pfad.lastIndexOf(".");
    const basis = punkt < 0 ? pfad : pfad.slice(0, punkt);
    const rest = punkt < 0 ? "" : pfad.slice(punkt);
    if (variante === "jpg") return basis + ".jpg";
    if (variante === "heic") return basis + ".heic";
    return basis + rest;
  }

  window.ShareLogik = {
    SPEICHER_SCHLUESSEL: SPEICHER_SCHLUESSEL,
    istShareFaehig: istShareFaehig,
    kannDateiTeilen: kannDateiTeilen,
    varianteFuer: varianteFuer,
    teilenPayload: teilenPayload,
    dateinameFuer: dateinameFuer,
  };
})();
