# Welle-6b-Lane-Bericht — ticket/welle-6b (Blöcke #43a/#35/#36)

Datum: 2026-12-09. Lane: Worktree `~/ice-welle6b`, Branch
`ticket/welle-6b` von origin/develop (Basis 3155063). Haupt-Checkout und
Dauerstand (:8000) unberührt; Ad-hoc-Beweise liefen als TestClient-/
Temp-DB-Läufe (kein 8767-Server nötig, kein Scratch-Server gestartet).

## Block 1 — #43a Lock-Handling (Commits cf8760d ROT → 2d731d9 GRÜN)

- `catalog.ingest`: Transaktionsumfang stückweise — **Lesephase ohne
  Schreibsperre** (mtime-Stat + exiftool-Readout je Pfad VOR jedem
  BEGIN), dann Schreibphase je `INGEST_BATCH_GROESSE = 128` Scan-
  Einträgen (Konstante im Modul-Kopf, kein Env-Override): BEGIN
  IMMEDIATE am Batch-Start, `conn.commit()` je Batch; Statistik weiter
  über den GESAMTEN Lauf (TB-4-Regressionen grün, Dubletten-Guard
  erhalten, Rollback nur der offenen Rest-Batch).
- `app/db.open_database`: `PRAGMA busy_timeout = BUSY_TIMEOUT_MS (5000)`
  benannt genagelt.
- Beweise (tests/test_ingest_lock_wettbewerb.py, 5 Tests):
  Dual-Writer-Probe (5000-Zeilen-Ingest + paraller Seen-Writer, echte
  WAL-Datei) — 0 OperationalError/IntegrityError, ≥1 seen-Commit
  INNERHALB des Ingest-Fensters (im Monolithen unmöglich), Endbestand
  konsistent; BEGIN-IMMEDIATE-vor-erster-DML-Quelltest; busy_timeout-
  Genagel; Batch-Grenz-Statistik (400 Einträge → 0/0/0 zweiter Lauf).

### Messprotokoll Block 1

- Batch-Sperrhold nach Lesephase-Auskopplung: **0,57 ms je 128
  INSERTs** (reine DML) — die exiftool-Spawns (gemessen **≈84 ms je
  Datei**) liegen außerhalb des Locks; wären sie drin, hielte ein
  128er-Batch ≈ **10,8 s** — mehr als der busy_timeout (5 s). Die
  Auskopplung ist damit der eigentliche Fairness-Hebel, das Batching
  der Rhythmusgeber.
- Seen-UPSERT+Commit ungestört: p50 1,95 ms, p95 3,02 ms, max 8,35 ms
  (n=500) — der busy-Timeout-Träger engagierte sich nirgends
  ungewollt; serve/markiere-Pfade hängen im Alltag nicht länger.

## Block 2 — #35 FK-Indizes (Commits 278ab08 ROT → 177c7aa GRÜN)

- Idempotente Nachrüstung: `idx_image_views_bild`/`idx_favorites_bild`
  (app/views_state.py), `idx_devices_user` (app/schema.py);
  Redundanz-Drop `idx_images_album` (Präfix des Verbundindex) per
  `DROP INDEX IF EXISTS` in `ensure_schema` (fresh-DBs erstellen ihn
  gar nicht mehr; Verbundindex bleibt).
- Beweise (tests/test_fk_indizes.py, 7 Tests): EXPLAIN QUERY PLAN je
  heißem Pfad — Bulk-Zugriff (nutzerzustand_bulk-Joins) ohne eine
  einzige SCAN-Zeile; Kindseiten-Existenzlookups je Bild laufen über
  idx_image_views_bild / idx_favorites_bild (vorher SCAN-freie Pläne,
  Nachher SEARCH); Gerätepfad DELETE je user kippt von SCAN devices →
  SEARCH USING INDEX idx_devices_user; Album-/Quersichtsortierung
  unverändert auf idx_images_album_path_rel; Migration-Idempotenz
  (Indexnamen-Set stabil, keine Dubletten, kein Zahlenpinning).

