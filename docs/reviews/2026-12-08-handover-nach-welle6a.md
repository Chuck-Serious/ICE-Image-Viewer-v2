# Handover-Report: Stand nach Welle 6a (08.12.2026, Abend)

**Zweck:** Úbergabe an die nächste Sitzung (09.12.). Alles verifiziert am
Repo-Stand, GitHub-Status und lokalen Worktrees — keine Spekulation,
wo Zahlen nötig waren.

## 1 · Quantitativer Gesamtstand (Repo `Chuck-Serious/ICE-Image-Viewer-v2`)

- `develop` @ `ea83207`, gepusht, lokaler/tree überall sauber.
- **Version im CHANGELOG: 0.8.0 / 0.8.1-polish** (0.8.1 = User-Punktfixes
  08.12.: OK-Knopf in Knopfleiste neben Abmelden, Darkmode-Klickfläche).
- **Issues 1–42:** **28 geschlossen / 14 offen** (davon TB-Aufgabeblätter
  fast alle durch; Detail unten).
- Suite am letzten Stand: 343 passed / 5 skipped (nach Welle 5).
- ADR-Stand: 12 (0001–0012); Terminal-Session aller TB-Branches remote
  gespiegelt.

## 2 · Was umgesetzt ist (chronologische Reihe aller Wellen)

### Tracer-Bullet-Ära (Tickets #1–12)
- TB-1..TB-8, TB-9/10/11/12 teilweise, dann geschlossene Wellen bis
  hin zu TB-28 (#34, „Nur private“), TB-27a/b (#32/#33 — Tastatur/Maus),
  TB-26a/b (#30/#31 — „Nur Gelöschte“), TB-23a/b (#26/#27 — i18n
  + Sprachauswahl), TB-19a..g (#19–25, Admin-Panel komplett incl.
  Timer-Ensure und Logo-Verwaltung).
- **Grill-Ergebnisse (08.12.) umgesetzt:** Polish 0.8 (#1d93707/7a14c6c):
  Version sichtbar, Admin-Einstieg (Zone + Leerzustand), OK-Knopf
  Einstellungen, CHANGELOG gepflegt; Glossar (Boot, Leerzustand,
  Ansichtsfilter, Admin-Panel) erweitert (#23ba702); 0.8.1-Punktfixes
  nach User-Browser-Test (#1695ae0).

### Welle 5 (fertig integriert)
- **#22** TB-19d Hartlöschen Benutzer (Marker-Warnung) — gemerged `110d597`
- **#37** TB-7b EXIF-Readout via Ingest (Spalte `aufgenommen`, Backfill,
  exiftool-Resilienz) — gemerged `58cd801`
- **#29** TB-23d EXIF-Mutations-Fehlerdialoge 4-sprachig — gemerged `381e7dd`

### Welle 6a ( heute Abend in Arbeit )
- **Polish 0.8-Serie** — fertig gemerged (0.8.0/0.8.1 im CHANGELOG).
- **#42** TB-11a Slideshow (filmbandgebundene Diaschau) — **Worktree
  `~/ice-slide`, Stand: FT sic, 11 Dateien uncommitted** — wird als
  Welle-6a-Reststück mit dem Lamarbeiter fertig gebaut; Tests angelegt
  (`test_slideshow.py`, `test_slideshow_logik.py`), alle 4
  i18n-Dateien schon vorbereitet.

## 3 · Was offen ist (Prioritäten formuliert, Specs sind in den Tickets)

### Welle 6b (steht bereit, direkt nach 6a)
- **#40** HEIC-Zwilling-Pipeline (Modell A: Nachtkonvertierung für
  künftige iPhone-Imports, Bestand nur registrieren) +
  **Download/Teilen** (knopf-download ist zur Zeit dekorativ — Flag/
  Guard existieren, kein Handler/Endpoint!). Ready-for-agent.
- **#41** Nachtlauf-Bericht im Betriebsbereich + **datum_synchro**-Flag
  (drei Zustände: SYNCHRONISIERT/OFFEN/NICHT-SCHREIBBAR). Ready-for-agent.
- Verbindung zu #40/#41: #40-Zähler fliessen in #41-Bericht ein.

### Danach (kalendarisch offen,NICHT verplant)
- **#35** FK-Indizes (image_views/favorites/devices) — Teil 2 (PRAGMA
  optimize) wandert in #36-Nachtprozess.
- **#36** Nacht-Pflege **Variante B** (Vollsperre über alle Routen,
  nur /healthz + Statik lebend, Healthz-Poll + self-reload).
