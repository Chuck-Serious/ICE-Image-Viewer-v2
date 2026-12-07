/*
 * i18n.js – Sprachmechanismus, FE-Hälfte (TB-23a, Issue #26).
 *
 * Entscheidungen (dokumentiert):
 * - Sprachdateien: app/static/i18n/{de,fr,en,de-ch}.json — Namespaced-
 *   Keys in Dot-Notation ('anmeldung.titel'), de-JSON ist die Quelldatei
 *   des ehemaligen TEXTE-Literals aus viewer.js.
 * - Nachladen: GENAU DIE AKTIVE Sprache (abgeleitet aus <html lang>,
 *   serverseitig via Resolver-Kette gerendert), fetch + in-memory-Cache
 *   (Map). Ein fetch-Statement: eine Sprache = GENAU EIN Request je
 *   Seitensitzung — keine weiteren Sprachen, kein Vorhalt.
 * - document.documentElement.lang wird nach dem Laden geführt (bleibt
 *   beim Serverwert synchron zur tatsächlich nachgeladenen Datei).
 * - Backend-Antworten mit nutzersichtbaren Fehlertexten liefern NUR
 *   {key, platzhalter}: t() rendert '{name}'-Platzhalter lokal.
 * - Aufrufreihenfolge: Das Skript läuft VOR viewer.js und startet das
 *   Nachladen sofort; viewer.boot hält bei I18N.bereit an, bevor die
 *   ersten TEXTE-Lookups laufen.
 */
(function () {
  "use strict";

  /* sprache → Textobjekt (Cached Value ist das fetch-Promise) */
  const CACHE = new Map();
  /* Texte der AKTIVEN Sprache (erst nach erfolgreichem Laden gefüllt) */
  let texte = {};

  function spracheAktiv() {
    return document.documentElement.getAttribute("lang") || "de";
  }

  function urlFuer(sprache) {
    const version = document.documentElement.dataset.statikV || "";
    return `/static/i18n/${sprache}.json${version ? `?v=${version}` : ""}`;
  }

  async function lade(sprache) {
    if (!CACHE.has(sprache)) {
      // In-memory Cache: Wiederholtaufrufe derselben Sprache kosten
      // KEINEN weiteren Request (Request-Count: 1 je Sprache/Sitzung).
      CACHE.set(
        sprache,
        fetch(urlFuer(sprache)).then((antwort) => {
          if (!antwort.ok) throw new Error(`HTTP ${antwort.status}`);
          return antwort.json();
        }),
      );
    }
    texte = await CACHE.get(sprache);
    document.documentElement.lang = sprache;
    return texte;
  }

  function lookup(schluessel) {
    let knoten = texte;
    for (const segment of schluessel.split(".")) {
      knoten = knoten ? knoten[segment] : undefined;
    }
    // Fehlender Key liefert den Schlüssel selbst (sichtbarer Defekt statt
    // 'undefined' im UI — Feinschliff-Ticket TB-23c will sowieso sehen).
    return typeof knoten === "string" ? knoten : schluessel;
  }

  function t(schluessel, platzhalter) {
    let wert = lookup(schluessel);
    if (platzhalter) {
      wert = wert.replace(
        /\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g,
        (ganz, name) =>
          Object.prototype.hasOwnProperty.call(platzhalter, name)
            ? String(platzhalter[name])
            : ganz,
      );
    }
    return wert;
  }

  /* TB-23b (#27): Sprachwechsel zur Laufzeit (Einstellungszone). Wechsel
     = Laden der neuen Datei durch DENSELBEN lade()-Pfad: Das Nachladen
     NUR der aktiven Sprache bleibt gewahrt (weiterhin GENAU EIN fetch-
     Statement je Datei, Request-Count 1 je Sprache/Sitzung). In-memory
     Cache je Sprache bleibt SINNVOLL erhalten — deployübergreifende
     Frische liefert der ?v=Inhalts-Hash (statik_version), nicht eine
     Laufzeit-Invalidierung im Browser. Rückgabe: die neuen texte. */
  async function wechsle(spracheNeu) {
    if (!spracheNeu || spracheNeu === spracheAktiv()) return texte;
    return lade(spracheNeu);
  }

  window.I18N = {
    t,
    lade,
    wechsle,
    /* Startet das Nachladen der aktiven Sprache SOFORT (Script-Position
       vor viewer.js); boot hält darauf an. */
    bereit: lade(spracheAktiv()),
  };
})();
