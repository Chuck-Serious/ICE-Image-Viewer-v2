# Handoff-Abschluss 08.12.2026 (Abend, nach Welle 6a) — Sessions-Ende

**Zweck:** Fortsetzungsreferenz für 09.12. — löst die überholten Stellen des
Desktop-Reports `2026-12-08-handover-nach-welle6a.md` (@`1a6a7e5`) ab, ohne
ihn zu schreddern: Sein statistischer Rahmen (Abschnitt 1/2) und seine
⚠︎-Liste (Abschnitt 4) bleiben wertvoll, sein Stand ist aber veraltet.

## Abweichungen zum Desktop-Report (alle verifiziert 08.12. spät)

| Behauptung Desktop-Report | Ist-Stand jetzt |
|---|---|
| develop @ `ea83207`, Suite 343/5 | **develop @ `2c14b53`, Suite 410/5**, gepusht, 0 Dirty |
| #42 uncommitted in `~/ice-slide` | **#42 integriert, gepusht, live am Dauerstand** |
| „Morgen zuerst #42-Merge" | erledigt (heute abend) |
| Worktrees offen | alle 5 Branches in develop, Worktrees entfernten sich (Untersstand s.u.) |

Fünf frisch entfernte lokale Worktrees nach Branch-Abgleich (Branches bleiben
auf origin): `ice-tb7b`, `ice-tb19d`, `ice-tb23d`, `ice-polish`, `ice-slide`.

## Was heute geschah (chronologisch kompakt)

1. **Welle 5 integriert** (#37 EXIF-Readout via Ingest-Spalte `aufgenommen`,
   #22 Hartlöschen mit ADR-0013, #29 EXIF-Fehlerdialoge 3 Codes),
   Merge-Konflikt in viewer.js zugunsten `speichereAufnahmedatum()` gelöst,
   Suite-Boom 343→368. Tickets mit Fundstellen-Kommentaren geschlossen.
2. **Grill-Session (11 Entscheidungen)** → Versionspolitik (0.8.0 numerisch,
   Tag `0.8.0`), CHANGELOG.md familienlesbar, Glossar +4 Begriffe (Boot,
   Leerzustand, Ansichtsfilter, Admin-Panel), Admin-Einstieg (Zone +
   Leerzustand), OK-Knopf, kein Positions-Gedächtnis, Filter = strenge
   Selektion. Befund-Pfad: Klein sofort (0.8.1-polish @`1695ae0`: OK-Knopf
   in knopfleiste rechts neben Abmelden; Darkmode-Zeile enge Klickfläche),
   Größeres als Issue.
3. **B4 (Privat-/Favoriten-Filter)**: dreifach widerlegt (Backend-API,
   Browser-Harness, DB-Kopie des Dauerstands). Ursache vermutlich veraltetes
   JS-Bundle vor Ctrl+Shift+R. Kein Issue.
4. **Welle 6a: #42 Slideshow** (TB-11a, aus #11 gelöst): filmbandgebunden,
   3/5/10/30 s, endloser Loop ohne Toast, Interaktionspause 20 s bzw.
   Zonen-Offen-Pause; `slideshow-logik.js` = reine node-testbare Prädikate;
   Runtime-Seams `body.dataset.slideshowTickMs/slideshowPauseMs`;
   Filter/Albumwechsel stoppt Show (dokumentierte Naht). Suite 410/5,
   Merge @`2c14b53`, live.

## Offen für 09.12. (Reihenfolge = DIN-Sitzungs-Entscheid am Morgen)

**Planningsfrage für den Morgen ( bewusst unentschieden gelassen ):** User-Entscheid aus der
Grill-Session war „nach Welle 6a kommt das DB-Pflegepaket"; der
Desktop-Report sieht stattdessen #40+#41 als Welle 6b vor (identische
Nachtlauf-Infrastruktur, code-adjacent). Beides legitime Wege — morgen
eine Linie ziehen:
- **A (Grill-Beschluss):** Welle 6b = #35 + #36 (FK-Indizes, Nacht-Pflege
  Variante B mit Anmelde-Sperre, PRAGMA/optimize Teil-2 in #36).
- **B (Desktop-Vorschlag):** Welle 6b = #40 (HEIC-Zwilling + Download/
  Teilen — der Download-Knopf ist heute dekorativ!) + #41 (Nachtbericht +
  datum_synchro-Flag). #40-Zähler fliessen in #41 ein.

**Unverändert offen независимо von A/B:**
- #28 TB-23c Übersetzungsfeinschliff — User-Arbeit (de-ch-Teilcommitted
  `87fe539` auf alter i18n-Lane: bei nächster i18n-Berührung mergen).
- #42 Abnahme am Dauerstand (offen bis User-Test).
- Timer `ice-viewer-rescan.timer` DISABLED — Aktivierung NUR über Panel
  (#36/#41-Knopfs), nie von Hand.
- Aufräumarbeiten: #8/#12/#16/#18 Status prüfen und ggf. schließen;
  #15 und Reste TB-9/10/11 bleiben Backlog.
- Mobile-Kapitel (#38/#39) NACH Stabilisierung (User-Entscheid).
- Venice-Key-Hygiene (2. Key für CLI) — ausgesetzt, nicht vergessen.

## Handoff-Kette

`2026-12-07-handoff-nacht.md` (Welle 1–4) → `2026-12-08-handover-nach-
welle6a.md` (Quantrahmen + ⚠︎-Liste) → **dieses File** (Abschlussstand
2c14b53, Entscheidungs-Debt Welle-6b-Weg). Frische Session starten
mit diesem File; Semantik von #42 steht im Issue-Körper (kein eigener
ADR — sie folgt direkt aus ADR-0005) und in der Merge-Message @`2c14b53`.
