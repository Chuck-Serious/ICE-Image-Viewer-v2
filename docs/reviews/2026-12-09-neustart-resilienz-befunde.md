# Neustart-Test 2026-12-09: Resilienz-Befunde & Punkt-Fixes

Termin: 09.12.2026, nachmittags. Anlass: VPS-Neustart als Testfall für die LUKS-Recovery der Medien-Rekonnektion (ADR-0011/ADR-0012). Dossier in
Anlehnung an die Befund-Hygiene: was passiert ist, warum, was behoben
wurde, was bewusst offen bleibt.

## Erwartung und Ergebnis des Neustart-Tests

Testfall: nach VPS-Neustart ist `/mnt/Daten/Pictures` (LUKS-Container)
initial NICHT gemountet. Erwartet: keine Fehlermeldung im Web, nur der
Admin-Zugang, nach Remount automatische Wiederherstellung ohne Maßnahmen.

Ergebnis (am Journal verifiziert): ERFÜLLT.

- 12:57:27 — Service-Boot (systemd-User-Unit, Linger; rebootfest)
- Übergangsfenster ohne Stamm: UI bleib ruhig (503-Gate + Behalte-Marken
  im Katalog, kein Bestandsabfluss), Panel lud ohne Dateisystemzugriff
- nach Remount: Katalog (SQLite) unverändert, Medien sofort wieder da;
  automatischer Watcher-Rescan `added=1` (neu abgelegtes tetris.webp,
  13:18 durch den User im Stamm-Root platziert) um 13:41:15
- /healthz: ok, medien_watcher aktiv; Album-/Bildabruf normal

## Befund A — Rescan-500 im Übergangsfenster (BEHOBEN)

Journal 12:11:57: `POST /api/admin/rescan` → 500,
`sqlite3.IntegrityError: UNIQUE constraint failed: images.path_rel`
in `catalog.ingest` (über `guarded_rescan`).

Mechanismus: das isdir-Guard anatomisch korrekt (kein Soft-Delete bei
fehlendem Stamm), aber im Übergangsfenster des Remounts lieferte der
Scanner denselben Pfad ZWEIMAL. `ingest` prüfte nur gegen den
DB-Bestand, nicht gegen die eigenen Inserts desselben Batches — der
zweite INSERT krachte auf UNIQUE(path_rel) und hob den Endpunkt in
einen 500. Kein Datenschaden (Transaktion rollte zurück).

Fix (Commit 4c7d420): Dubletten-Abwehr am EINEN Kern — ein in diesem
Batch bereits bearbeiteter Pfad wird übersprungen. Alle Herkünfte
(serve/watcher/cli) laufen durch `ingest`, damit ist die Abwehr zentral.
Tests: `test_ingest_vertraegt_dubletten_im_scanergebnis` reproduziert
den Production-IntegrityError exakt (ROT zuerst gefahren).

## Befund B — RESCAN_STATISTIK erreichte journald nie (BEHOBEN)

Im Dauerstand (systemd-User-Unit, uvicorn) kam `RESCAN_STATISTIK
(INFO)` NIE im Journal an — zwei erfolgreiche Rescans am Vormittag,
null Statistikzeilen. MEDINSTAMM_FEHLT (WARNING) hätte qua Python-
lastResort zwar durchgereicht, war aber mangels Auslösefall nicht
belegbar. Die ADR-0011/0012-Observability-Verträge waren damit im
Betrieb halbfunktionsfähig (Symptomlos, weil level-abhängig still).

Mechanismus: Python-logging hält Logger ohne eigenen Handler auf dem
lastResort-Handler (Level WARNING) fest — INFO fällt STILL unter den
Tisch. Nur uvicorns eigene Logger bringen einen Handler (stderr →
journald) mit.

Fix (Commit 1d8e65c): `rueste_resilienz_protokoll_auf()` in
`create_app` (VOR Watcher-Start) — EIN stderr-Handler
(`_ResilienzStreamHandler`, Singleton-Make für Idempotenz, Formatter
`LEVEL name message`, propagate=False gegen Doppelausspielung).
Damit läuft dieselbe Rekke wie uvicorn in journald.

Runtime-Proof am Dauerstand (13:41/13:42):
```
INFO ice.resilienz RESCAN_STATISTIK Watcher-Rescan fertig: added=1 ...
INFO ice.resilienz RESCAN_STATISTIK Serve-Rescan fertig: added=0 ...
```
Tests: `tests/test_resilienz_protokoll.py` (Handler-Vertrag, marke-
basierte Idempotenz gegen fremde pytest-Capture-Handler, Behavioral-
Proof mit Stream-Austausch, Lifespan-Seam in main.py).

## Befund C — Lock-Wettbewerb Bulk-Rescan ↔ Seen-Writer (OFFEN, Issue)

Während der Laufzeit-Verification (Slideshow-Session läuft mit 10-s-
gesehen-Takt parallel): mehrfache `sqlite3.OperationalError: database
is locked` am `/seen`-Endpunkt (13:40:22, 13:40:43) — und genau ein
500 am Rescan-Versuch, zweiter Versuch 200. Intermittierend, keine
Datenschäden, aber regelhaft reproduzierbar unter Verkehr.

Arbeitshypothesen (fürs Ticket, noch nicht gegen den Code bestätigt):
- `ingest` hält die Schreibtransaktion über den GESAMTEN Loop offen
  (erst commit am Ende) — inkl. exiftool-Spawns je neuem/geändertem
  File. Im Nachtlauf mit HEIC-Conversions (#40/#41) würde das lange
  Schreiblocks bedeuten, während angemeldete Clients weiterschreiben
  wollen („lesend bedienbar" ist im Pflegefenster ohnehin eine
  Fehlklassifikation, siehe Wartungsmodus-Erfahrung im Skill).
- sqlite3-Timeout der App-Connections vermutlich ungesetzt (Python-
  Standard 5s) — Lock-Kollisionen fliegen dann schneller als gedacht.
- Batchweiser Ingest mit Drosselpausen (Nachtlauf-Konvention) kürzt
  das Lock-Fenster naturgemäß, wenn je Batch commitet wird.

Empfehlung: als eigenes Issue (labels u.a. `needs-grilling`) anlegen,
weil es in Welle 6b (#40/#41 Nachtlauf) ARCHITEKTURBEREICH berührt.
Nicht im Sofortlauf gefixt — bewusste Entscheidung.

## Verifikation & Commits

- Suite: **415 passed / 5 skipped** (neu: +2 Befund A, +4 Befund B,
  1 warning = bibliothekseigene Starlette/httpx-Deprecation, unrelated)
- Commits: `4c7d420` (Befund A), `1d8e65c` (Befund B), beide auf
  develop, gepusht (c97c78a → 1d8e65c)
- Dauerstand neu gestartet (13:40), healthz grün, Watcher aktiv

## Offene Punkte (Stand dieses Dossiers)

1. Befund C als Issue anlegen (before Welle-6b-Briefing sinnvoll)
2. Welle-6b-Wegwahl (A #35+#36 vs B #40+#41) mit dem User klären
3. #42-Restabnahme
