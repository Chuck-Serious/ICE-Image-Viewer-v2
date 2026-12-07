# Handoff 07.12.2026 (Nacht) — Stand nach Wellen 1–4, Ausblick Welle 5+

Dieses Dossier kompaktiert den Abendstand für eine frische Session. Themen Heute:
drei Ticket-Wellen á drei Lanes integriert, Integrationsbugfix, zwei neue Review-Issues.

## Repo-Stand

- `develop` @ `4070275` (gepusht, 0/0-Differenz), Suite **343 passed / 5 skipped**.
- Dauerstand :8000 = systemd-user `ice-viewer-dev.service`, läuft auf dem Stand.
- **Badge: `4a12571758`** (statik_version()-SHA-256 der Statics).
- Dev-DB: `demo@example.com` hat `is_admin=1` (für Panel-Smoke gesetzt, letzter Zeit unaufgelöst — User benutzt es).
- Wellen-Spec: docs/reviews/2026-12-07-wave-spec-adminpanel-i18n.md

## Diese Session gelandet (Merge-Kette)

1. `997b8a3` FIX Favorit-Doppelfunktion (TB-27a/27b-Merge-Nachhall: Hoisting-Lauge, Sync-Rekursion)
2. Welle 2 (Admin-Panel + i18n-Mechanik):
   - `4543d01` TB-19e Betriebsbereich (#23) — Watcher-Status/Rescan/Statistik-Cache
   - `8e7825c` TB-19b Benutzerverwaltung (#20) — users.gesperrt, GET /admin/users, Sperren-Toggle, Session-Tod beim Sperren
   - `f4a734d` TB-23a i18n-Mechanismus (#26) — Resolver-Kette, 4 JSON-Dateien, i18n.js, TEXTE-Proxy, users.sprache-Spalte
   - `64319bf` Integrations-TEST-Fix: users-Spaltenzahl nicht pinnt (233/5)
3. FIX Privat-Bulk (`befdac9`): nutzerzustand_bulk meldete Admin pauschal privat=True — neue Semantik: Admin=Tatsächlich, Marker=eigene Mark, rollfremd=False
4. Welle 3 (Panel-Vollendung):
   - `3ae0bd5` TB-19c Flag-Editor (#21) — PUT /admin/users/{id}/flags, letzter-Admin-Schutz 409, Admin-Bypass-Grau
   - `25f99b3` TB-19g Logo-Verwaltung (#25) — logo_pool.py (Magic-Byte/5MiB/echter Delete), GET /media/login-logo Pool-Selector (supersedes 17dcdfb), Anmeldemaske Pool+Blur
   - `2eeb8c9` TB-26b Nur-Gelöschte-FE (#31) — admin-conditional Option, DISTINCT-Modus, Restore ID-erhaltend (datei_vorhanden-Flag statt uninformative HEAD-Probe), i18n geloeschte.*
5. Welle 4:
   - TB-19f Timer-Ensure-Tripel (#24) — GET/POST timer aktivieren|deaktivieren, Ausgabetok-schlaegt-Returncode-Fix (systemd is-enabled rc=1 für 'disabled'!)
   - TB-23b Sprachauswahl (#27) — PUT /auth/me/sprache, Accept-Language-Init bei Neuanlage, 4 endonyme Labels, Wechsel = PUT + I18N.wechsle + Reload
   - TB-28 Privat-Filter (#34) — filter=privat an Einzelalbum+Quersicht, EXPLAIN: rowid-Suche (kein neuer Index), conditional Option (Admin 6/Markierer 5/rollfremd kein Leak)

## Offene Tickets (nach Welle 4)

| Nr | Titel | Bemerkung |
|----|-------|-----------|
| **#37 TB-7b** | EXIF-Readout Aufnahmedatum | **NEU heute Nacht** — der beobachtete Platzhalter „Aufnahmedatum folgt mit der Lese-API, TB-7-Readout" ist ein echter Gap: TB-7 schloss nur die Schreibseite. Empfehlung im Body: Ingest-Extraktion statt On-Demand-exiftool |
| #22 TB-19d | Panel: Hartlöschen Benutzer | letzte Panel-Lücke, frei |
| #29 TB-23d | EXIF-Mutations-Fehlerdialoge mehrsprachig | thematisch neben #37 |
| #28 TB-23c | Übersetzungen feinschliffen | **User-Arbeit** (Maschinen-Erstfassung liegt in 4 JSONs) |
| #35 | FK-Indizes + PRAGMA optimize im Nachtprozess | Schema-Audit-Fund; Part 2 ist Voraussetzung von #36 |
| #36 | Nächtliches DB-Pflege-Paket mit Anmelde-Sperre | teilt Timer-Rahmen von TB-19f; Wallet-Checkpoint/VACUUM/quick_check etc., Wartungshinweis auf Anmeldemaske |
| #9/#10/#11/#15 | Backlog (Filter-Defaults, Beschreibung, Einstellungszone komplett, Move) | alter Bestand |

## Beurteilung Welle 5 (Diskussionsbasis)

User-Marke: zunächst Beurteilung zusammenstellen, dann entscheiden. Meine Empfehlung:

- **Welle 5:** #37 (EXIF-Readout, sichtbarer Nutzen) + #22 (Panel-Vollendung) + #29 (mehrsprachige EXIF-Fehler — thematisch zu #37).
- **Welle 6 (DB-Thema als Paket):** #35 + #36 zusammen (beide teilen Timer-Rahmen und PRAGMA-Thema; #36 braucht #35/Part2).
- #28 läuft ehelich als User-Feinschliff parallel.

## Umwelt-Stand (unabhängig vom Repo)

- `~/.local/bin/hermes` MUSS Python-parsebar sein (venv_sync-Relaunch via runpy;
  Shell-Shim bricht). Python-Shim steht seit heute, Backup hermes.sh-bak-* daneben.
- Hermes Desktop startet wieder (`hermes desktop`, ~20h gestanden).
- Lessons des Tages: pytest-Spaltenzahlen nicht hart pinnen (Parallellane-Migrationen);
  Ad-hoc-Ports je Lane koordinieren (8767/8768/8769); admin.html = IIFE je Bereich;
  Spaltenmigration nur in isolierten ALTER-Blöcken (schema.py-Stilrubrik).

## Session-Transitions

- Kontext-Window stark beansprucht (4 Wellen + Integrationsbugs + Desktop-Debug).
- **Empfehlung:** Diese Session bald sauber beenden und in FRISCHER Session mit
  diesem Dossier weiterfahren (`hermes --continue` alternativ, aber neu besser).
- GUI-Reste: 3 Lanes-Worktrees (~/ice-tb20|tb23|tb26i18n) existieren und haben
  fertig gepushte Branches — für Welle 5 einfach neu -B ab origin/develop.