### Messprotokoll Block 2 (Ingest-Schreibkosten je 100 INSERTs)

- MIT idx_images_album: Median 0,487 ms, P95 0,572 ms.
- OHNE (nur Verbundindex): Median 0,438 ms, P95 0,507 ms.
- Delta ≈ **−10 % Insert-Schreibarbeit** zzgl. entfallener Index-
  Unterhaltung bei UPDATEs und schmalerem WAL — moderat, aber Richtung
  und Messpunkt sauber.

## Block 3 — #36 Nacht-Pflegefenster (Commits d5f9a9d ROT → d4bd420 GRÜN)

- `app/wartung.py`: Voll-503-Gatter an EINEM Middleware-Ort (registriert
  ALS LETZTE → außen), Ausnahmen minimal `/healthz` + `/static/*` +
  `/favicon.ico`; Schaltstelle = Dateimarke `<db_path>.wartung` (je
  Request frisch gelesen, prozessübergreifend); Wartungsbildschirm
  (deutsche Defaults + `window.I18N`, `wartung.*`-Keys vier-sprachig)
  mit sanftem Healthz-Poll (Timeout-Kette, EIN Handle, 10 s + Jitter
  2 s) und Self-Reload nach Modus-Ende.
- `app/main.py`: Boot-Räumer in der lifespan (hängengebliebene Marke
  stirbt beim Neustart, `WARTUNGMODUS_REST_BEREINIGT`); `/healthz`
  trägt neues Feld `wartung` (Poll-Naht; ADR-0014 supersedet die
  exklusive Feldliste aus ADR-0012 — bewusste Ergänzung).
- `app/pflege_cli.py`: Paket in fester Reihenfolge (Marke →
  `wal_checkpoint(TRUNCATE)` → `optimize` → `quick_check` →
  `foreign_key_check` → Marke im finally), JE Schritt
  `PFLEGE_START`/`PFLEGE_ENDE` (ergebnis+dauer_ms) auf ice.resilienz,
  FK-Befunde als `PFLEGE_FK_BEFUND` ohne Auto-Fix (Log-Deckel 20),
  SKIP-Regel `MEDINSTAMM_FEHLT … PFLEGESKIP` (Exit 0, nichts berührt),
  Exit 1 bei Paketfehler mit trotzdem gehobener Marke (crash-safe).
- `deploy/ice-viewer-pflege.{service,timer}`: TB-19f/ADR-0011-Muster,
  OnCalendar `*-*-* 04:00:00`, Persistent, User-Kontext ohne sudo,
  `TimeoutStartSec=1800` (30-min-Deckel).
- Panel Betriebsbereich: zweites Timer-Tripel `pflege-timer`
  (aktivieren/deaktivieren/status) paritätisch zum TB-19f-Tripel —
  gleiche `_systemctl`-List-argv-Seam, Status nach Ausgabe-TOK,
  Fehler 503 + fehlertext-Keys `admin.betrieb.pflege.timer.*`;
  Markup + IIFE-Instanz im GLEICHEN Betriebs-Scriptblock.
- Tests: 15 neu (test_wartungsmodus 4, test_pflege_job 5, pflege-
  Parität in test_timer_ensure 5, healthz-Feldpin aktualisiert,
  i18n-Mechanik-Carve-out für den wartung.-Namespace dokumentiert).

## Endzustand nach Wellentests

- Timer `ice-viewer-pflege.timer`: **DEAKTIVIERT** — Aktivierung läuft
  ausschließlich über die Panel-Knöpfe; die Lane hat die Units NIEMALS
  nach `~/.config/systemd/user/` transportiert (nur Tests mit gemocktem
  Seam/Temp-Verzeichnissen).

## Offene Fragen (an den Orchestrator)

Siehe Lane-Report-Ausgabe; wichtigste: healthz-Feldextension
(ADR-0014 vs. ADR-0012-Exklusivität) absegnern; 128er-Batch-Physik im
EXIF-dichten Nachtlauf beobachten (Messung liegt bei); de-ch-Erstfassung
der Wartungstexte ist feinschliff-offen.
