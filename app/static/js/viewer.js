/*
 * viewer.js – Betrachterlogik „Filmstreifen“ (TB-8, ADR-0005).
 *
 * Entscheidungen (dokumentiert):
 * - Carousel-TYP: feste Dreierzelle (links Chronik / Zentrum / rechts
 *   „Warteschlange“) mit CSS-Keyframe-Slide statt Endlos-Track ODER
 *   scroll-snap. Warum: Wrap-around und nachladendes Paging (Skala
 *   ~20.000 Bilder) lassen einen durchgängigen Track unkalkulierbar
 *   wachsen; die Dreierzelle hält exakt die ADR-0005-Semantik
 *   „Nachbarn lugen als Antizipation herein“. Die Animationsrichtung
 *   folgt der Wischrichtung.
 * - UI-Texte: hartcodierte deutsche Strings, gesammelt im Objekt TEXTE
 *   (zentrale Kopplungsstelle für TB-12, wenn JSON-i18n kommt).
 * - Speichern-beim-Zurückkehren (ADR-0005): Zuklappen einer Zone
 *   committed ihren Entwurf – Einstellungen (Album/Filter/Sortierung)
 *   und Metadaten (Aufnahmedatum; Beschreibung speichert über ihren
 *   eigenen Knopf, TB-10).
 * - Gesten: gestures.js-Erkner (pure function) erhält die komplette
 *   Pointerfolge; die Ausführung mapped Gestenrichtungen auf Aktionen.
 */