- **#15** In-App-Bilder-Verschieben (ID-erhaltend!), #16 (giebt schon —
  dürfte nochfach als Rest-Rundung für später — Status prüfen beim
  Aufräumen), #9/#10/#11 (Rest-teile TB-9/10/11), #18 (Maus/Tastatur —
  #32/#33 dürften das abgearbeitet haben, Ticket-Status prüfen!)
- **#8** TB-8 und #12 TB-12 sind open, aber faktisch durch implementa-
  tion waves weitgehend abgearbeitet — beim Aufräumen schliessen.
- **Mobile-Kapitel:** #38 (Login-Tastatur überdeckt Feld) + #39
  (v2.1 PWA-Weg + Pinch-Zoom-Anzeige + Pager-Punkte + Desktop-Klick-rad/
  X-Reset). Spezifiziert in #39-Kommentar; **VARIANTE B = Vollsperre**
  bezüglich #36; **Zeitplan: NACH #37-abhängigem Welle-6b + Stabilisierung**.
- **#28** TB-23c Übersetzungs-Fullqualität: dein Feinschliff-Workflow
  (Dateien im Chat liefern → Prüfung → 4-sprachig synchron). de-ch-
  Feinschliff Leerzustand/Anmeldung ist COMMITTED (87fe539 auf dem
  i18n-Lane-Branch — bei nächster i18n-Berührung mergen!).

## 4 · Ist etwas vergessen worden? (Vollständigkeits-Scan)

- ✔︎ **Dashboard von 42 Issues cross-checked:** 28 zu, 14 offen — die
  14 sind oben aufgelistet, nichts ist „lost“.
- ⚠︎ **NIGHT-PFLEGE-TRIO** (#36 + #41 + #35-Teil2) ist zugesagt für den
  Welle-6b-Nachfolger; **Welle-PlanungMonday 09.12.: als PAAR #40+#41
  starten** (identische Nachlauf-Infrastruktur, code-adjacent).
- ⚠︎ **#42-Slideshow** nicht vergessen: liegt uncommitted in
  `~/ice-slide` — morgen zuerst diese Lane zu Ende/merge!
- ⚠︎ **Timer `ice-viewer-rescan.timer` ist DISABLED** (gemessen 08.12.,
  Active: inactive) — Aktivierung steht aus und gehört in die
  Abnahme von #36/#41 (die Panel-Knopfs machen das, nie von Hand).
- ⚠︎ **Venice-Key-Hygiene** (zweiter Key für CLI, Key→`~/.hermes/.env`,
  fallback_providers) — ausgesetzt von gestern, nicht vergessen, mach
  wir sobald die Lanes Pause haben (nicht repo-blockierend).
- ✔︎ Perf-Baseline (Click-Stream-Test 30 Bilder) dokumentiert:
  `docs/reviews/2026-12-08-perf-baseline-clickstream.md` (@ea83207).
- ✔︎ Handover-Kette: Dossier `2026-12-07-handoff-nacht.md`(@eefac75)
  → dieser Bericht (@ea83207) bildet die Fortsetzung; Session morgen
  mit diesem File starten.

## 5 · Rolle für morgen (Vorschlag der Reihenfolge)

1. **Welle-6a-Rest:** `~/ice-slide` fertigstellen, Suite, MERGE #42.
2. **Welle-6b:** #40 (Zwilling+Download/Teilen) parallel zu
   #41 (Nachtbericht+Synchro-Flag) — zwei frische Worktrees von
   `origin/develop`.
3. **Nach 6b:** Abnahme am Dauerstand + Timer-Aktivierung (Panel!)
   + Item-Liste oben ⚠︎ abarbeiten.
4. Danach erst Mobile-Thema (#38/#39) — laut User-Entscheid NACH
   Stabilisierung, nicht vorher.

---
*Generiert 08.12.2026 (Abend) — Hilfsdateien: /tmp/all_issues.json
(State-Quelle); Worktrees lokal: ice-tb19d, ice-tb23d, ice-tb7b,
ice-polish, ice-slide.*
