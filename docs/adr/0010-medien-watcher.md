# ADR-0010: Live-Erkennung neuer/geänderter Medien (inotify-Medien-Watcher)

**Datum:** 2026-12-07 · **Status:** Angenommen (Ticket #13, TB-Kandidat)

## Kontext

Der Katalog (SQLite, `images.path_rel` UNIQUE, Soft-Delete via `deleted_at`) ist die alleinige Wahrheit für Zuwachs/Abgang — Änderungen im Medienbaum werden erst durch einen Rescan sichtbar (Betriebsentscheid 2026-12-07). Bislang reagierte der Viewer nur auf manuelle Rescans; Bilder, die kopierend in die Medienordner eintrudeln, fehlen bis dahin in der UI. Analog Jellyfin soll der Viewer Änderungen **live** erkennen und den Katalog automatisch abgleichen (Issue #13: „sofort ingestet statt auf einen manuellen Rescan zu warten").

Randbedingungen:

- Der Medienstamm `/mnt/Daten/Pictures` liegt in einem LUKS-Container: Ist der Mount weg (LUKS nicht entsperrt), erscheint der Baum scheinbar leer; ein Rescan in diesem Zustand würde den GESAMTEN Bestand als `deleted_soft` einstufen. Es gilt derselbe bindende Guard wie beim Serve-Hit/Gate (cf. 988625b): **isdir-Prüfung vor jeder Soft-Delete-Aktion.**
- Zuwachs/Abgang ausschließlich via `app.catalog.ingest` (idempotent: added/updated/deleted_soft) und `app.media_scan.scan_images` — die Scanner-/Ingest-Logik wird nicht dupliziert.
- Testsystem ~500, produktiv ~20.000 Bilder; der simple rekursiv Verzeichnisscan ist lt. ADR-0006 ausreichend schnell.
- Misserfolge des Watchers dürfen den App-Start niemals crashen (uvicorn bleibt dienstbar; manueller und geplanter Nacht-Rescan bleiben Rückfalloptionen).

## Entscheidung

1. **Bibliothek:** [`watchdog`](https://pypi.org/project/watchdog/) (neu in `requirements.txt`: `watchdog>=6,<7`) mit dem `Observer`-Standard-Backend — unter Linux inotify-basiert, User-Level (kein Root nötig), rekursives Watching inkl. automatisch nachgezogener neuer Unterverzeichnisse. Alternativ-Kandidat `watchfiles` (teilweise schon transitive Dep von `uvicorn[standard]`) wurde verworfen: Seine Rust-Ereigniskaskade bringt eigene Debounce-Semantik mit weniger Kontrolle; `watchdog` bietet mit `FileSystemEventHandler.on_any_event` (`is_directory`, `dest_path`) das präziseste Interface-Fit für Batch-Logik und Tests.
2. **Architektur:** Eigenes Modul `app/medien_watcher.py`; die Instanz entsteht in `create_app` (Status jederzeit ablesbar), gestartet/gestoppt im **FastAPI-Lifespan-Hook** (Daemon-Worker-Thread + Observer-Thread). `start()` fängt jede Ausnahme (watchdog fehlt, Medienstamm fehlt, Observer-Aufbau scheitert) und geht in gestufte Degrade-States statt zu werfen; `stop()` fährt alle Threads sauber herunter (kein Thread-Leak).
3. **Katalog-Abgleich:** Jedes bilddateirelevante Ereignis (created/modified/deleted/moved-ZIEL, Extensions jpg/jpeg/png/gif/webp **case-insensitive**, identische Menge wie der Scanner) markiert einen Ereignis-Zeitpunkt. Nach Ablauf der Quiet-Periode läuft genau **ein** voller `scan_images` + idempotenter `ingest`. Bewusst **kein** path-je-Ereignis-Ingest und **keine** eigene Dateisystem-Buchführung: `ingest` ist bereits idempotent — ein kompletter Abgleich nach kurzer Ruhe ist bei 500–20 k Bildern billig, und die Soft-Delete-Semantik bleibt allein an einer Stelle definiert.
4. **Abgangs-Handling:** Gelöschte/verschobene Dateien werden **nicht** sofort einzeln per `soft_delete_pfad` markiert, sondern — wie alle Ereignisse — über denselben debounced Vollabgleich: `ingest` stuft sie als `deleted_soft` ein (weiche Löschung bewahrt gesehen/Favorit/Privat-Flags; ein Folge-Rescan nach Wiederkehr spielt sie wieder ein). Ein sofortiges Einzel-Soft-Delete brächte gegenüber der Quiet-Periode nur wenige Sekunden Vorteil, hätte aber einen zweiten Löschpfad samt zweitem Guard-Audit nötig gemacht.
5. **Skip-Regel (bindend):** `os.path.isdir(media_path)` wird an ZWEI Stellen geprüft — in `start()` (dann Status `medienstamm-fehlt`, nur Warnung, kein Watcher) und **erneut in `_rescan_einmal` vor jedem Scan**. Beide Fälle loggen `WARNING` `MEDINSTAMM_FEHLT Nutzer=watcher Album='-' Medienpfad=… (…, kein Scan, kein Soft-Delete)` auf Logger `ice.resilienz` (journalctl-freundlich, Format wie `routes_catalog`) und lassen den Katalog UNBERÜHRT. Der Guard läuft also bindend vor jeder Zustandsänderung — auch wenn ein Ereignis mitten im Unmount-Intervall triggert.
6. **Debounce/Batching:** Konstante `DEBOUNCE_SEKUNDEN_DEFAULT = 3.0` (Quiet-Perioden-Fenster 2–5 s laut Ticket; Env-Override `WATCHER_DEBOUNCE_SEKUNDEN` ohne `config.py`-Anfassung im Ticketbudget; im Test via Konstruktorparameter `debounce_sekunden` zeitrafferartig klein). Mechanik: Der Worker-Thread verlängert die Quiet-Periode bei jedem nachtrudelnden Ereignis und feuert erst, wenn sie vollständig abgelaufen ist — schubsweise Kopier-Sessions erzeugen so genau einen Scan statt eines je Datei.
7. **Neustartsicherheit (Issue #13 AC):** Beim Start (sofern der Medienstamm da ist) wird ein synthetisches Ereignis gesetzt → derselbe debounced Pfad gleicht verpasste Änderungen der Watcher-Ausfallzeit einmalig ab. Kein Zusatz-Tracking nötig, denn der Ingest ist idempotent.
8. **Graceful Degrade:** Fehlendes `watchdog` oder Ausnahmen beim Observer-Start → Status `degradiert-watchdog-fehlt` plus WARNung `WATCHER_DEGRADIERT`; die App startet normal weiter (Betrieb ohne Live-Watcher entspricht dem bisherigen Rescan-Modus).
9. **Sichtbarkeit:** `/healthz` meldet den Watcher-Zustand als Feld `medien_watcher` (`aktiv` | `degradiert-watchdog-fehlt` | `medienstamm-fehlt` | `gestoppt`).

## Konsequenzen

- Neue Dateien, geänderte Inhalte und Umbenennungen landen nach ~3 s (Default-Quiet-Periode) im Katalog, ohne dass jemand `/api/admin/rescan` anstoßen muss; Gelöschtes verschwindet weich (Flags bleiben für einen späteren Wieder-Ingest erhalten).
- Umbenennungen erzeugen katalogseitig Abgang am alten + Zugang am neuen Pfad (**Flags wandern nicht mit**) — bekanntes Move-Semantik-Thema, gelöst vom separaten Move-Endpoint-Ticket (#15); hier bewusst nicht doppelt umgebaut.
- Häufigere Rescans sind bei 20 k Bildern verkraftbar (Scan nach ADR-0006 im akzeptierten Leistungsbereich). Falls Thumbnails/große Bibliotheken den Vollabgleich irgendwann teuer machen, ist ein feinerer inkrementeller Ingest ein eigener künftiger ADR.
- `watchdog` ist nun produktive Runtime-Abhängigkeit (Pure-Python-Wheel, ARM/x86, keine nativen Paketdepots nötig).
- `start()` fängt Ausnahmen bewusst breit (`except Exception`) und dokumentiert den Verlust über Degrade-States: lesbar am `/healthz`-Statusfeld, nicht am Fehlen eines Tracebacks.
- Testseite: Debounce (`debounce_sekunden`), Rescan-Routine (`rescan_funktion`) und Watchdog-Verfügbarkeit (`WATCHDOG_VERFUEGBAR`, `Observer`) sind injizierbar; die echten FS-Ereignisse werden in den Tests dennoch real produziert (pytest `tmp_path` + kurzes Debounce).