(function () {
  "use strict";

  /* ── UI-Texte (TB-23a: Wrapper auf i18n-Lookup) ─────────────────────────
     de-JSON (app/static/i18n/de.json) ist die Extraktionsquelle des
     früheren TEXTE-Literals; die TEXTE-API (Punkt-Props) bleibt für ALLE
     Aufrufstellen kompatibel: Der Proxy mappt Kurzname → Namespaced-Key
     und delegiert an I18N.t() (Platzhalter '{name}'-Syntax inklusive).
     Neue Texte landen in de.json + Eintrag hier, NICHT mehr als Literal. */
  const TEXTE_KEYS = {
    leer_keine_alben: "leer.keine_alben",
    leer_album_leer: "leer.album_leer",
    leer_ansicht_leer: "leer.ansicht_leer",
    filter_alles_gesehen: "filter.alles_gesehen",
    anmeldung_titel: "anmeldung.titel",
    leer_anmeldung: "leer.anmeldung",
    wrap_am_ende: "blattern.wrap_am_ende",
    wrap_am_anfang: "blattern.wrap_am_anfang",
    medien_weg: "fehler.medien_weg",
    aktion_fehler: "fehler.aktion_fehler",
    privat_setzen_ok: "privat.setzen_ok",
    privat_loesen_ok: "privat.loesen_ok",
    favorit_an: "favorit.an",
    favorit_aus: "favorit.aus",
    abgemeldet: "sitzung.abgemeldet",
    ansicht_angewandt: "ansicht.angewandt",
    album_gewechselt: "album.gewechselt",
    alle_alben: "album.alle_alben",
    // TB-26b (#31): Ansichtsoption 'Nur Geloeschte' + Restore-Aktion.
    filter_geloeschte: "geloeschte.option",
    // TB-28 (#34): Ansichtsoption 'Nur private' (BACKEND-gefiltert).
    filter_privat: "privat.option",
    geloeschte_knopf: "geloeschte.knopf",
    geloeschte_hinweis_datei_fehlt: "geloeschte.hinweis_datei_fehlt",
    geloeschte_tooltip: "geloeschte.tooltip",
    geloeschte_wiederherstellen_ok: "geloeschte.wiederherstellen_ok",
    // TB-23d (#29): EXIF-Mutations-Fehlerdialoge — stabile Backend-Codes
    // {medium_readonly, medium_full, mutation_failed} mappt DIREKT auf
    // fehler.<code>; Titel + Retry-Label sind fester Begleittext.
    fehler_medium_readonly: "fehler.medium_readonly",
    fehler_medium_full: "fehler.medium_full",
    fehler_mutation_failed: "fehler.mutation_failed",
    fehler_mutation_titel: "fehler.mutation_titel",
    fehler_mutation_retry: "fehler.mutation_retry",
    // POLISH 0.8: OK-Knopf der Einstellungszone (X-Semantik, Label i18n).
    ansicht_ok: "ansicht.ok",
    // TB-11a (#42): filmbandgebundene Diaschau — Start/Stopp-Label und
    // die Beschriftung des Dauer-Selects (aria-label/Tooltip).
    slideshow_start: "slideshow.start",
    slideshow_stopp: "slideshow.stopp",
    slideshow_dauer_label: "slideshow.dauer_label",
    // #40 Teil 2: Download-(Desktop)/Teilen-(mobile)-Knopf und der
    // Varianten-Dialog 'JPG oder HEIC?' (Default-Vorschlag JPG).
    teilen_knopf: "teilen.knopf",
    download_knopf: "download.knopf",
    variante_frage: "variante.frage",
    variante_jpg: "variante.jpg",
    variante_heic: "variante.heic",
    variante_abbrechen: "variante.abbrechen",
    // #41 Teil B: kleiner Datums-Sync-Indikator im Metadaten-Panel
    // (drei Flag-Zustände; NULL/kein Datum → Feld bleibt verborgen).
    datumsync_synchronisiert: "datumsync.synchronisiert",
    datumsync_offen: "datumsync.offen",
    datumsync_nicht_schreibbar: "datumsync.nicht_schreibbar",
    // Spec 6c / T1 (+ Finding 10.12.): Keys des Antrags-Knopfs (absatz =
    // Vorausschau als title/aria-label am Knopf, kein eigener Absatz).
    antrag_absatz: "antrag.absatz",
    antrag_knopf: "antrag.knopf",
    antrag_erfolg: "antrag.erfolg",
    antrag_haengig: "antrag.haengig",
    antrag_fehler: "antrag.fehler",
    // Finding 10.12. (Sprache): Anmelden-Knopf + E-Mail-Label der Maske
    // (waren von jeher hartkodiert DE — jetzt über den i18n-Bootstrap).
    anmeldung_knopf: "anmeldung.knopf",
    anmeldung_email_label: "anmeldung.email_label",
    // Spec-6c/T1-Revision: Nur Label + Fehler — alles Weitere steuert
    // die Zustandsmaschine ohne sichtbare Extras (Progressiv-Enthuellung).
    einloesung_code_label: "einloesung.code_label",
    einloesung_fehler: "einloesung.fehler",
    // TB-10: Erfolgsmeldung des Beschreibung-Speicherns (Fehler fällt
    // auf den generischen aktion_fehler zurück).
    beschreibung_gespeichert: "beschreibung.gespeichert",
  };

  const TEXTE = new Proxy(Object.seal({}), {
    get(_, kurz) {
      const schluessel = TEXTE_KEYS[kurz];
      // Unbekannter Kurzname → leerer String statt 'undefined' im UI
      // (sichtbare Keys leistet I18N.lookup bereits für bekannte).
      return schluessel ? window.I18N.t(schluessel) : "";
    },
  });

  const TOOLTIP_FLAG = (flag) => `Keine Berechtigung: ${flag}`;

  const SEITENGROESSE = 200;  // API-Deckel PAGE_SIZE_MAX (routes_catalog)
  const ZUSTANDS_HAUFEN = 400; // eigener Chunk-Deckel < BULK_LIMIT 500 (routes_views)

  // TB-17: Quersicht 'Alle Alben' — eigener Pseudo-Eintrag im Album-Dropdown
  // (kein '%'-Album-Trick): lädt GET /api/images/all quer über alle Alben.
  const ALLE_ALBEN = "alle_alben";

  /* ── TB-26b (#31): Geloeschte-Ansicht — Modus-Prädikat an EINER Stelle ──
     Nur für Admins erreicht (Option serverseitig gerendert). Im Modus ist
     die ITEM-QUELLE die albumgebunde geloeschte=1-Liste (#30), geladen an
     der bestehenden ladeNaechsteSeite-Naht. */
  function istGeloeschteModus() {
    return filterQuelle(zustand.ansichtsFilter) === "geloeschte";
  }

  /* ── TB-28 (#34): Ansichtsfilter 'Nur private' — BACKEND-gefiltert ──
     Die ITEM-QUELLE verseht BEIDE Listen-Endpoints (Einzelalbum +
     Quersicht /api/images/all) mit filter=privat; die Sichtbarkeits-
     regeln der TB-5-Welt bleiben vorgelagert im Backend, das FE
     filtert NICHTS nach. Kein zweiter Ladepfad: nur Quelle/URL-Zusatz. */

  // Quellen-Klasse eines Filters: WELCHE API-Menge der Streifen schiebt.
  // Wechselt die Klasse, muss neu geladen werden (Moduswechsel ≙
  // Albumwechsel, TB-26b-Naht — um den 'privat'-Modus erweitert).
  function filterQuelle(filter) {
    if (filter === "geloeschte") return "geloeschte";
    if (filter === "privat") return "privat";
    return "aktiv";
  }

  function istPrivatModus() {
    return filterQuelle(zustand.ansichtsFilter) === "privat";
  }

  // URL-Zusatz im Privat-Modus ('' sonst) — an EINER Stelle, damit
  // Einzelalbum und Quersicht denselben Backend-Vertrag fahren.
  function filterZusatz() {
    return istPrivatModus() ? "&filter=privat" : "";
  }

  function geloeschteTooltipText(item) {
    // Tooltip je Zelle: deleted_at via i18n-Platzhalter {zeit}.
    if (!item || !item.deleted_at) return "";
    return window.I18N.t(TEXTE_KEYS.geloeschte_tooltip, { zeit: item.deleted_at });
  }

  /* ── Zustand ──────────────────────────────────────────────────────────── */
  const zustand = {
    benutzer: null,            // /auth/me-Body {email, flags, device_label, is_admin}
    alben: [],
    album: null,
    items: [],                 // geladene Items {path_rel, album, taken_at}
    gesamt: 0,
    naechsteSeite: 1,
    komplett: false,           // letzte Seite geladen
    index: 0,                  // Position innerhalb sichtbareListe()
    ansichtsFilter: "alle",
    sortierung: "name_auf",
    zustandProPfad: new Map(), // path_rel → {seen, favorited}
    geplantDatumsWert: null,   // Entwurf Aufnahmedatum (Commit beim Zuklappen)
    geschicktSeen: new Set(),  // paths, für die der seen-POST bereits lief
    privatGemerkte: new Set(), // in dieser Sitzung umgeschaltete Privatmarks
  };

  const ELEMENT = {};
  for (const id of [
    "filmstreifen", "streifen-spur", "bild-img", "bild-aktuell", "bild-links", "bild-rechts",
    "zone-einstellungen", "zone-metadaten", "greif-einstellungen", "greif-metadaten",
    "auswahl-album", "auswahl-filter", "auswahl-sortierung",
    "auswahl-sprache", /* TB-23b (#27): Sprachauswahl in der Zone */
    "schalter-darkmode",
    "knopf-profil", "knopf-abmelden", "knopf-download", "knopf-slideshow",
    // TB-11a (#42): kleines Dauer-Select neben dem Slideshow-Knopf
    "auswahl-slideshow-dauer",
    "profil-info", "md-pfad", "md-album", "md-datum", "md-datum-edit", "md-orientierung",
    "md-privat-von",
    "md-datums-sync", /* #41 Teil B: Datums-Sync-Indikator */
    "md-favorit", "md-privat", "md-beschreibung", "md-beschreibung-speichern", "dreh-buttons",
    "toast", "leerzustand", "leerzustand-text", "leerzustand-titel", "dev-anmeldung", "dev-email",
    // Spec-6c/T1-Revision (Ergaenzung 10.12., Progressiv-Enthuellung):
    // Antrag-Knopf + Code-Zeile leben HIDDEN im Anmeldeformular und
    // erscheinen je Zustand (stelleMaskezustand); Meldungszeile als
    // Geschwister neben dem Formular.
    "zugang-antrag", "einloesung-zeile", "einloesung-code",
    "einloesung-code-label", "anmeldung-meldung",
    // User-Finding 10.12. (Sprache): Auch Anmelden-Knopf + E-Mail-Label
    // i18nt führen (Resolver-Kette: vor Anmeldung = Browser-Sprache).
    "anmelden-knopf", "anmeldung-email-label",
    "leerzustand-ok", "leerzustand-medien-hinweis",
    // POLISH 0.8: Admin-Einstieg (Einstellungszone + Leerzustand-Link) und
    // OK-Knopf neben dem X der Einstellungszone. leerzustand-panel-link ist
    // serverseitig conditional gerendert — getElementById liefert ggf. null.
    "leerzustand-panel-link", "einstellungen-panel-link",
    "zonenschliessen-einstellungen-ok",
    // TB-23d (#29): EXIF-Mutations-Fehlerdialog (zeigeMedienWegDialog-Muster)
    "exif-fehler-dialog", "exif-fehler-titel", "exif-fehler-text", "exif-fehler-pfad",
    "exif-fehler-retry", "exif-fehler-schliessen",
    // TB-26b (#31): Restore-Zeile in der Metadaten-Zone
    "md-restore-zeile", "md-restore-feld", "md-restore", "md-restore-hinweis",
    // #40 Teil 2: Varianten-Dialog 'JPG oder HEIC?' (Nur bei Zwilling).
    "variante-dialog", "variante-frage", "variante-jpg", "variante-heic",
    "variante-abbrechen",
  ]) {
    ELEMENT[id] = document.getElementById(id);
  }

  /* ── Werkzeuge ────────────────────────────────────────────────────────── */

  function zeigeToast(text) {
    ELEMENT.toast.textContent = text;
    ELEMENT.toast.hidden = false;
    clearTimeout(zustand.toastTimer);
    zustand.toastTimer = setTimeout(() => { ELEMENT.toast.hidden = true; }, 2600);
  }

  function pfadSegmenteCodiert(pfad) {
    // Slashes bleiben Pfadtrenner; nur einzelne Segmente escapen.
    return pfad.split("/").map(encodeURIComponent).join("/");
  }

  function bildUrl(pfad, cacheBuster) {
    return cacheBuster
      ? `/api/images/${pfadSegmenteCodiert(pfad)}?cb=${cacheBuster}`
      : `/api/images/${pfadSegmenteCodiert(pfad)}`;
  }

  async function api(pfad, optionen = {}) {
    const antwort = await fetch(pfad, {
      headers: optionen.bodyJson ? { "Content-Type": "application/json" } : {},
      method: optionen.methode || "GET",
      body: optionen.bodyJson ? JSON.stringify(optionen.bodyJson) : undefined,
    });
    if (antwort.status === 401) { herichteAnmeldung(); throw new Error("401"); }
    if (antwort.status === 503) { zeigeMedienWegDialog(); throw new Error("503"); }
    if (!antwort.ok) {
      const fehler = new Error(`HTTP ${antwort.status}`);
      /* TB-23d (#29): strukturierte Mutations-Fehler tragen den stabilen
         Code samt i18n-Vertrag ({code, key, platzhalter}) im detail-Objekt;
         Anhang an den geworfenen Fehler lässt die Mutations-Kettenstelle
         sauber entscheiden: Dialog statt Toast. */
      try {
        const koerper = await antwort.json();
        if (koerper && koerper.detail && typeof koerper.detail === "object") {
          if (koerper.detail.code) fehler.code = koerper.detail.code;
          if (koerper.detail.key) fehler.textSchluessel = koerper.detail.key;
          if (koerper.detail.platzhalter) fehler.platzhalter = koerper.detail.platzhalter;
        }
      } catch (_) { /* String-Detail alter Nahtstellen — bleibt einfach */ }
      throw fehler;
    }
    return antwort.json();
  }

  /* ── Medienpfad weg (User-Entscheid 2026-12-07) ─────────────────────────
     Freundlicher Hinweis + OK; OK meldet ab (Post Logout) und lädt neu.
     Kein stiller Loop, keine Fehlerbombarden — der Server hat (zu jedem
     der 503-Anlässe) geloggt: Nutzer, Album, Zeit. */
  let medienWegGezeigt = false;

  function zeigeMedienWegDialog() {
    if (medienWegGezeigt) return;
    medienWegGezeigt = true;
    ELEMENT["leerzustand-titel"].textContent = "Medienordner nicht erreichbar";
    ELEMENT["leerzustand-text"].textContent = TEXTE.medien_weg;
    ELEMENT["leerzustand-medien-hinweis"].hidden = false;
    ELEMENT["leerzustand-ok"].hidden = false;
    // POLISH 0.8 (User-Motiv): dev-anmeldung wird versteckt, damit der
    // 503-Dialog ruhig wirkt — der PANEL-LINK (leerzustand-panel-link,
    // serverseitig nur bei Admin-Session gerendert und bewusst AUSSERHALB
    // des Formulars platziert) BLEIBT sichtbar: Bei MEDIA_PATH-Ausfall ist
    // das Panel (Diagnose/Rescan) die relevante Admin-Oberfläche.
    ELEMENT["dev-anmeldung"].hidden = true;
    ELEMENT["leerzustand"].hidden = false;
  }

  ELEMENT["leerzustand-ok"].addEventListener("click", async () => {
    await fetch("/auth/logout", { method: "POST" }).catch(() => {});
    location.reload();
  });

  /* ── TB-23d (#29): EXIF-Mutations-Fehlerdialoge (zeigeMedienWegDialog-
     MUSTER): Overlap-Dialog statt Toast, Text aus der aktiven Sprachdatei
     (fehler.<code> mit '{pfad}'). Bei mutation_failed trägt der Dialog
     einen 'Erneut versuchen'-CTA, der die GESPEICHERTE Aktion bei
     bewusstem Klick NEU anstößt — KEIN stiller Auto-Retry. Readonly/
     Full-Fälle zeigen nur die Erklärung; KEIN success-Signal, KEIN
     negativer Zwischenstand (Kettenstellen ändern nichts am Zustand). */
  let exifFehlerRetryAktion = null;

  function zeigeExifFehlerDialog(code, pfad, retryAktion) {
    const schluessel = TEXTE_KEYS[`fehler_${code}`];
    ELEMENT["exif-fehler-titel"].textContent = TEXTE.fehler_mutation_titel;
    ELEMENT["exif-fehler-text"].textContent = schluessel
      ? window.I18N.t(schluessel, { pfad })
      : TEXTE.aktion_fehler;
    ELEMENT["exif-fehler-pfad"].textContent = pfad;
    exifFehlerRetryAktion = code === "mutation_failed" ? retryAktion : null;
    ELEMENT["exif-fehler-retry"].hidden = exifFehlerRetryAktion === null;
    ELEMENT["exif-fehler-retry"].textContent = TEXTE.fehler_mutation_retry;
    ELEMENT["exif-fehler-dialog"].hidden = false;
  }

  ELEMENT["exif-fehler-retry"].addEventListener("click", () => {
    ELEMENT["exif-fehler-dialog"].hidden = true;
    const aktion = exifFehlerRetryAktion;
    exifFehlerRetryAktion = null;
    if (aktion) void aktion();
  });

  ELEMENT["exif-fehler-schliessen"].addEventListener("click", () => {
    ELEMENT["exif-fehler-dialog"].hidden = true;
    exifFehlerRetryAktion = null;
  });

  /* ── Theme (localStorage + prefers-color-scheme als Default) ──────────── */

  const THEME_SPEICHER = "ice.theme";
  function starteTheme() {
    const gespeichert = localStorage.getItem(THEME_SPEICHER);
    const systemDunkel = matchMedia("(prefers-color-scheme: dark)").matches;
    wendeThemeAn(gespeichert || (systemDunkel ? "dunkel" : "hell"));
  }
  function wendeThemeAn(thema) {
    document.body.dataset.theme = thema;
    ELEMENT["schalter-darkmode"].checked = thema === "dunkel";
  }
  ELEMENT["schalter-darkmode"].addEventListener("change", () => {
    const thema = ELEMENT["schalter-darkmode"].checked ? "dunkel" : "hell";
    localStorage.setItem(THEME_SPEICHER, thema);
    wendeThemeAn(thema);
  });

  /* ── Flags → Bedienelemente ausgrauen (SPEC §2.4, ADR-0003) ───────────── */

  function rechte_anwenden() {
    const flags = (zustand.benutzer && zustand.benutzer.flags) || {};
    // POLISH 0.8: Admin-Einstieg OBEN in der Einstellungszone — sichtbar
    // nur mit is_admin (truthy), gleiches Zustandsmodell wie die Flags:
    // herichteAnmeldung() setzt benutzer=null → Link verschwindet wieder.
    const adminLink = ELEMENT["einstellungen-panel-link"];
    if (adminLink) {
      adminLink.hidden = !(zustand.benutzer && zustand.benutzer.is_admin);
    }
    // Schalter mit benötigtem Flag (Tooltip nennt das Fehlende, nicht Verstecken):
    for (const [id, flag] of [["knopf-download", "download"]]) {
      const knopf = ELEMENT[id];
      if (!(flag in flags)) { knopf.disabled = true; knopf.title = "Nicht angemeldet"; continue; }
      knopf.disabled = !flags[flag];
      knopf.title = flags[flag] ? "" : TOOLTIP_FLAG(flag);
    }
    // Drehbuttons (Metadaten) ebenfalls flag-abhängig:
    for (const knopf of ELEMENT["dreh-buttons"].querySelectorAll("button")) {
      const hat = !!flags.rotate;
      knopf.disabled = !hat;
      knopf.title = hat ? "" : TOOLTIP_FLAG("rotate");
    }
    // Privat-Checkbox im Metadaten-Panel (User-Entscheid 2026-12-07,
    // verschoben aus der Einstellungs-Knopfleiste): flag-abhängig sperren.
    const mdPrivat = ELEMENT["md-privat"];
    const hatPrivat = !!flags.mark_private;
    mdPrivat.disabled = !hatPrivat;
    mdPrivat.parentElement.title = hatPrivat ? "" : TOOLTIP_FLAG("mark_private");
    ELEMENT["md-beschreibung-speichern"].disabled = !flags.edit_description;
    ELEMENT["md-beschreibung-speichern"].title =
      flags.edit_description ? "" : TOOLTIP_FLAG("edit_description");
  }

  /* ── Daten laden (Alben, Paging, Nutzerzustand) ───────────────────────── */

  async function ladeAlben() {
    zustand.alben = await api("/api/albums");
    ELEMENT["auswahl-album"].innerHTML = "";
    // User-Entscheid 2026-12-07: '#root' ist kein anwählbares Album mehr —
    // der Stammordner ist Technik (Logo.png). API liefert ihn weiter
    // (Paging-Stabilität), nur das Dropdown filtert vor.
    const ROOT_PSEUDOALBUM = "#root";
    const waehlbar = zustand.alben.filter(a => a.album !== ROOT_PSEUDOALBUM);
    if (!waehlbar.length) { zeigeLeerzustand(TEXTE.leer_keine_alben); return false; }
    zustand.alben = waehlbar;
    // TB-17: Quersicht-Eintrag vorne (kein '%'-Trick; eigener Endpoint
    // /api/images/all wird in ladeNaechsteSeite Zweig-adressiert).
    const eintragAlle = document.createElement("option");
    eintragAlle.value = ALLE_ALBEN;
    eintragAlle.textContent = TEXTE.alle_alben;
    ELEMENT["auswahl-album"].appendChild(eintragAlle);
    for (const album of waehlbar) {
      const eintrag = document.createElement("option");
      eintrag.value = album.album;
      eintrag.textContent = `${album.album} (${album.image_count})`;
      ELEMENT["auswahl-album"].appendChild(eintrag);
    }
    return true;
  }

  async function wähleAlbum(name) {
    zustand.album = name;
    zustand.items = [];
    zustand.gesamt = 0;
    zustand.naechsteSeite = 1;
    zustand.komplett = false;
    zustand.index = 0;
    zustand.geschicktSeen.clear();
    // Remediation Finding B: body.quersicht NAHTLOS am Albumwechsel
    // (diese Funktion ist die Commit-Naht des Einstellungs-Zuklappens und
    // wird gleichmäßig von Commits UND Boot bedient) — Quersicht-Zustand
    // als Klassen-Scoping für die Präfix-Caption-Regeln im CSS.
    document.body.classList.toggle("quersicht", name === ALLE_ALBEN);
    // TB-26b (#31): Modus-Klasse an derselben Commit-Naht (Klassen-Scoping
    // wie quersicht — CSS blendet die Zellen ab, kein Übergriff in andere
    // Modi dank body-Scoping).
    document.body.classList.toggle("modus-geloeschte", istGeloeschteModus());
    await ladeNaechsteSeite();
    // Bulk-Zustand kennt nur AKTIVE Einträge (WHERE deleted_at IS NULL) —
    // im Geloeschte-Modus wäre jeder Abruf Leerlauf.
    if (!istGeloeschteModus()) await ladeNutzerzustand();
    darstelleStreifen(false);
  }

  async function ladeNaechsteSeite() {
    if (zustand.komplett) return;
    // TB-26b (#31): Geloeschte-Ansicht hängt am BESTEHENDEN Ladenaht —
    // nur die QUELLE wechselt (albumgebunde, bewusst unpaginierte
    // geloeschte=1-Liste, #30; komplett=true ersetzt das Paging).
    if (istGeloeschteModus() && zustand.album !== ALLE_ALBEN) {
      const url = `/api/albums/${encodeURIComponent(zustand.album)}/images?geloeschte=1`;
      const liste = await api(url);
      zustand.gesamt = liste.total;
      zustand.items.push(...liste.items);
      zustand.komplett = true;
      return;
    }
    // TB-17: Quersicht 'Alle Alben' betreibt ihren EIGENEN paginierten
    // Endpoint (kein '%'-Album); TB-28 (#34): im Privat-Modus versehen
    // BEIDE Quellen den Aufruf mit &filter=privat (filterZusatz) —
    // Server-Meta bleibt Server-Meta — das FE sammelt kein totes Feld
    // (Remediation Finding C).
    const url = zustand.album === ALLE_ALBEN
      ? `/api/images/all?page=${zustand.naechsteSeite}&page_size=${SEITENGROESSE}${filterZusatz()}`
      : `/api/albums/${encodeURIComponent(zustand.album)}/images?page=${zustand.naechsteSeite}&page_size=${SEITENGROESSE}${filterZusatz()}`;
    const seite = await api(url);
    zustand.gesamt = seite.total;
    zustand.items.push(...seite.items);
    zustand.naechsteSeite += 1;
    if (zustand.items.length >= zustand.gesamt || seite.items.length === 0) {
      zustand.komplett = true;
    }
  }

  async function sicherstelleVorblick(zielIndex) {
    // Lazy Loading: nahe am Listenende → frühzeitig die nächste Seite ziehen.
    while (!zustand.komplett && zielIndex + 3 >= zustand.items.length) {
      await ladeNaechsteSeite();
    }
  }

  async function ladeNutzerzustand() {
    // Bulk-Deckel routes_views.BULK_LIMIT (500) ehren → Chunks à 400.
    for (let start = 0; start < zustand.items.length; start += ZUSTANDS_HAUFEN) {
      const haufen = zustand.items.slice(start, start + ZUSTANDS_HAUFEN).map(i => i.path_rel);
      if (!haufen.length) continue;
      const antwort = await api("/api/views/state?paths=" + encodeURIComponent(haufen.join(",")));
      for (const [pfad, wert] of Object.entries(antwort)) {
        zustand.zustandProPfad.set(pfad, wert);
      }
    }
  }

  /* ── Filter & Sortierung (clientseitig, ADR-0006-Subset) ──────────────── */

  function sichtbareItems() {
    let liste = zustand.items.filter((item) => {
      // TB-26b (#31): Geloeschte-Modus — die Quelle ist bereits die
      // Geloeschte-Liste (#30); Seen/Favoriten-Filter sind aktiven
      // Einträgen vorbehalten (Geloeschte haben keinen Nutzerzustand).
      // TB-28 (#34): ebenso der Privat-Modus — die Menge kommt
      // BACKEND-gefiltert (filter=privat) an, kein clientseitiges
      // Nachfiltern des Backend-Vertrags.
      if (istGeloeschteModus() || istPrivatModus()) return true;
      const wz = zustand.zustandProPfad.get(item.path_rel) || {};
      if (zustand.ansichtsFilter === "ungesehen") return !wz.seen;
      if (zustand.ansichtsFilter === "gesehen") return !!wz.seen;
      if (zustand.ansichtsFilter === "favoriten") return !!wz.favorited;
      return true;
    });
    const schluessel = (item) => String(item.taken_at || "");
    if (zustand.sortierung === "datum_ab") {
      liste = [...liste].sort((a, b) => schluessel(b).localeCompare(schluessel(a)));
    } else if (zustand.sortierung === "datum_auf") {
      liste = [...liste].sort((a, b) => schluessel(a).localeCompare(schluessel(b)));
    }
    return liste;
  }

  /* ── Streifen darstellen (Dreierzelle) ────────────────────────────────── */

  function wrapIndex(i, laenge) {
    return ((i % laenge) + laenge) % laenge;
  }

  function darstelleStreifen(mitAnimation, richtung) {
    let sichtbare = sichtbareItems();
    /* Explizit gewählte Filter bleiben STRENG (User-Report 2026-12-06):
       Leere 'ungesehen'-Menge → ehrlicher Leerzustand, KEIN stilles
       Umfüllen auf 'alle' (das maskierte die bewusste Filterwahl und
       wirkte wie ein defektes gesehen-Flag). */
    if (!sichtbare.length && zustand.ansichtsFilter === "ungesehen" && zustand.items.length) {
      // Paneele aufräumen (User-Entscheid 2026-12-07): offene Metadaten
      // dürfen nicht mit Altbestand über dem Overlay stehen bleiben.
      void schliesseZone("metadaten");
      zeigeLeerzustand(TEXTE.filter_alles_gesehen);
      ELEMENT["bild-img"].hidden = true;
      ELEMENT["bild-links"].hidden = true;
      ELEMENT["bild-rechts"].hidden = true;
      return;
    }
    if (!sichtbare.length && istGeloeschteModus() && zustand.album === ALLE_ALBEN
        && !zustand.items.length) {
      // TB-26b (#31): Quersicht × Geloeschte ist bewusst NICHT kombiniert
      // (#30-Kontrakt: geloeschte=1 ist albumgebunden) — ehrlicher
      // Leerzustand statt stiller Substitution durch die aktive Liste.
      zeigeLeerzustand(TEXTE.leer_ansicht_leer);
      ELEMENT["bild-img"].hidden = true;
      ELEMENT["bild-links"].hidden = true;
      ELEMENT["bild-rechts"].hidden = true;
      return;
    }
    if (!sichtbare.length) {
      const ursache = zustand.items.length ? TEXTE.leer_ansicht_leer : TEXTE.leer_album_leer;
      // Gleiche Aufräumregel (User-Entscheid 2026-12-07) wie im
      // 'leer-gesehen'-Zweig: keine offene Metadaten-Zone im Leerzustand.
      void schliesseZone("metadaten");
      zeigeLeerzustand(ursache);
      ELEMENT["bild-img"].hidden = true;
      ELEMENT["bild-links"].hidden = true;
      ELEMENT["bild-rechts"].hidden = true;
      return;
    }
    zeigeLeerzustandAus();

    const aktuell = sichtbare[wrapIndex(zustand.index, sichtbare.length)];
    const voriger = sichtbare.length > 1 ? sichtbare[wrapIndex(zustand.index - 1, sichtbare.length)] : null;
    const naechster = sichtbare.length > 1 ? sichtbare[wrapIndex(zustand.index + 1, sichtbare.length)] : null;

    setzeZelle(ELEMENT["bild-links"], voriger, mitAnimation);
    setzeZelle(ELEMENT["bild-rechts"], naechster, mitAnimation);
    // TB-17 (bindender User-Entscheid): Neighbor-Captions tragen ab dem
    // 2. Album einen Album-Präfix — genau dann, wenn der Nachbar zu einem
    // ANDEREN Album gehört als das aktuelle Bild (Albumwechsel sichtbar).
    // Nur die position:absolute-Captions der Nachbarn; die Mittenzelle
    // bleibt beschriftungsfrei.
    setzeNachbarCaption(ELEMENT["bild-links"], voriger, aktuell ? aktuell.album : null);
    setzeNachbarCaption(ELEMENT["bild-rechts"], naechster, aktuell ? aktuell.album : null);

    if (aktuell) {
      // Dateiname bewusst NICHT in der Mittenzelle (User-Beschluss
      // 2026-12-06): die Figcaption nahm im Flex-Row der Zelle echte
      // Breite und stauchte/schnitt das Bild links ab; der Name lebt
      // ausschließlich in der Metadatenzone (md-pfad).
      if (istGeloeschteModus()) {
        // TB-26b (#31): bewusst KEIN img-src — /api/images liefert für
        // soft-gelöschte Einträge 404 (#30 Serve-Guard); ein Laden würde
        // den Resilienz-Entfernpfad auslösen. Die Einträge erscheinen als
        // abgeblendete Zellen (CSS body.modus-geloeschte), deleted_at im
        // Zellen-Tooltip, Einzelheiten in der Metadaten-Zone.
        ELEMENT["bild-img"].hidden = true;
        ELEMENT["bild-aktuell"].title = geloeschteTooltipText(aktuell);
      } else {
        ELEMENT["bild-aktuell"].title = "";
        const quelle = bildUrl(aktuell.path_rel, aktuell.cache_buster);
        ELEMENT["bild-img"].dataset.pfad = aktuell.path_rel; // fuer den Fehlerpfad (Resilienz)
        setzeBild(ELEMENT["bild-img"], quelle, mitAnimation, richtung);
        ELEMENT["bild-img"].hidden = false;
      }
    } else {
      ELEMENT["bild-img"].hidden = true;
    }

    darstelleMetadaten(aktuell);
    // TB-26b (#31): Geloeschte Einträge nicht 'gesehen' melden (kein
    // aktiver Eintrag — der seen-POST liefe ins Leere).
    if (aktuell && !istGeloeschteModus()) markiereGesehenStill(aktuell); // ADR-0006: beim Anzeigen gesehen
  }

  function setzeZelle(bildElement, item) {
    if (!item) { bildElement.hidden = true; return; }
    const figur = bildElement.parentElement;
    if (istGeloeschteModus()) {
      // TB-26b (#31): kein src-Preload (Serve-Guard #30 → 404-Sturm);
      // Nachbarn erscheinen abgeblendet mit deleted_at-Tooltip.
      bildElement.hidden = true;
      bildElement.dataset.pfad = item.path_rel;
      if (figur) figur.title = geloeschteTooltipText(item);
      return;
    }
    if (figur) figur.title = "";
    bildElement.hidden = false;
    const quelle = bildUrl(item.path_rel, item.cache_buster);
    if (bildElement.getAttribute("src") !== quelle) bildElement.src = quelle; // Preload-Nachbar
    bildElement.dataset.pfad = item.path_rel;
  }

  /* ── TB-17: Album-Präfix in den Neighbor-Captions ──────────────────────
     Bindender User-Entscheid: AB DEM 2. ALBUM zeigen die Filmstreifen-
     Neighbor-Captions einen Album-Präfix — implementiert als Präfix genau
     dann, wenn der Nachbar zu einem ANDEREN Album gehört als das aktuelle
     Bild (erster Albumwechsel = 2. Album). Ausschliesslich die im CSS
     position:absolute gesetzten Captions der NACHBARZELLEN tragen ihn;
     die Mittenzelle bleibt beschriftungsfrei (kein figcaption vorhanden).
     Der Grundtext ('Chronik'/'Nächstes') wird je Caption gemerkt.
     Remediation Finding A: Präfix NUR bei BEKANNTEM aktuellen Album
     (non-empty-String) — der Boot-/Ladezustand zeigt keinen Präfix. */
  function brauchtAlbumPraefix(item, albumDesAktuellen) {
    if (typeof albumDesAktuellen !== "string" || !albumDesAktuellen) return false;
    if (!item || typeof item.album !== "string" || !item.album) return false;
    return item.album !== albumDesAktuellen;
  }

  function setzeNachbarCaption(bildElement, item, albumDesAktuellen) {
    const caption = bildElement.parentElement &&
      bildElement.parentElement.querySelector("figcaption");
    if (!caption) return;
    if (!caption.dataset.grundtext) {
      caption.dataset.grundtext = caption.textContent;
    }
    const praefix = brauchtAlbumPraefix(item, albumDesAktuellen)
      ? `${item.album} · `
      : "";
    caption.textContent = `${praefix}${caption.dataset.grundtext}`;
  }

  /* ── Resilienz: 'Datei fehlt' beim Blättern (User-Entscheid 2026-12-07) ──
     Serviert /api/images einen Hit 'Datei fehlt', hat der SERVER den
     Eintrag bereits weich geloescht. Hier: Das Bild aus dem Streifen
     entfernen und neu aufbauen, sodass das nächste Bild erscheint, ohne
     dass der Nutzer gross etwas merkt. Schutz gegen Massen-404 (z.B.
     LUKS-Speicher ausgemountet): Nach SCHUTZ_GRENZE fehlgeschlagenen
     Ladevorgängen in Folge ehrlicher Leerzustand statt Silently-Loopen. */
  const SCHUTZ_GRENZE = 20;
  let fehlBilderInFolge = 0;

  function entferneFehlendesUndBaueNeu(pfadRel) {
    const index = zustand.items.findIndex((item) => item.path_rel === pfadRel);
    if (index === -1) return;
    zustand.items.splice(index, 1);
    if (zustand.index >= index && zustand.index > 0) zustand.index -= 1;
    void darstelleStreifen(false);
  }

  function beiBildFehler(ereignis) {
    const pfad = ereignis.target?.dataset?.pfad;
    if (!pfad) return;
    fehlBilderInFolge += 1;
    // Probe (HEAD) einmalig je Fehlerfall: Antwortet der Server 503, fehlt
    // der GANZE Medienstamm (User-Entscheid 2026-12-07) → zentraler
    // OK-Dialog statt 20 Einzelfallschritte weiterzublättern.
    fetch(bildUrl(pfad), { method: "HEAD" }).then((probe) => {
      if (probe.status === 503) { zeigeMedienWegDialog(); return; }
      if (fehlBilderInFolge > SCHUTZ_GRENZE) {
        ELEMENT["bild-img"].hidden = true;
        ELEMENT["bild-links"].hidden = true;
        ELEMENT["bild-rechts"].hidden = true;
        zeigeLeerzustand(TEXTE.leer_ansicht_leer);
        return;
      }
      entferneFehlendesUndBaueNeu(pfad);
    }).catch(() => {});
  }

  function beiBildLaden() { fehlBilderInFolge = 0; }

  function setzeBild(img, quelle, mitAnimation, richtung) {
    if (img.getAttribute("src") !== quelle) {
      if (mitAnimation && richtung) {
        img.classList.remove("rutsch-rein-links", "rutsch-rein-rechts");
        void img.offsetWidth; // Reflow: Animation auch bei schnellem Blättern erneut
        img.classList.add(richtung === "vorwaerts" ? "rutsch-rein-links" : "rutsch-rein-rechts");
      }
      img.src = quelle;
    }
  }

  /* ── Metadaten-Zone ───────────────────────────────────────────────────── */

  let dargestellterPfad = null;

  /* #41 Teil B: der kleine Indikator an EINER Stelle (darstelleMeta-
     daten + Erfolgs-Erneuerung des Datums-Edits rufen beide hier).
     Sichtbarkeit minimalinvasiv: OFFEN/NICHT_SCHREIBBAR fallen auf,
     SYNCHRONISIERT erscheint dezent als Bestätigungstext (nicht STILL
     versteckt — der lesbare Zustand kostet eine Zeile, erspart Rätsel-
     raten, warum der Slot gerade existiert); NULL verborgen. */
  function zeigeDatumSyncIndikator(flag) {
    const feld = ELEMENT["md-datums-sync"];
    if (!feld) return;
    if (flag === 0) {
      feld.textContent = TEXTE.datumsync_offen;
      feld.hidden = false;
    } else if (flag === 2) {
      feld.textContent = TEXTE.datumsync_nicht_schreibbar;
      feld.hidden = false;
    } else if (flag === 1) {
      feld.textContent = TEXTE.datumsync_synchronisiert;
      feld.hidden = false;
    } else {
      feld.hidden = true;  // NULL/kein Datum: Flag irrelevant
    }
  }

  function darstelleMetadaten(item) {
    if (!item) { dargestellterPfad = null; return; }
    if (dargestellterPfad === item.path_rel) return; // kein Flackern beim Blättern
    dargestellterPfad = item.path_rel;

    ELEMENT["md-pfad"].textContent = item.path_rel;
    ELEMENT["md-album"].textContent = item.album;
    // TB-7b (#37): Aufnahmedatum aus dem Index (Ingest-Readout);
    // NULL -> '-' (kein Platzhaltertext mehr). taken_at nur als
    // Rueckfallebene des Datums-Editiers (TB-7, clientseitig).
    const aufnahme = item.aufgenommen || item.taken_at || "";
    ELEMENT["md-datum"].textContent = aufnahme
      ? String(aufnahme).replace("T", " ").slice(0, 16)
      : "-";
    // #41 Teil B: Datums-Sync-Indikator — item.datum_synchro kommt aus
    // den List-/Meta-Endpoints; Sichtbarkeit wie im Indikator-Helfer
    // (zeigeDatumSyncIndikator) beschrieben: OFFEN/NICHT_SCHREIBBAR
    // fallen auf, SYNCHRONISIERT erscheint dezent als Bestätigungstext
    // (nicht still versteckt), NULL (kein Aufnahmedatum, Flag irrele-
    // vant) bleibt verborgen.
    zeigeDatumSyncIndikator(item.datum_synchro);
    const wz = zustand.zustandProPfad.get(item.path_rel) || {};
    ELEMENT["md-favorit"].checked = !!wz.favorited;
    // Privat-Zustand: vom Bulk-Zustand (Initial), Rückfall: Sitzungs-Set.
    ELEMENT["md-privat"].checked =
      wz.privat !== undefined ? !!wz.privat : zustand.privatGemerkte.has(item.path_rel);
    // User-Befund 10.12. (F2): der Markierer reist nur für ADMINS im
    // State (privat_von) — Anzeige direkt unter dem Flag, sonst still.
    const privatVon = ELEMENT["md-privat-von"];
    if (wz.privat_von) {
      privatVon.textContent = "privat von " + wz.privat_von;
      privatVon.hidden = false;
    } else {
      privatVon.textContent = "";
      privatVon.hidden = true;
    }
    ELEMENT["md-orientierung"].textContent = "wie gespeichert (Platzhalter)";
    // TB-10: Beschreibung aus dem item (List-Endpoint liefert sie mit);
    // NULL/fehlt → leeres Feld (Platzhalter 'Beschreibung …' sichtbar).
    ELEMENT["md-beschreibung"].value = item.beschreibung || "";
    ELEMENT["md-datum-edit"].hidden = true;
    ELEMENT["md-datum"].hidden = false;
    zustand.geplantDatumsWert = null;

    // TB-26b (#31): Restore-Zeile NUR im Geloeschte-Modus; Enable folgt
    // dem REAL-Datei-Flag des Listings (nicht erratbar per HEAD — der
    // #30-Serve-Guard beantwortet soft-gelöschte Einträge stets 404).
    const geloeschteModus = istGeloeschteModus();
    ELEMENT["md-restore-zeile"].hidden = !geloeschteModus;
    ELEMENT["md-restore-feld"].hidden = !geloeschteModus;
    if (geloeschteModus) {
      ELEMENT["md-restore"].textContent = TEXTE.geloeschte_knopf;
      const dateiDa = item.datei_vorhanden !== false;
      ELEMENT["md-restore"].disabled = !dateiDa;
      ELEMENT["md-restore"].title = "";
      const hinweis = ELEMENT["md-restore-hinweis"];
      hinweis.hidden = dateiDa;
      if (!dateiDa) hinweis.textContent = TEXTE.geloeschte_hinweis_datei_fehlt;
    }
  }

  /* ── Favorit-Umschaltung (TB-6; wiederverwendet von TB-27a und TB-27b) ────
     GENAU EIN Ort der Favorit-Logik: schalteFavorit postet /favorite
     (optimistisches UI, Rollback bei Fehler). Die Bedien-Brücke darunter
     flippt die Checkbox und feuert deren change-Event — der Handler
     läuft dadurch für Checkbox, Taste 'f' UND Maus-Doppelklick. */
  function schalteFavoritPerTastatur() {
    if (!aktuellerTreffer()) return; // Leerzustand: kein Blind-Toggle
    ELEMENT["md-favorit"].checked = !ELEMENT["md-favorit"].checked;
    ELEMENT["md-favorit"].dispatchEvent(new Event("change"));
  }

  ELEMENT["md-favorit"].addEventListener("change", schalteFavorit);

  async function schalteFavorit() {
    const item = aktuellerTreffer();
    if (!item) return;
    const vormals = ELEMENT["md-favorit"].checked;
    try {
      const antwort = await api(
        `/api/images/${pfadSegmenteCodiert(item.path_rel)}/favorite`, { methode: "POST" }
      );
      zustand.zustandProPfad.set(item.path_rel, {
        ...(zustand.zustandProPfad.get(item.path_rel) || {}),
        favorited: antwort.favorited,
      });
      ELEMENT["md-favorit"].checked = antwort.favorited;
      zeigeToast(antwort.favorited ? TEXTE.favorit_an : TEXTE.favorit_aus);
    } catch (fehler) {
      if (fehler.message !== "401") zeigeToast(TEXTE.aktion_fehler);
      ELEMENT["md-favorit"].checked = !vormals;
    }
  }

  /* TB-23d (#29): Mutationskette Drehung — Erfolg aktualisiert Zustand/
     Bild; im CODE-Fehlerfall NUR der Dialog (kein success-Toast, kein
     negativer Zwischenstand, kein Update von cache_buster/orientierung). */
  async function drehe(item, richtung) {
    try {
      const antwort = await api(
        `/api/images/${pfadSegmenteCodiert(item.path_rel)}/rotate`,
        { methode: "POST", bodyJson: { direction: richtung } }
      );
      item.cache_buster = antwort.cache_buster; // Glossar: Cache-Buster-Reload
      ELEMENT["bild-img"].src = bildUrl(item.path_rel, antwort.cache_buster);
      ELEMENT["md-orientierung"].textContent = `EXIF: ${antwort.new_orientation}`;
    } catch (fehler) {
      if (fehler.message === "401") return; // herichteAnmeldung regelt
      if (fehler.code) {
        zeigeExifFehlerDialog(fehler.code, item.path_rel, () => drehe(item, richtung));
        return;
      }
      zeigeToast(TEXTE.aktion_fehler);
    }
  }

  ELEMENT["dreh-buttons"].addEventListener("click", async (ereignis) => {
    const knopf = ereignis.target.closest("button[data-dreh]");
    if (!knopf || knopf.disabled) return;
    const item = aktuellerTreffer();
    if (!item) return;
    await drehe(item, knopf.dataset.dreh);
  });

  // Aufnahmedatum bearbeiten (Flag edit_capture_date): Doppelklick aufs Datum
  // macht das Feld frei; COMMIIT geschieht beim Zuklappen der Metadaten-Zone.
  ELEMENT["md-datum"].addEventListener("dblclick", () => {
    const flags = (zustand.benutzer && zustand.benutzer.flags) || {};
    if (!flags.edit_capture_date) { zeigeToast(TOOLTIP_FLAG("edit_capture_date")); return; }
    const item = aktuellerTreffer();
    if (!item) return;
    ELEMENT["md-datum"].hidden = true;
    const eingabe = ELEMENT["md-datum-edit"];
    eingabe.hidden = false;
    eingabe.value = item.taken_at ? String(item.taken_at).slice(0, 16) : "";
    eingabe.focus();
    eingabe.addEventListener("change", () => {
      zustand.geplantDatumsWert = eingabe.value;
    }, { once: true });
  });

  /* TB-23d (#29): Mutationskette Aufnahmedatum — dieselbe Fehlerregel
     wie die Drehschiene: Code-Fehler → Dialog (Retry-CTA bei
     mutation_failed), kein success-Signal, kein Zwischenstand. */
  async function speichereAufnahmedatum(item, neuerWert) {
    try {
      const antwort = await api(
        `/api/images/${pfadSegmenteCodiert(item.path_rel)}/capture-date`,
        { methode: "POST", bodyJson: { datetime: neuerWert + ":00" } }
      );
      item.taken_at = neuerWert;
      item.aufgenommen = antwort.aufgenommen || neuerWert;
      item.cache_buster = antwort.cache_buster;
      ELEMENT["bild-img"].src = bildUrl(item.path_rel, antwort.cache_buster);
      ELEMENT["md-datum"].textContent = antwort.applied;
      /* #41 Teil B: der Edit IST der OFFEN-Moment — Indikator sofort
         mitziehen (Backend hat im selben Tx das Flag gekippt). */
      zeigeDatumSyncIndikator(0);
    } catch (fehler) {
      if (fehler.message === "401") return; // herichteAnmeldung regelt
      if (fehler.code) {
        zeigeExifFehlerDialog(
          fehler.code,
          item.path_rel,
          () => speichereAufnahmedatum(item, neuerWert)
        );
        return;
      }
      zeigeToast(TEXTE.aktion_fehler);
    }
  }

  async function committiereMetadaten() {
    const eingabe = ELEMENT["md-datum-edit"];
    const item = aktuellerTreffer();
    if (!eingabe.hidden) {
      eingabe.hidden = true;
      ELEMENT["md-datum"].hidden = false;
      const neuerWert = zustand.geplantDatumsWert;
      zustand.geplantDatumsWert = null;
      if (item && neuerWert && neuerWert !== String(item.taken_at || "").slice(0, 16)) {
        const flags = (zustand.benutzer && zustand.benutzer.flags) || {};
        if (!flags.edit_capture_date) {
          zeigeToast(TOOLTIP_FLAG("edit_capture_date"));
        } else {
          await speichereAufnahmedatum(item, neuerWert);
        }
      }
    }
    ELEMENT["md-beschreibung"].blur(); // Blur = Änderungsende; Speichern via Knopf (TB-10)
  }

  /* ── TB-10: Beschreibung speichern ──────────────────────────────────────
     Eigener Knopf statt Blur-Commit: unbeabsichtigtes Wegklicken schreibt
     nichts. Leerer Text LÖSCHT (Backend-Contract: trim + leer → NULL). */
  async function speichereBeschreibung(item) {
    const knopf = ELEMENT["md-beschreibung-speichern"];
    const text = ELEMENT["md-beschreibung"].value;
    const adresse = "/api/images/"
      + pfadSegmenteCodiert(item.path_rel) + "/beschreibung";
    knopf.disabled = true; // ein Flug, ein Schreiben
    try {
      const antwort = await api(adresse, {
        methode: "POST",
        bodyJson: { text },
      });
      item.beschreibung = antwort.beschreibung; // Persistierter Wert (getrimmt)
      zeigeToast(TEXTE.beschreibung_gespeichert);
    } catch (fehler) {
      if (fehler.message !== "401") zeigeToast(TEXTE.aktion_fehler);
    } finally {
      const berechtigungen = (zustand.benutzer && zustand.benutzer.flags) || {};
      knopf.disabled = !berechtigungen.edit_description;
    }
  }

  ELEMENT["md-beschreibung-speichern"].addEventListener("click", () => {
    const berechtigungen = (zustand.benutzer && zustand.benutzer.flags) || {};
    if (!berechtigungen.edit_description) {
      zeigeToast(TOOLTIP_FLAG("edit_description"));
      return;
    }
    const item = aktuellerTreffer();
    if (item) speichereBeschreibung(item);
  });

  /* ── Gesehen markieren (Fire-and-forget, ADR-0006) ────────────────────── */

  async function markiereGesehenStill(item) {
    if (zustand.geschicktSeen.has(item.path_rel)) return;
    zustand.geschicktSeen.add(item.path_rel);
    try {
      await api(`/api/images/${pfadSegmenteCodiert(item.path_rel)}/seen`, { methode: "POST" });
      const vorher = zustand.zustandProPfad.get(item.path_rel) || {};
      zustand.zustandProPfad.set(item.path_rel, { ...vorher, seen: true });
    } catch (_) { /* still */ }
  }

  /* ── Blättern mit Wrap-around (+ Hinweis, ADR-0005) ───────────────────── */

  function aktuellerTreffer() {
    const sichtbare = sichtbareItems();
    if (!sichtbare.length) return null;
    return sichtbare[wrapIndex(zustand.index, sichtbare.length)];
  }

  function blaettere(delta, optionen = {}) {
    // TB-11a (#42): option.leise — der Slideshow-Takt blättert über
    // DIESELBEN Pfad (Auto-Schliessen, Lazy-Vorblick, Animation), aber
    // OHNE Wrap-Toast: der endlose Loop meldet seinen Wrap-Punkt nicht.
    const leise = optionen.leise === true;
    // TB-11a (#42): zentraler Pausen-Hook — JEDE Nutzer-Interaktion
    // (Wisch/Klick/Pfeil/Rad/Nachbarklick) pausiert eine laufende
    // Diaschau temporär (Weiterlaufen erst nach 20 s RUHE,
    // slideshow-logik.js). Der Takt-Advance SELBST ist KEINE Interaktion
    // (leise — sonst bremste die 20-s-Ruhe den Produktdefault 3 s aus).
    if (!leise) notiereInteraktion();
    // Auto-Schliessen der Einstellungen bei Bildwechsel (Wisch/Pfeile/
    // Nachbar-Klick) — Auswahl wird beim Schliessen committet. Metadaten
    // bleiben bewusst offen (Schliessenkreuz ist dort der Weg).
    if (document.body.classList.contains("offen-einstellungen")) {
      void schliesseZone("einstellungen");
    }
    const sichtbare = sichtbareItems();
    if (!sichtbare.length) { darstelleStreifen(false); return; }
    const laenge = sichtbare.length;
    const jetzigPosition = wrapIndex(zustand.index, laenge);
    const zielPosition = jetzigPosition + delta;

    if (delta > 0 && jetzigPosition === laenge - 1 && zielPosition >= laenge) {
      zustand.index = 0;
      if (!leise) zeigeToast(TEXTE.wrap_am_ende);
    } else if (delta < 0 && jetzigPosition === 0) {
      zustand.index = laenge - 1;
      if (!leise) zeigeToast(TEXTE.wrap_am_anfang);
    } else {
      zustand.index = wrapIndex(zielPosition, laenge);
    }

    sicherstelleVorblick(zustand.index)
      .catch(() => {})
      .finally(() => darstelleStreifen(true, delta > 0 ? "vorwaerts" : "rueckwaerts"));
  }

  /* ── TB-27a: Tastatur-Sprünge Home/End (wrap-aware) ──────────────────────
     Gleiche Vorkehrungen wie beim Blättern: offene Einstellungen committen
     sich beim Bildwechsel, Lazy-Paging über sicherstelleVorblick. Schon am
     Zielrand → KEIN Scheinsprung, sondern der jeweilige Wrap-/Randhinweis
     (Home ⟶ TEXTE.wrap_am_anfang, End ⟶ TEXTE.wrap_am_ende, Belegplan #32). */
  function springeZumRand(welcher, randHinweis) {
    if (document.body.classList.contains("offen-einstellungen")) {
      void schliesseZone("einstellungen");
    }
    const sichtbare = sichtbareItems();
    if (!sichtbare.length) { darstelleStreifen(false); return; }
    const laenge = sichtbare.length;
    const zielPosition = welcher === "start" ? 0 : laenge - 1;
    const jetzigPosition = wrapIndex(zustand.index, laenge);
    if (jetzigPosition === zielPosition) {
      zeigeToast(randHinweis); // schon dort → Wrap-/Randhinweis
      return;
    }
    zustand.index = zielPosition;
    sicherstelleVorblick(zustand.index)
      .catch(() => {})
      .finally(() => darstelleStreifen(
        true, zielPosition < jetzigPosition ? "rueckwaerts" : "vorwaerts"));
  }

  /* ── Zonen öffnen/schließen + COMMIT beim Zuklappen (ADR-0005) ────────── */

  async function oeffneZone(welche) {
    // Anmeldeseite: Garnichts klappt auf (weder Greifer noch Rand-Hotspot).
    if (document.body.classList.contains("vor-anmeldung")) return;
    // 'Alles gesehen': kein Bild → Metadaten ohne Gegenstand, nur die
    // Einstellungen reagieren.
    if (welche === "metadaten" && document.body.classList.contains("leer-gesehen")) return;
    // TB-11a (#42): Zonenöffnen ist eine Interaktion — die Diaschau
    // pausiert temporär; ist die Zone OFFEN, pausiert sie dauerhaft
    // (Entscheid in slideshow-logik.sollLaufen, node-getestet).
    notiereInteraktion();
    // User-Entscheid 2026-12-07: Paneele schliessen sich GEGENSEITIG —
    // es gibt nie zwei offene Zonen (Mobile Hoch-/Querformat wie PC);
    // gegen die Metadaten-Overlay-Deckung des Screenshot-Befunds.
    await schliesseZone(welche === "einstellungen" ? "metadaten" : "einstellungen");
    const zone = ELEMENT[welche === "einstellungen" ? "zone-einstellungen" : "zone-metadaten"];
    if (zone) zone.hidden = false;
    document.body.classList.add(welche === "einstellungen" ? "offen-einstellungen" : "offen-metadaten");
  }

  async function schliesseZone(welche) {
    const klasse = welche === "einstellungen" ? "offen-einstellungen" : "offen-metadaten";
    if (!document.body.classList.contains(klasse)) return;
    document.body.classList.remove(klasse);
    const zone = ELEMENT[welche === "einstellungen" ? "zone-einstellungen" : "zone-metadaten"];
    if (zone) zone.hidden = true;
    if (welche === "einstellungen") await committiereEinstellungen();
    else await committiereMetadaten();
  }

  /* ── TB-23b (#27): ABWÄGUNG RELOAD, ausführliche Fassung ────────────────
     Issue #27 fordert 'Sprachwechsel ohne Bilder-Reload'. Die sichtbaren
     Zonen-, Knopf- und Dropdown-Labels sind SERVERSEITIG gerendert
     (viewer.html); sie clientseitig umzukeysten wäre TB-23c-Umfang.
     Gewählter Schnitt:
     • Dynamische Texte (Toasts, Leerezustand, TEXTE-Proxy-Lookups) stehen
       CLIENTSEITIG: window.I18N.wechsle bezieht die neue JSON durch
       denselben lade()-Pfad und stellt sie SOFORT — ohne Bilder-Reload.
     • Die statischen Labels ziehen via location.reload() nach. Die BILDER
       laden dabei aus dem Browsercache (?cb= unverändert) wieder auf —
       kein Rohdaten-Sturm, der Streifen bleibt optisch derselbe.
     • Persistenzversager (401/Fehler) reloaden NICHT: Select zurück auf
       die wirksame Sprache, Sitzung bleibt im Zustand.
     • Kombinationsfall (Sprache + Filter/Album in einer Zone): die Entwürfe
       werden WIE BISHER angewandt (wirksam vor dem Neuladen), der Seitenzug
       folgt am Ende; der Boot wählt Album/Filter erneut frisch.
     Kurzfassung an der Naht unten. */

  async function committiereEinstellungen() {
    // Speichern-beim-Zurückkehren: Entwürfe wirksam machen (ADR-0005).
    // TB-26b (#31) / TB-28 (#34): Wechsel der QUELLEN-KLASSE (geloeschte /
    // privat-backend / aktive Liste) tauscht die ITEM-QUELLE — genau dann
    // (wie bei einem Albumwechsel) muss über die wähleAlbum-Naht neu
    // geladen werden, auch bei gleichem Album.
    const filter = ELEMENT["auswahl-filter"].value;
    const sortierung = ELEMENT["auswahl-sortierung"].value;
    const album = ELEMENT["auswahl-album"].value;
    // TB-23b (#27): Sprachwahl committet wie alle Einstellungen erst beim
    // Zuklappen und persistiert SOFORT (ADDITIV zu Filter/Album; Naht-
    // ABWÄGUNG RELOAD: ausführliche Fassung oberhalb dieser Funktion).
    const langAlt = document.documentElement.getAttribute("lang") || "de";
    const spracheWahl = ELEMENT["auswahl-sprache"]
      ? ELEMENT["auswahl-sprache"].value
      : langAlt;
    let spracheGespeichert = false;
    if (spracheWahl !== langAlt) {
      try {
        await api("/auth/me/sprache",
          { methode: "PUT", bodyJson: { sprache: spracheWahl } });
        spracheGespeichert = true;
      } catch (fehler) {
        if (fehler.message !== "401") zeigeToast(TEXTE.aktion_fehler);
        // Persistenz scheiterte → Select auf die wirksame Sprache zurück.
        ELEMENT["auswahl-sprache"].value = langAlt;
      }
    }
    // TB-26b (#31) / TB-28 (#34): Wechsel der QUELLEN-KLASSE (geloeschte /
    // privat-backend / aktive Liste) tauscht die ITEM-QUELLE — genau dann
    // (wie bei einem Albumwechsel) muss über die wähleAlbum-Naht neu
    // geladen werden, auch bei gleichem Album.
    const moduswechsel =
      filterQuelle(filter) !== filterQuelle(zustand.ansichtsFilter);
    const geaendert =
      filter !== zustand.ansichtsFilter ||
      sortierung !== zustand.sortierung ||
      album !== zustand.album;

    // TB-11a (#42): Filter-/Albumwechsel während der Schau stoppt sie
    // SAUBER (dokumentierte Entscheidung: besser vorhersagbar als
    // Weiterlaufen in eine neue Menge — die Pause-/Loop-Semantik gilt
    // für den Streifen, wie er beim Start stand).
    if ((geaendert || moduswechsel) && slideshowLaeuft()) stoppeSlideshow();

    if (!geaendert && !spracheGespeichert) return;

    zustand.ansichtsFilter = filter;
    zustand.sortierung = sortierung;

    if (album !== zustand.album || moduswechsel) {
      await wähleAlbum(album);
      zustand.index = 0; // Filterwechsel/Albumwechsel → erster Treffer
      zeigeToast(TEXTE.album_gewechselt);
    } else {
      zustand.index = 0; // Sprung zum ersten Treffer des neuen Filters
      darstelleStreifen(false);
      zeigeToast(TEXTE.ansicht_angewandt);
    }
    // TB-23b: Der Seitenzug geschieht NACH der Anwendung der übrigen
    // Entwürfe (kein Kartenhaus — Album/Filter sind vor dem Neuladen
    // wirksam geworden; der Boot wählt sie erneut frisch).
    if (spracheGespeichert) await rueckeSpracheNach(spracheWahl);
  }

  /* TB-23b (#27): Sofort-Wirkung — dynamische Texte OHNE Bilder-Reload
     neu beziehen (I18N.wechsle), statische Labels via location.reload()
     nachziehen (Abwägungskommentar committiereEinstellungen). */
  async function rueckeSpracheNach(sprache) {
    try {
      await window.I18N.wechsle(sprache);
    } catch (_) {
      /* Fetch-Panne: Der Reload bezieht serverseitig ohnehin neu. */
    }
    location.reload();
  }

  ELEMENT["greif-einstellungen"].addEventListener("click", () => {
    document.body.classList.contains("offen-einstellungen")
      ? schliesseZone("einstellungen") : oeffneZone("einstellungen");
  });
  ELEMENT["greif-metadaten"].addEventListener("click", () => {
    document.body.classList.contains("offen-metadaten")
      ? schliesseZone("metadaten") : oeffneZone("metadaten");
  });

  // Browser-Konzept: Maus an Ober-/Unterkante beginnt das Aufziehen.
  // User-Befund 09.12.: NUR über der PANELBREITE — dieselbe Formel wie
  // .zone in viewer.css (min(100%, max(60%, 420px)), zentriert); außerhalb
  // öffnen ausschließlich die Greifer. Bewusste Duplikat-Naht: Ändert die
  // CSS-Zonenbreite, ist die Formel HIER MITZUPFLEGEN.
  function zonenbandGrenzen() {
    const vw = innerWidth;
    const breite = Math.min(vw, Math.max(vw * 0.6, 420));
    const links = (vw - breite) / 2;
    return [links, links + breite];
  }
  document.addEventListener("mousemove", (ereignis) => {
    if (matchMedia("(max-width: 720px)").matches) return;
    const [von, bis] = zonenbandGrenzen();
    if (ereignis.clientX < von || ereignis.clientX > bis) return;
    if (ereignis.clientY <= 6) oeffneZone("einstellungen");
    if (ereignis.clientY >= innerHeight - 6) oeffneZone("metadaten");
  });

  for (const knopf of document.querySelectorAll(".zonenschliessen")) {
    knopf.addEventListener("click", () => schliesseZone(knopf.dataset.schliesst));
  }

  // Offene Zone per GEGENGESTE zuklappen (ADR-0005: „nach oben wischen
  // schließt sie“): Wischrichtung gegensätzlich zur Zone → schließen.
  for (const zoneId of ["zone-einstellungen", "zone-metadaten"]) {
    const zone = ELEMENT[zoneId];
    const zoneName = zoneId === "zone-einstellungen" ? "einstellungen" : "metadaten";
    let ab = null;
    zone.addEventListener("pointerdown", (e) => { ab = { x: e.clientX, y: e.clientY }; });
    zone.addEventListener("pointerup", (e) => {
      if (!ab) return;
      const dx = e.clientX - ab.x;
      const dy = e.clientY - ab.y;
      ab = null;
      const schliesser = zoneName === "einstellungen" ? dy < -48 : dy > 48;
      if (Math.abs(dy) > Math.abs(dx) && schliesser) schliesseZone(zoneName);
    });
  }

  /* ── Gesten: gestures.js-Erkner an DOM-Pointerevents ──────────────────── */

  const erkner = window.Gesten.erzeugeErkenner(window.Gesten.STANDARD_KONFIGURATION);

  function reichePointerWeiter(e) {
    for (const geste of erkner.feed({
      type: e.type, x: e.clientX, y: e.clientY, pointerId: e.pointerId,
    })) {
      fuehreGesteAus(geste);
    }
  }

  ELEMENT["filmstreifen"].addEventListener("pointerdown", reichePointerWeiter);
  ELEMENT["filmstreifen"].addEventListener("pointermove", reichePointerWeiter);
  ELEMENT["filmstreifen"].addEventListener("pointerup", reichePointerWeiter);
  ELEMENT["filmstreifen"].addEventListener("pointercancel", reichePointerWeiter);

  function fuehreGesteAus(geste) {
    switch (geste.richtung) {
      case "links": blaettere(1); break;   // nach links wischen → vorwärts
      case "rechts": blaettere(-1); break; // nach rechts wischen → Chronik
      case "unten":                         // nach unten → Einstellungen
        document.body.classList.contains("offen-einstellungen")
          ? schliesseZone("einstellungen") : oeffneZone("einstellungen");
        break;
      case "oben":                          // nach oben → Metadaten
        document.body.classList.contains("offen-metadaten")
          ? schliesseZone("metadaten") : oeffneZone("metadaten");
        break;
    }
  }

  // Nachbarn sind auch anklickbar (Maus-first-Anwender):
  ELEMENT["bild-links"].addEventListener("click", () => blaettere(-1));
  ELEMENT["bild-rechts"].addEventListener("click", () => blaettere(1));

  /* ── TB-27b: Maus-Bedienung (Doppelklick-Favorit, Rad-Blättern) ──────────
     Gesonderter Abschnitt (Merge-Fläche TB-27a/Tastatur: eigenständige
     Funktionen, KEINE Berührung von keydown/Dispatcher-Regionen).

     Doppelklick auf der MITTELZELLE (#bild-aktuell) = Favorit-Umschalten —
     REUSE der bestehenden TB-6-Favorit-Aktion: schalteFavorit() flippt die
     Checkbox #md-favorit und feuert deren change-Event; der eingetragene
     TB-6-Handler bleibt die EINZIGE Logikquelle für den /favorite-POST
     (Duplikatschutz). Die NACHBARZELLEN behalten ihre bestehende
     Klick-Semantik (Springen, siehe oben) — dort kein Favorit-Doppelklick.

     Doppelklick-Echos während einer Ziehbewegung (kleine Drift-Bursts unter
     der Wischerschwelle erzeugen trotzdem zweifaches click) werden über
     die AUFSUMMIERTE Pointerstrecke gegen PDMOVE abgewiesen — PDMOVE ist
     bewusst an die EXISTIERENDE Erkner-Schwelle gekoppelt
     (gestures.js-STANDARD_KONFIGURATION.verschmuepunkt), nicht eine zweite,
     driftende Zahl daneben.

     Rad: wheel-down = nächstes Bild, wheel-up = voriges. Ein Befehl pro
     DETENT (WINDELTA, test-adjustable Konstante), danach kurze Zeitbremse
     RAD_BREMSE_MS, damit Trackpad-Momentum-Batches nicht mehrere Bildwechsel
     pro Handbewegung durchlaufen. BINDEND ignoriert das Rad bei offener
     Zone (Einstellungen ODER Metadaten — deren .zoneninhalt ist scrollbar,
     CSS: overflow auto/max-height 60vh; Panel-Scroll hat Vorfahrt) und im
     Anmeldeszustand (body.vor-anmeldung).
     Rechtsklick: absichtlich UNBEHANDELT — Kontextmenü bleibt, wie bestehend. */

  const WINDELTA = 40;        // deltaY-Pixel je Rad-Rasterung (Detent)
  const RAD_BREMSE_MS = 140;  // Schaltbremse gegen Momentum-Batches
  const PDMOVE = window.Gesten.STANDARD_KONFIGURATION.verschmuepunkt;

  // Ziehstrecken-Verfolgung auf der Mittelezelle (Drag-Echo-Erkennung):
  let ziehLetztposition = null;
  let ziehStrecke = 0;
  ELEMENT["bild-aktuell"].addEventListener("pointerdown", (ereignis) => {
    ziehLetztposition = { x: ereignis.clientX, y: ereignis.clientY };
    ziehStrecke = 0;
  });
  ELEMENT["bild-aktuell"].addEventListener("pointermove", (ereignis) => {
    if (!ziehLetztposition) return;
    ziehStrecke += Math.hypot(
      ereignis.clientX - ziehLetztposition.x,
      ereignis.clientY - ziehLetztposition.y);
    ziehLetztposition = { x: ereignis.clientX, y: ereignis.clientY };
  });
  for (const art of ["pointerup", "pointercancel"]) {
    ELEMENT["bild-aktuell"].addEventListener(art, () => { ziehLetztposition = null; });
  }

  // Favorit-Toggle per Doppelklick: WEITERLEITUNG an DIE TB-6-Aktion —
  // die Brücken-function schalteFavoritPerTastatur (siehe Favorit-Block
  // oben) flippt ELEMENT["md-favorit"] und feuert change; Optimistic-Update
  // und Rollback bleiben allein im change-Handler (locate & call, NIE
  // duplicate POST).
  function beiDoppelklick() {
    // Burst-während-Drag: Summe der Zwischenbewegungen über der
    // Schwelle → das war ein Ziehen, kein Klick-Paar (wie existing threshold).
    if (ziehStrecke > PDMOVE) return;
    schalteFavoritPerTastatur();
  }
  ELEMENT["bild-aktuell"].addEventListener("dblclick", beiDoppelklick);

  // Rad-Blättern: Akkumuliert deltaY, rastet je Detent, bremst danach.
  let radRasterung = 0;
  let radLetztFeuer = 0;

  function beiMausrad(ereignis) {
    // Zone-Interlock (BINDEND): offenes Panel scrollt SELBST (.zoneninhalt,
    // overflow auto) — Panel-Scroll hat Vorfahrt vor dem Blättern.
    if (document.body.classList.contains("offen-einstellungen")) return;
    if (document.body.classList.contains("offen-metadaten")) return;
    // Anmeldescreen: kein Streifen, kein Blättern.
    if (document.body.classList.contains("vor-anmeldung")) return;

    radRasterung += ereignis.deltaY;
    if (Math.abs(radRasterung) < WINDELTA) return; // noch kein Detent voll

    // Throttle: Momentum-Batch nutdert NICHT — ein Wechsel pro Bremse.
    const jetzt = performance.now();
    if (jetzt - radLetztFeuer < RAD_BREMSE_MS) {
      radRasterung = 0; // Rest-Delta verwerfen, sauber neu rasten
      return;
    }
    radLetztFeuer = jetzt;

    const ruck = radRasterung;
    radRasterung = 0;
    blaettere(ruck > 0 ? 1 : -1); // runter → nächstes, hoch → voriges
  }
  document.addEventListener("wheel", beiMausrad, { passive: true });

  /* ── Resilienz: 'Datei fehlt' beim Blättern (User-Entscheid 2026-12-07) ──*/
  for (const id of ["bild-img", "bild-links", "bild-rechts"]) {
    ELEMENT[id].addEventListener("error", beiBildFehler);
    ELEMENT[id].addEventListener("load", beiBildLaden);
  }

  /* ── TB-27a: Tastatur-Bedienung Home/End/f/i/e ─────────────────────────── */

  // Animationsfenster (BESTEHENDER State: die rutsch-rein-Keyframe-Klassen
  // der Mittelzelle, CSS .32s): Solange der Slide läuft, nimmt 'f' nicht
  // entgegen — sonst toggle der Favorit aufs schon weggeschobene Bild.
  // animationend räumt die Klassen ab und schliesst das Fenster wieder.
  function bildwechselAnimationLaeuft() {
    return ELEMENT["bild-img"].classList.contains("rutsch-rein-links")
        || ELEMENT["bild-img"].classList.contains("rutsch-rein-rechts");
  }
  ELEMENT["bild-img"].addEventListener("animationend", () => {
    ELEMENT["bild-img"].classList.remove("rutsch-rein-links", "rutsch-rein-rechts");
  });

  document.addEventListener("keydown", (ereignis) => {
    // Interlocks (TB-27a): das bestehende Enter-Interlock (Review
    // 2026-12-07, Doppelausloesung) ist hier auf ALLE globalen Kurzbefehle
    // verallgemeinert — Guards laufen VOR jedem Dispatch.
    const fokusTag = document.activeElement?.tagName;
    const imEingabefeld = ["INPUT", "TEXTAREA", "SELECT"].includes(fokusTag);

    if (ereignis.key === "Escape") {
      // NACHTRAG (#40): Modal-OVERLAY vor den Zonen — ist der Varianten-
      // Dialog offen, räumt Escape zuerst IHN ab (denselben Schlussweg
      // wie der Abbrechen-Knopf, schliesseVariantenDialog); sonst gilt
      // bestehendes Verhalten (Zone zuklappen geht vor). Auch aus
      // Eingabefeldern heraus (bestehendes Verhalten, nur Struktur).
      if (!ELEMENT["variante-dialog"].hidden) schliesseVariantenDialog();
      else if (document.body.classList.contains("offen-einstellungen")) schliesseZone("einstellungen");
      else if (document.body.classList.contains("offen-metadaten")) schliesseZone("metadaten");
      return;
    }
    // (1) Fokus in INPUT/TEXTAREA/SELECT → KEINE globalen Kurzbefehle:
    //     nativer Feldgebrauch (Pfeile/Home/End im Text, Select-Menü,
    //     Enter in Feldern) geht immer vor.
    if (imEingabefeld) return;
    // (2) Anmeldescreen (body.vor-anmeldung): kein Streifen, kein Kontext —
    //     keine Shortcuts.
    if (document.body.classList.contains("vor-anmeldung")) return;
    // (3) ctrl/meta/alt = Browser-/OS-Kurzbefehl: weiterreichen, nichts
    //     klauen. Shift bleibt erlaubt (case-insensitive Buchstaben).
    if (ereignis.ctrlKey || ereignis.metaKey || ereignis.altKey) return;

    // (4) NACHTRAG (#40): Modal-GATE — solange der Varianten-Dialog offen
    //     ist, feuern die globalen Kurzbefehle NICHT. Gerade Pfeiltasten:
    //     der Fokus liegt auf einem Dialog-BUTTON (nicht INPUT/SELECT —
    //     der Eingabefeld-Guard greift nicht), die Tasten erreichen diesen
    //     Dispatcher und würden HINTERRÜCKS hinter dem Overlay blättern —
    //     varianteAuswahlItem wird stale und die getroffene Wahl lädt das
    //     ALTE Bild. Das FRISCHHALTEN der Wahl beim Anzeigewechsel ist
    //     bewusst NICHT der Fix (das Race sitzt beim Wechsel selbst, nicht
    //     an der Referenz) — nur EIN Gate vor dem Dispatch stoppt es
    //     zuverlässig und ohne Doppellogik in den Einzelfällen.
    if (!ELEMENT["variante-dialog"].hidden) return;

    // Ein-Zeichen-Tasten case-insensitiv (f/F, i/I, e/E); Worttasten
    // (Arrow*/Home/End/Enter) tragen ihre feste Schreibweise weiter.
    const taste = ereignis.key.length === 1 ? ereignis.key.toLowerCase() : ereignis.key;

    switch (taste) {
      case "arrowright": blaettere(1); break;
      case "arrowleft": blaettere(-1); break;
      case "home": springeZumRand("start", TEXTE.wrap_am_anfang); break;
      case "end": springeZumRand("ende", TEXTE.wrap_am_ende); break;
      case "f":
        // Favorit-Toggle (bestehende TB-6-Logik — nie dupliziert): wirkt bei
        // OFFENER Metadaten-Zone genauso (kein Konflikt); nur während eines
        // laufenden Bildwechsel-Slides nimmt er nicht entgegen.
        if (!bildwechselAnimationLaeuft()) schalteFavoritPerTastatur();
        break;
      case "i":
        // Metadaten-Zone toggle (wie der Greifer); Panel-Exklusivität und
        // leer-gesehen-Guards leben zentral in oeffneZone (ADR-0005).
        document.body.classList.contains("offen-metadaten")
          ? schliesseZone("metadaten") : oeffneZone("metadaten");
        break;
      case "e":
        // Einstellungs-Zone toggle (symmetrisch zu 'i').
        document.body.classList.contains("offen-einstellungen")
          ? schliesseZone("einstellungen") : oeffneZone("einstellungen");
        break;
      case "Enter":
        if (document.body.classList.contains("offen-einstellungen")
             && !document.getElementById("zone-einstellungen").hidden
             // Review 2026-12-07 (Doppelausloesung): Hat ein interaktives
             // Element den Fokus, aktiviert Enter dieses NATIV — die Zone
             // darf dann nicht ZUSAETZLICH schliessen. Trifft auch den
             // Fall 'beide Zonen offen, Editieren in Metadaten'.
             && !["BUTTON", "SELECT", "INPUT", "TEXTAREA"]
                  .includes(document.activeElement?.tagName)) {
          // Enter = Auswahl bestätigen (wie das Schliessen-Kreuz).
          schliesseZone("einstellungen");
        }
        break;
    }
  });

  /* ── #40 Teil 2: Herunterladen (Desktop) / Teilen (iOS) + Varianten-Dialog ─
     Die ENTSCHEIDUNGSLOGIK lebt node-getestet in share-logik.js
     (window.ShareLogik) — hier nur Verdrahtung (dünn, Hausvertrag):
     - Klick #knopf-download → ShareLogik.varianteFuer entscheidet
       Dialog (nur bei has_jpg_zwilling=1, Default-Vorschlag JPG) oder
       Direktausführung.
     - liefereDateiOderTeile: Blob vom Download-Endpoint (dasselbe Guard-
       Gatter require_download wie der Desktop-Pfad), dann navigator.share
       Level 2 mit File (kannDateiTeilen), sonst graceful Fallback auf den
       klassischen Anchor-Download mit demselben Blob (ein Datenfluss,
       zwei Austrittswege).
     - Die einmal getroffene Wahl merkt die SITZUNG: localStorage unter
       ShareLogik.SPEICHER_SCHLUESSEL ('ice.download.variante', Hauspräfix
       wie ice.theme); Räumen beim Abmelden (Hygiene, siehe unten).
     - Beschriftung: 'Teilen', wo navigator.share+canShare existieren,
       sonst 'Herunterladen' (gleiches Element, ehrliche Fähigkeit). */

  function leseVariantenWahl() {
    try {
      return localStorage.getItem(window.ShareLogik.SPEICHER_SCHLUESSEL);
    } catch (_) { return null; }
  }

  function merkeVariantenWahl(variante) {
    try {
      localStorage.setItem(window.ShareLogik.SPEICHER_SCHLUESSEL, variante);
    } catch (_) { /* Speicher verweigert → Dialog je Klick */ }
  }

  function raeumeVariantenWahlAuf() {
    try {
      localStorage.removeItem(window.ShareLogik.SPEICHER_SCHLUESSEL);
    } catch (_) { /* egal */ }
  }

  async function liefereDateiOderTeile(item, variante) {
    // NACHTRAG (#40 Quality-Review) — TRANSFERSPERRE: beide Auslöser des
    // Transfers (der Teilen-/Download-Knopf UND die Dialog-Buttons) sind
    // während des Fetch gesperrt — Doppelklicks dürfen keine PARALLELEN
    // Full-Body-Fetches starten. Gesperrt wird mit ERINNERUNG des alten
    // Disabled-Stands (der Teilen-/Download-Knopf gehorcht rechte_anwenden
    // und darf nicht blind auf enabled zurückgesetzt werden); die Freigabe
    // läuft im finally — Erfolgs- wie Fehlerpfad, auch die 401/503-
    // Frührückkehren geben sauber wieder frei.
    const sperrbar = [ELEMENT["knopf-download"], ELEMENT["variante-jpg"], ELEMENT["variante-heic"]];
    const warGesperrt = sperrbar.map((k) => k.disabled);
    sperrbar.forEach((k) => { k.disabled = true; });
    try {
      const dateiName = window.ShareLogik.dateinameFuer(item.path_rel, variante);
      const url = `/api/images/${pfadSegmenteCodiert(item.path_rel)}/download`
        + (variante ? `?variante=${variante}` : "");
      let blob = null;
      try {
        const antwort = await fetch(url);
        if (antwort.status === 401) { herichteAnmeldung(); return; }
        if (antwort.status === 503) { zeigeMedienWegDialog(); return; }
        if (!antwort.ok) throw new Error(`HTTP ${antwort.status}`);
        blob = await antwort.blob();
      } catch (_) {
        zeigeToast(TEXTE.aktion_fehler);
        return;
      }
      const datei = new File([blob], dateiName, { type: blob.type });
      if (window.ShareLogik.kannDateiTeilen(navigator, datei)) {
        try {
          await navigator.share(
            window.ShareLogik.teilenPayload(datei, dateiName));
          return;
        } catch (fehler) {
          if (fehler && fehler.name === "AbortError") return; // bewusst abgebrochen
          // Sonst (Teilblatt scheitert) ruhig in den Fallback durchfallen.
        }
      }
      const objektUrl = URL.createObjectURL(blob);
      const anker = document.createElement("a");
      anker.href = objektUrl;
      anker.download = dateiName;
      document.body.appendChild(anker);
      anker.click();
      anker.remove();
      setTimeout(() => URL.revokeObjectURL(objektUrl), 5000);
    } finally {
      sperrbar.forEach((k, i) => { k.disabled = warGesperrt[i]; });
    }
  }

  let varianteAuswahlItem = null;

  // NACHTRAG (#40 Quality-Review) — ABBRUCHWEG: der Dialog bekommt einen
  // 'Abbrechen'-Knopf und einen Escape-Zweig, beide fahren DIESEN EINEN
  // Schlussweg (keine Doppellogik zweier Versteck-Blockweisen). Er
  // verwirft die laufende Wahl OHNE Merkung und OHNE Transfer und gibt
  // den Fokus an den Auslöser zurück — knopf-download ist dabei der
  // EINZIGE Auslöser des Dialogs ('Teilen' wie 'Herunterladen' tragen
  // denselben Knopf, siehe beschrifteTeilenOberflaeche). Konsistent zum
  // exif-fehler-dialog (versteckt + Zustand räumen), plus Fokus-Rückkehr,
  // weil die Interaktion von diesem Knopf ausging.
  function schliesseVariantenDialog() {
    ELEMENT["variante-dialog"].hidden = true;
    varianteAuswahlItem = null;
    ELEMENT["knopf-download"].focus();
  }

  ELEMENT["variante-abbrechen"].addEventListener("click", schliesseVariantenDialog);

  ELEMENT["knopf-download"].addEventListener("click", () => {
    const item = aktuellerTreffer();
    if (!item || ELEMENT["knopf-download"].disabled) return;
    const wahl = window.ShareLogik.varianteFuer(
      !!item.has_jpg_zwilling, leseVariantenWahl());
    if (wahl.dialog) {
      varianteAuswahlItem = item;
      ELEMENT["variante-dialog"].hidden = false;
      ELEMENT["variante-jpg"].focus(); // Default-Vorschlag JPG
      return;
    }
    void liefereDateiOderTeile(item, wahl.variante);
  });

  for (const [id, variante] of [["variante-jpg", "jpg"], ["variante-heic", "heic"]]) {
    ELEMENT[id].addEventListener("click", () => {
      ELEMENT["variante-dialog"].hidden = true;
      const item = varianteAuswahlItem;
      varianteAuswahlItem = null;
      merkeVariantenWahl(variante); // bindend: Wahl gilt Pro SITZUNG
      if (item) void liefereDateiOderTeile(item, variante);
    });
  }

  function beschrifteTeilenOberflaeche() {
    ELEMENT["knopf-download"].textContent =
      window.ShareLogik.istShareFaehig(navigator)
        ? TEXTE.teilen_knopf
        : TEXTE.download_knopf;
    ELEMENT["variante-frage"].textContent = TEXTE.variante_frage;
    ELEMENT["variante-jpg"].textContent = TEXTE.variante_jpg;
    ELEMENT["variante-heic"].textContent = TEXTE.variante_heic;
    ELEMENT["variante-abbrechen"].textContent = TEXTE.variante_abbrechen;
  }

  /* ── Einstellungs-Extraaktionen (Profil, Privat, Abmelden) ────────────── */

  ELEMENT["knopf-profil"].addEventListener("click", () => {
    const info = ELEMENT["profil-info"];
    info.hidden = false;
    info.textContent = zustand.benutzer
      ? `${zustand.benutzer.email} · Gerät: ${zustand.benutzer.device_label}`
      : "Nicht angemeldet.";
  });

  // Privat-Toggle jetzt als Checkbox im Metadaten-Panel (User-Entscheid
  // 2026-12-07); Pfad-Identität via Segment-Codierung wie beim Favoriten.
  ELEMENT["md-privat"].addEventListener("change", async () => {
    const item = aktuellerTreffer();
    if (!item) { ELEMENT["md-privat"].checked = false; return; }
    const setzePrivat = ELEMENT["md-privat"].checked;
    const vormals = !setzePrivat;
    try {
      await api(`/api/images/${pfadSegmenteCodiert(item.path_rel)}/private`, {
        methode: setzePrivat ? "POST" : "DELETE",
      });
      zustand.privatGemerkte[setzePrivat ? "add" : "delete"](item.path_rel);
      zustand.zustandProPfad.set(item.path_rel, {
        ...(zustand.zustandProPfad.get(item.path_rel) || {}),
        privat: setzePrivat,
        /* Markierer-Anzeige SOFORT mitschwenken (F2): eigene Markierung
           zeigt den eigenen Namen (selbes Wissen, das der State liefert),
           Lösen versteckt die Zeile. */
        privat_von: setzePrivat
          ? (zustand.benutzer && zustand.benutzer.email) || null
          : null,
      });
      zeigeToast(setzePrivat ? TEXTE.privat_setzen_ok : TEXTE.privat_loesen_ok);
    } catch (fehler) {
      if (fehler.message !== "401") zeigeToast(TEXTE.aktion_fehler);
      ELEMENT["md-privat"].checked = vormals; // Bestand zurücksetzen
    }
  });

  // TB-26b (#31): Restore-Aktion (Metadaten-Zone, Favorit/Privat-Muster —
  // Bildaktionen leben hier, Ansichtskontext in der Einstellungszone).
  // POST auf den ID-erhaltenden Backendkanal (#31; UPDATE deleted_at=NULL,
  // Marks bleiben an images.id bestehen). Danach verlässt der Eintrag die
  // Geloeschte-Sicht SOFORT über die BESTEHENDE Resilienz-Naht
  // (entferneFehlendesUndBaueNeu: Entfernen + Neuaufbau + Indexkorrektur
  // — GENAU EIN Umbau-Ort, keine Duplikatlogik).
  ELEMENT["md-restore"].addEventListener("click", async () => {
    const item = aktuellerTreffer();
    if (!item || ELEMENT["md-restore"].disabled) return;
    try {
      await api(
        `/api/albums/${encodeURIComponent(item.album)}/restore/${pfadSegmenteCodiert(item.path_rel)}`,
        { methode: "POST" },
      );
      zeigeToast(TEXTE.geloeschte_wiederherstellen_ok);
      entferneFehlendesUndBaueNeu(item.path_rel);
    } catch (fehler) {
      if (fehler.message !== "401") zeigeToast(TEXTE.aktion_fehler);
    }
  });

  ELEMENT["knopf-abmelden"].addEventListener("click", async () => {
    // TB-11a (#42): Timer-Hygiene — nach Abmelden läuft kein Takt mehr.
    stoppeSlideshow();
    // #40 Teil 2: Pro-Sitzung-Merkung der Variantenwahl stirbt mit der
    // Sitzung (bindender Grilling-Entscheid, 'PRO SITZUNG gemerkt').
    raeumeVariantenWahlAuf();
    await fetch("/auth/logout", { method: "POST" }).catch(() => {});
    zeigeToast(TEXTE.abgemeldet);
    /* Punkt-Fix F8 (User-Finding 10.12. III): Vor dem Reload die
       Anmeldefelder LEEREN — der Browser restauriert sonst beim
       Neuaufbau E-Mail und (verbrauchten) Code aus seiner
       Formular-Wiederherstellung und die Maske startet schmutzig. */
    ELEMENT["dev-email"].value = "";
    ELEMENT["einloesung-code"].value = "";
    setTimeout(() => location.reload(), 700);
  });

  /* ── Leerzustand & Dev-Anmeldung (ehrlicher Feature-Gate-Fallback) ────── */

  function zeigeLeerzustand(text, titel) {
    if (medienWegGezeigt) return; // Medien-OK-Dialog hat Vorrang (kein Überschreiben)
    ELEMENT["leerzustand-text"].textContent = text;
    // Titel zustandsabhängig: 'Kein Bild im Streifen' passt nicht zur Anmeldung.
    ELEMENT["leerzustand-titel"].textContent = titel || "Kein Bild im Streifen";
    ELEMENT["leerzustand"].hidden = false;
    // Steuerung KLAR sichtbar im ehrlichen Leerzustand (User-Befund 09.12.,
    // Filter-leer z. B. privat-Sicht ohne Treffer): sonst gibt es keinen
    // intuitiven Griff zurück in die Einstellzone. Zentrale Quelle statt
    // nur dem 'ungesehen'-Zweig — Rücknahme zentral in zeigeLeerzustandAus.
    document.body.classList.add("leer-gesehen");
    // Diagnostik (Prototyp): NUR mit ?debug=1 in der URL sichtbar —
    // regular Nutzer sehen hier keinen Stack (User-Beschluss 2026-12-06:
    // "Ich habe die Versions-Nummer erwartet" → die steht im Badge unten).
    if (!new URLSearchParams(location.search).has("debug")) return;
    let spur = document.getElementById("leerzustand-spur");
    if (!spur) {
      spur = document.createElement("pre");
      spur.id = "leerzustand-spur";
      spur.style.cssText = "font-size:10px;color:#888;text-align:left;max-height:8em;overflow:auto;white-space:pre-wrap";
      ELEMENT["leerzustand"].appendChild(spur);
    }
    spur.textContent = "AUFRUF " + new Date().toISOString().slice(11, 23) +
      "\n" + (new Error().stack || "?").split("\n").slice(1, 5).join("\n");
  }
  function zeigeLeerzustandAus() {
    ELEMENT["leerzustand"].hidden = true;
    document.body.classList.remove("leer-gesehen");
    const spur = document.getElementById("leerzustand-spur");
    if (spur) spur.textContent = "";
  }

  /* ── Spec-Ergaenzung 10.12.: Zustandsmaschine der Anmeldemaske ────────
     Ablehnung ist keine Sackgasse mehr: /dev/login antwortet bewusst
     404 OHNE Rueckschluss (dev_login.py); die Maske erkuendet daraufhin
     selbst den Folgeschritt (POST /auth/anmeldestatus) und enthüllt
     GENAU den naechsten — Antrag-Knopf an Stelle von Anmelden
     ('unbekannt'), Haengig-Meldung ('haengig'), Code-Zeile ('freigabe').
     Der fruehere devlogin_aus-Leerzustand entfaellt: auch mit
     ausgeschaltetem Dev-Gate bleibt die Maske voll bedienbar. */

  function stelleMaskezustand(name) {
    /* Zentrale Sichtbarkeits-Schaltung (Hausregel: EINE Stelle). */
    ELEMENT["zugang-antrag"].hidden = name !== "beantragen";
    ELEMENT["einloesung-zeile"].hidden = name !== "code";
    ELEMENT["anmelden-knopf"].hidden = name !== "grund";
  }

  function meldeMaske(key) {
    ELEMENT["anmeldung-meldung"].textContent = TEXTE[key];
    ELEMENT["anmeldung-meldung"].hidden = false;
  }

  async function erkundeAnmeldestatus(email) {
    try {
      const antwort = await fetch("/auth/anmeldestatus", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      if (antwort.ok) {
        const korpus = await antwort.json().catch(() => ({}));
        if (korpus.status === "haengig") {
          stelleMaskezustand("grund");
          meldeMaske("antrag_haengig");
          return;
        }
        if (korpus.status === "freigabe") {
          stelleMaskezustand("code");
          /* Punkt-Fix F8 (User-Finding 10.12. III): die Code-Zeile wird
             frisch GELEERT, bevor sie erscheint — der Browser-Restore
             (autocomplete one-time-code + Reload) kann sonst den
             VERBRAUCHTEN Code eines anderen Kontos hereinreichen,
             der bei voller Breite automatisch abgeschickt würde. */
          ELEMENT["einloesung-code"].value = "";
          ELEMENT["einloesung-code"].focus();
          return;
        }
      }
    } catch (_) {
      // Netzwerk → wie 'unbekannt' behandeln: der Antrag bleibt der Weg.
    }
    stelleMaskezustand("beantragen");
  }

  ELEMENT["dev-anmeldung"].addEventListener("submit", async (ereignis) => {
    ereignis.preventDefault();
    /* Code-Kontext: Enter im Code-Feld löst direkt ein (der Regelweg
       läuft ohne jeden Klick über den input-Listener unten). */
    if (!ELEMENT["einloesung-zeile"].hidden) {
      rufePruefung(false);
      return;
    }
    const email = ELEMENT["dev-email"].value.trim();
    if (!email) return;
    ELEMENT["anmeldung-meldung"].hidden = true;
    ELEMENT["anmeldung-meldung"].textContent = "";
    try {
      const antwort = await fetch("/dev/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      if (antwort.ok) { location.reload(); return; }
    } catch (_) {
      zeigeLeerzustand(TEXTE.aktion_fehler);
      return;
    }
    await erkundeAnmeldestatus(email);
  });

  /* ── Spec-6c/T1 (User-Design 10.12.): Antrag — nur im Zustand
     'beantragen' sichtbar; Erfolg bestätigt und kehrt in den Grund-
     zustand zurück (der nächste Anmelde-Versuch erfährt 'haengig'). */
  ELEMENT["zugang-antrag"].addEventListener("click", async () => {
    const email = ELEMENT["dev-email"].value.trim();
    if (!email) return;
    ELEMENT["zugang-antrag"].disabled = true;
    try {
      const antwort = await fetch("/auth/request-access", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      if (antwort.ok) {
        /* Idempotenz-Vertrag: 'pending' (frisch) vs 'haengig' (lag
           schon vor) — der Bestätigungstext folgt der Wahrheit. */
        const korpus = await antwort.json().catch(() => ({}));
        stelleMaskezustand("grund");
        meldeMaske(korpus.status === "haengig"
          ? "antrag_haengig" : "antrag_erfolg");
        return;
      }
    } catch (_) {
      // Netzwerkstörung → gleiche ehrliche Meldung wie 4xx/5xx.
    } finally {
      ELEMENT["zugang-antrag"].disabled = false;
    }
    meldeMaske("antrag_fehler");
  });

  /* ── Spec-Ergaenzung 10.12.: Einlösen ohne Zusatzklick ────────────────
     Auto-Weiter, sobald die volle Codebreite erreicht ist
     (EINLOESE_CODE_LAENGE — vom Nagel gegen security.generate_invite_
     code abgeglichen); Enter deckt Teileingaben explizit ab. Kein
     Geraetefeld: devices.label entsteht GERÄTESEITIG via geraeteLabel
     (TB-46: „OS · Browser"), kein Input in der Maske.
     Misserfolg (401/410/403/Netz) → ehrliche Meldung, Feld bleibt. */

  const EINLOESE_CODE_LAENGE = 16;

  /* ── TB-46 (#46): Gerätelabel „OS · Browser" ────────────────────────────
     Reine Funktion (testbar ohne Browser); UA-Parsen CLIENT-seitig —
     das Label entsteht am Gerät, der Server speichert es ROH (Payload
     der einloesung-Meldung ebenso). KASKADEN-ORDNUNG bindend: Android
     VOR Linux (Android-UAs enthalten „Linux"), Edge/Opera VOR dem
     Chrome-Token (deren UAs enthalten „Chrome"), Safari nur mit
     Version/+ ohne Chrome-Token. BESTAND bleibt unangetastet — nur
     NEU generierte Labels (Einlösen) tragen das kombinierte Format;
     Rückfälle: navigator.platform-getrimmt, dann „Geraet". */
  function geraeteLabel(ua, plattform) {
    const text = String(ua || "");
    const system = /Android/i.test(text) ? "Android"
      : /(iPhone|iPad|iPod)/i.test(text) ? "iOS"
      : /Windows/i.test(text) ? "Windows"
      : /Mac OS X/i.test(text) ? "macOS"
      : /CrOS/i.test(text) ? "ChromeOS"
      : /Linux/i.test(text) ? "Linux"
      : (String(plattform || "").trim() || "Geraet");
    const programm = /Edg\//.test(text) ? "Edge"
      : /OPR\//.test(text) ? "Opera"
      : /SamsungBrowser/.test(text) ? "Samsung Internet"
      : /Firefox\//.test(text) ? "Firefox"
      : /Chrome\//.test(text) ? "Chrome"
      : /Version\/.+Safari/.test(text) ? "Safari"
      : "";
    return programm ? `${system} · ${programm}` : system;
  }

  /* Ergaenzung 10.12. II (Orakel-Schutz): Eingaben UNTER der Arbeits-
  breite werden NICHT sofort abgewiesen — bewusste Pause, danach
  derselbe Fehlhinweis wie bei langer Falscheingabe. Kein Hinweis
  irgendwo nennt die Breite; das Feld schneidet Paste-Overlaufe
  lautlos auf die Arbeitsbreite. */
  const EINLOESE_VERZOEGEUNG_MS = 5000;

  async function pruefeCodeEingabe(ueber_eingabe) {
    if (pruefeCodeEingabe.laeuft) return;
    const code = ELEMENT["einloesung-code"].value.trim()
      .slice(0, EINLOESE_CODE_LAENGE);
    if (!code) return;
    if (code.length < EINLOESE_CODE_LAENGE && ueber_eingabe) {
      // Kurze Eingabe (z. B. Enter mit '1234'): kein sofortiger Fehler —
      // erst ruhig ~5 s wirken lassen, dann derselbe Fehlweg wie sonst.
      pruefeCodeEingabe.laeuft = true;
      await new Promise((f) =>
        setTimeout(f, EINLOESE_VERZOEGEUNG_MS));
      pruefeCodeEingabe.laeuft = false;
    }
    if (code.length < EINLOESE_CODE_LAENGE) return;
    pruefeCodeEingabe.laeuft = true;
    try {
      const antwort = await fetch("/auth/redeem", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code,
          label: geraeteLabel(navigator.userAgent, navigator.platform)
            .slice(0, 60),
        }),
      });
      if (antwort.ok) {
        location.reload();
        return;
      }
    } catch (_) {
      // Netzwerkstörung → gleiche ehrliche Meldung wie 4xx/5xx.
    } finally {
      pruefeCodeEingabe.laeuft = false;
    }
    meldeMaske("einloesung_fehler");
    ELEMENT["einloesung-code"].select();
  }

  function rufePruefung(flotte) {
    if (ELEMENT["einloesung-code"].value.trim()
      .length >= EINLOESE_CODE_LAENGE) {
      pruefeCodeEingabe(false);
    } else if (!flotte) {
      // Nur explizite Aktion (Enter) triggert den Kurzcode-Weg; das
      // nackte Tippen bleibt stockstill (kein Breiten-Orakel).
      pruefeCodeEingabe(true);
    }
  }

  ELEMENT["einloesung-code"].addEventListener("input", () => {
    rufePruefung(true);
  });

  function herichteAnmeldung() {
    zustand.benutzer = null;
    // TB-11a (#42): Session-Tod räumt den Slideshow-Takt mit ab —
    // nichts läuft nach Stopp/Logout (bindende Timer-Hygiene).
    stoppeSlideshow();
    rechte_anwenden();
    // Anmeldeseite: Greifer ausblenden (Zonen/Navigation ohne Session sinnlos),
    // doch im Leerzustand 'Alles gesehen' bleiben sie bewusst erreichbar.
    document.body.classList.add("vor-anmeldung");
    zeigeLeerzustand(TEXTE.leer_anmeldung, TEXTE.anmeldung_titel);
    ELEMENT["dev-anmeldung"].hidden = false;
    // Spec-Ergaenzung 10.12. (Progressiv-Enthuellung): sauber in den
    // Grundzustand zurück — kein Zustand eines Vor-Besuchs erbt.
    stelleMaskezustand("grund");
    ELEMENT["anmeldung-meldung"].hidden = true;
    ELEMENT["anmeldung-meldung"].textContent = "";
  }

  /* ── TB-26b (#31): Ansichtsoption 'Nur Geloeschte' ──────────────────────
     Serverseitig nur für Admins gerendert (routes_web ist_admin); das
     LEERE Template-Label wird hier nach dem i18n-Bootstrap beschriftet
     (TB-23a-Mechanik — kein hardcoded-DE-Literal im Template). */

  function beschrifteGeloeschteOption() {
    const option =
      ELEMENT["auswahl-filter"]?.querySelector('option[value="geloeschte"]');
    if (option) option.textContent = TEXTE.filter_geloeschte;
  }

  /* ── TB-28 (#34): Ansichtsoption 'Nur private' ──────────────────────────
     Serverseitig nur für Admin ODER Flag mark_private gerendert
     (routes_web.filter_privat_verfuegbar, TB-26b-Muster); das LEERE
     Template-Label wird hier nach dem i18n-Bootstrap beschriftet
     (TB-23a-Mechanik — kein hardcoded-DE-Literal im Template). */

  function beschriftePrivatOption() {
    const option =
      ELEMENT["auswahl-filter"]?.querySelector('option[value="privat"]');
    if (option) option.textContent = TEXTE.filter_privat;
  }

  /* ── POLISH 0.8: Admin-Einstiege + OK-Knopf beschriften ─────────────────
     TB-19a-TODO gelöst: die Panel-Link-Labels kommen aus admin.nav.zum_panel,
     der OK-Knopf aus ansicht.ok (beide Keys in allen vier Sprachdateien).
     Die Leerzustand-Variante trägt ihren Template-Text als Fallback vor der
     i18n-Ladung; der Einstellungs-Link startet leer und wird hier gesetzt. */

  function beschrifteAdminEinstiege() {
    for (const id of ["leerzustand-panel-link", "einstellungen-panel-link"]) {
      const link = ELEMENT[id];
      if (link) link.textContent = window.I18N.t("admin.nav.zum_panel");
    }
    const okKnopf = ELEMENT["zonenschliessen-einstellungen-ok"];
    if (okKnopf) {
      okKnopf.textContent = TEXTE.ansicht_ok;
      okKnopf.setAttribute("aria-label", TEXTE.ansicht_ok);
    }
  }

  /* ── Spec 6c / T1 (+ Finding 10.12.): Anmeldemaske beschriften ────────
     Vor der Anmeldung kennt der Server die Sprache NICHT — die Resolver-
     Kette (Issue #26) fällt da auf Accept-Language (Browser-Sprache)
     zurück, und das FE lädt genau diese Datei. Hier werden ALLE Masken-
     Texte über den Bootstrap geführt: Anmelden-Knopf + E-Mail-Label
     (waren von jeher hartkodiert DE) und der Antrags-Knopf samt
     Vorausschau (title/aria-label) — Template-Texte bleiben Fallback
     für den Moment vor dem Nachladen. */
  function beschrifteZugangAntrag() {
    ELEMENT["anmelden-knopf"].textContent = TEXTE.anmeldung_knopf;
    ELEMENT["anmeldung-email-label"].textContent =
      TEXTE.anmeldung_email_label;
    ELEMENT["zugang-antrag"].textContent = TEXTE.antrag_knopf;
    ELEMENT["zugang-antrag"].title = TEXTE.antrag_absatz;
    ELEMENT["zugang-antrag"].setAttribute("aria-label", TEXTE.antrag_absatz);
    // Code-Zeile (erscheint erst im Zustand 'freigabe', Nagel-artig
    // schmal: nur das Label, kein Extra).
    ELEMENT["einloesung-code-label"].textContent =
      TEXTE.einloesung_code_label;
  }

  /* ── TB-11a (#42): filmbandgebundene Diaschau ──────────────────────────
     FRONTEND-only (KEIN neuer Backend-Endpoint): Ein setTimeout-Takt
     blättert im AKTUELLEN gefilterten Filmstreifen vorwärts — über die
     EXISTIERENDE Mechanik (blaettere → wrapIndex/sicherstelleVorblick/
     darstelleStreifen), Loop ENDLOS: am Streifenende wieder vorn, KEIN
     Toast am Loop-Punkt (blaettere leise-Option). Stopp-Klick beendet
     ENDGÜLTIG; RESTART beginnt vorne im Takt.

     Entscheide (dokumentiert):
     - Filter-/Albumwechsel DURING Show stoppt SAUBER (Naht oben in
       committiereEinstellungen) — vorhersagbar statt Weiterlaufen in
       eine neue Menge.
     - Jede NUTZER-Interaktion pausiert TEMPORÄR: notiereInteraktion()
       wird aus blaettere() (nicht-leise = Nutzerpfad; der eigene
       Takt-Advance zählt bewusst NICHT — sonst bremste die 20-s-Ruhe
       den Dauer-Select aus) und oeffneZone() gespeist; Weiterlaufen
       erst nach PAUSE_MS = 20 s RUHE. OFFENE Zone pausiert DAUERHAFT
       bis zum Schliessen. Beide Entscheidungen leben als reine
       Prädikate in slideshow-logik.js (node-getestet,
       test_slideshow_logik.py).
     - TIMER-HYGIENE: GENAU EIN Handle (setTimeout-Kette, kein
       setInterval) — starteSlideshow kehrt bei laufender Schau sofort
       zurück (kein Doppelinterval); stoppeSlideshow räumt das Handle
       ab; Stopp/Logout/Session-Tod räumen nach (Naht unten).
     - KEINE Persistenz über Reload (Session-Scope, kein Storage).
     - RUNTIME-PROOF-NAHT: Takt und Pausenruhe sind im Test-Harness per
       Data-Attribut ablesbar (body.dataset.slideshowTickMs /
       body.dataset.slideshowPauseMs); PRODUKTDEFAULT bleibt der
       Dauer-Select (3 s) bzw. die bindende 20-s-Ruhe. */

  const SLIDESHOW_LOGIK = window.SlideshowLogik; // reine Prädikate
  let slideshowTimer = null;                     // EIN Handle, keine Zwei
  let slideshowLetzteInteraktionMs = null;

  function notiereInteraktion() {
    slideshowLetzteInteraktionMs = performance.now();
  }

  function slideshowZoneOffen() {
    return document.body.classList.contains("offen-einstellungen")
        || document.body.classList.contains("offen-metadaten");
  }

  function slideshowDauerMs() {
    const override = Number(document.body.dataset.slideshowTickMs);
    if (Number.isFinite(override) && override > 0) return override;
    return SLIDESHOW_LOGIK.dauerMs(ELEMENT["auswahl-slideshow-dauer"].value);
  }

  function slideshowPauseMs() {
    const override = Number(document.body.dataset.slideshowPauseMs);
    if (Number.isFinite(override) && override > 0) return override;
    return SLIDESHOW_LOGIK.PAUSE_MS;
  }

  function slideshowLaeuft() {
    return slideshowTimer !== null;
  }

  function slideshowPlaneTakt(verzoegerungMs) {
    slideshowTimer = setTimeout(slideshowTakt, verzoegerungMs);
  }

  function starteSlideshow() {
    if (slideshowLaeuft()) return; // KEIN Doppelinterval (Timer-Hygiene)
    slideshowLetzteInteraktionMs = null; // frischer Lauf, keine Alt-Interaktion
    ELEMENT["knopf-slideshow"].textContent = TEXTE.slideshow_stopp;
    ELEMENT["knopf-slideshow"].setAttribute("aria-pressed", "true");
    slideshowPlaneTakt(0); // erster Takt SOFORT (kein Warten auf die Dauer)
  }

  function stoppeSlideshow() {
    if (slideshowTimer !== null) {
      clearTimeout(slideshowTimer);
      slideshowTimer = null;
    }
    slideshowLetzteInteraktionMs = null;
    ELEMENT["knopf-slideshow"].textContent = TEXTE.slideshow_start;
    ELEMENT["knopf-slideshow"].setAttribute("aria-pressed", "false");
  }

  function slideshowTakt() {
    slideshowTimer = null; // Handle tilgen — die Kette plant neu oder endet
    const weiter = SLIDESHOW_LOGIK.sollLaufen(
      slideshowLetzteInteraktionMs,
      slideshowZoneOffen(),
      false, // dieser Takt läuft nur, WENN die Schau läuft — Stopp räumt
      performance.now(),
      slideshowPauseMs(),
    );
    if (!weiter) {
      // Temporäre Pause (Interaktion) oder offene Zone: ruhig weiterticken
      // und die Entscheidung NEU fragen (Halbtakt-Herzschlag).
      slideshowPlaneTakt(Math.min(500, slideshowDauerMs()));
      return;
    }
    if (!aktuellerTreffer()) {
      // Leerer Streifen (Album leer / Filter frisch): sauberer Stopp
      // statt stiller Leerlauf — Stopp-Klick-Semantik.
      stoppeSlideshow();
      return;
    }
    blaettere(1, { leise: true }); // endloser Loop OHNE Wrap-Toast
    slideshowPlaneTakt(slideshowDauerMs());
  }

  // User-Befund 09.12.: Der Start legt SOFORT los — solange die
  // Einstellungen-Zone offen war, hielt sollLaufen() die Schau dauerhaft
  // an und es brauchte den zusätzlichen OK-Klick. Der Start-Klick zieht
  // offene Zonen SELBST zu (klassische Schließen-Naht, committiert
  // Entwürfe) und startet DANACH: ein Klick, keine Extra-OK-Hürde.
  ELEMENT["knopf-slideshow"].addEventListener("click", async () => {
    if (slideshowLaeuft()) {
      stoppeSlideshow();
      return;
    }
    if (document.body.classList.contains("offen-metadaten")) {
      await schliesseZone("metadaten");
    }
    if (document.body.classList.contains("offen-einstellungen")) {
      await schliesseZone("einstellungen");
    }
    starteSlideshow();
  });

  function beschrifteSlideshow() {
    // Label per i18n (Template-Text nur Fallback vor der Sprachdatei);
    // der Lauf-Zustand schaltet zwischen slideshow.stopp/start um.
    ELEMENT["knopf-slideshow"].textContent = TEXTE.slideshow_start;
    ELEMENT["knopf-slideshow"].setAttribute("aria-pressed", "false");
    ELEMENT["knopf-slideshow"].title = "";
    const dauer = ELEMENT["auswahl-slideshow-dauer"];
    if (dauer) {
      dauer.setAttribute("aria-label", TEXTE.slideshow_dauer_label);
      dauer.title = TEXTE.slideshow_dauer_label;
    }
  }

  /* ── Boot ─────────────────────────────────────────────────────────────── */

  starteTheme();

  (async function boot() {
    try {
      // TB-23a: aktive Sprachdatei vor den ersten TEXTE-Lookups abwarten
      // (i18n.js startet das Nachladen beim Parsen; fehlschlagende Datei
      // degradiert bewusst auf sichtbare Keys statt zu sterben).
      await window.I18N.bereit;
    } catch (_) {
      // Sprachdatei nicht geladen (offline/Fehler): Texte zeigen Keys.
    }
    // POLISH 0.8: Admin-Einstiege + OK-Knopf beschriften (nach i18n-Bereitschaft).
    beschrifteAdminEinstiege();
    // Spec 6c / T1: Zugangs-Antrag beschriften (nach i18n-Bereitschaft).
    beschrifteZugangAntrag();
    // TB-11a (#42): Slideshow-Knopf + Dauer-Select beschriften (i18n).
    beschrifteSlideshow();
    // #40 Teil 2: Download-/Teilen-Knopf (Fähigkeit-ehrlich) + Varianten-
    // Dialog beschriften (nach i18n-Bereitschaft, TB-23a-Mechanik).
    beschrifteTeilenOberflaeche();
    try {
      zustand.benutzer = await api("/auth/me");
    } catch (_) {
      return; // herichteAnmeldung() hat die Oberfläche bereits aufgebaut
    }
    try {
      rechte_anwenden();
      beschrifteGeloeschteOption();
      beschriftePrivatOption();
      if (!(await ladeAlben())) return;
      const gewuenschteAlbum = new URLSearchParams(location.search).get("album");
      // User-Befund 'hakelige Anmeldung': Auswahl aus alter Sitzung konnte
      // auf ein inzwischen LEERES Album zeigen. Boot wählt daher das erste
      // Album MIT Bildern; gewünschtes Album nur, wenn es nicht leer ist.
      const ersteMitBilder = zustand.alben.find(a => a.image_count > 0);
      const basisAlbum = (ersteMitBilder || zustand.alben[0]).album;
      const startAlbum = zustand.alben.some(
        a => a.album === gewuenschteAlbum && a.image_count > 0)
        ? gewuenschteAlbum
        : basisAlbum;
      ELEMENT["auswahl-album"].value = startAlbum;
      ELEMENT["auswahl-filter"].value = zustand.ansichtsFilter;
      ELEMENT["auswahl-sortierung"].value = zustand.sortierung;
      await wähleAlbum(startAlbum);
    } catch (fehler) {
      // Review-Befund: bisher endete jede Störung nach /auth/me (Netzwerk,
      // 500, 401-Durchwurf) als unbehandelte Rejection — UI blieb stumm leer.
      console.error("Boot-Fehler:", fehler);
      zeigeLeerzustand(TEXTE.aktion_fehler);
    }
  })();
})();
