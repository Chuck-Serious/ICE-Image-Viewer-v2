# ADR-0014: Nächtliches Pflegefenster mit Voll-503-Wartungsmodus (#36)

Datum: 2026-12-09 (Welle 6b, Block 3). Status: angenommen (Welle-6b-Spec,
Grill-Beschlüsse bindend).

## Kontext

Die SQLite-Datei des Betrachters braucht nachts einen Pflege-Lauf
(WAL-Checkpoint/Trimming, optimize, Integritäts-/FK-Checks). 'Lesend
bedienbar' ist dabei eine Fehlklassifikation: JEDE Bildanzeige macht
einen image_views-UPSERT — der erlaubte Verkehr frisst genau den
Write-Lock, auf den die Pflege wartet, und sie scheitert stillo im
Leerlauf. Beim Wartungsmodus ist Variante B BINDEND: Voll-503 über ALLE
App-Routen, Ausnahmen bewusst minimal (Spec Block 3).

## Entscheidung

1. **Gatter an EINEM Ort:** die Middleware `wartungsgatter` in
   `app/wartung.py` (registriert in `create_app` ALS LETZTE → außen).
   Kein Route-Verstreuen, kein Dependency-Gate je Endpunkt.
2. **Ausnahmen:** `/healthz`, `/static/*`, `/favicon.ico` — der
   Wartungsbildschirm kann sich selbst rendern, seine Sprache nachladen
   und den Moduszustand pollen.
3. **Schaltstelle = Dateimarke** `<db_path>.wartung` (Konstante
   `MARKE_ENDUNG`): prozessübergreifend zwischen Pflege-CLI (systemd
   oneshot, separates Python) und App-Server; wird JE Request frisch
   gelesen. Kein App-State, kein Env-Knob.
4. **`/healthz` Feld `wartung` (BOOL):** ergänzt den exklusiven
   Feldsatz aus ADR-0012 (status/service/media_path/medien_watcher).
   Begründung: die Poll-Naht des Wartungsbildschirms braucht einen
   zusicheren Moduszustand bei unverändert 200er-Liveness; ein neues
   Endpoint wäre ein zusätzlicher nicht-Spec-Ausnahmepfad gewesen.
   Op-Kanal-Warnung: keine Zähler, nur das Binär-Bit.
5. **CRASH-SAFE:** der Pflege-Lauf setzt die Marke als ersten Schritt
   und hebt sie in einem `finally` auf; zusätzlich räumt ein
   **BOOT-Räumer** (lifespan in `app/main.py`) hängengebliebene Marken
   beim Neustart aus (WARNING `WARTUNGMODUS_REST_BEREINIGT`). Kein
   Dauer-Aussperrzustand.
6. **Wartungsbildschirm:** serverseitig gerendertes, eigenständiges
   HTML (deutsche Default-Texte nach Hause-Hauskonvention der
   servergerenderten Labels) + `window.I18N`-Nachladen der aktiven
   Sprache (Resolver-Kette am Accept-Language-Kopf, anonym).
   Textschlüssel `wartung.titel` / `wartung.hinweis` /
   `wartung.knopf` in ALLEN VIER Sprachdateien (Nutzersicht — der
   admin.*-Namespace begrenzt nicht). Sanfter Healthz-Poll
   (`POLL_BASIS_MS = 10000` + Jitter `POLL_JITTER_MS = 2000`) als
   Timeout-Kette mit EINEM Handle (UI-Periodik-Konvention, kein
   setInterval); bei `wartung === false` Self-Reload. 'Neu laden'-
   Knopf nur für Ungeduldige.
7. **Pflege-CLI `app.pflege_cli`:** Paket in fester Reihenfolge —
   Marke setzen → `wal_checkpoint(TRUNCATE)` → `optimize` →
   `quick_check` → `foreign_key_check` → Marke heben (finally). JEDER
   Schritt loggt Start (`PFLEGE_START`), Ergebnis + Dauer
   (`PFLEGE_ENDE`) auf `ice.resilienz`; FK-Befunde als
   `PFLEGE_FK_BEFUND`-Zeilen (mit Log-Deckel, kein Auto-Fix nachts).
   SKIP-Regel wie Nacht-Rescan (ADR-0011): Medienstamm fehlt → Exit 0
   mit `MEDINSTAMM_FEHLT … PFLEGESKIP`, nichts berührt. Fehler im
   Paket → Exit 1 (ehrlicher Fehlerstaub für systemd), Marke dennoch
   gehoben.
8. **Unit-Paar `deploy/ice-viewer-pflege.{service,timer}`** nach dem
   TB-19f/TB-14-Muster: User-Kontext (systemd --user, kein sudo, keine
   User-Direktive), Env-Konsistenz mit Dauerstand/Nacht-Rescan
   (MEDIA_PATH/DB_PATH), `OnCalendar=*-*-* 04:00:00`, `Persistent=true`,
   `TimeoutStartSec=1800` (30-min-Deckel als zweite,
   systemd-seitige Begrenzung neben finally/Boot-Räumer).
9. **Panel-Tripel `ice-viewer-pflege.timer`** im Betriebsbereich —
   PARITÄTISCH zum TB-19f-Tripel (gleiche `_systemctl`-List-argv-Seam,
   Status-Klassifizierung nach AUSGABE-TOK, Fehler → 503 + fehlertext-
   Keys `admin.betrieb.pflege.timer.*`, Aktivierung NUR über die Panel-
   Knöpfe). ENDE-Zustand nach Wellentests: DEAKTIVIERT (Konvention).

## Konsequenzen

- Während des Fensters liefert JEDE App-Route 503 (HTML) — Monitor-
  Kunden-Störung ist gewollt und kurz (Paket-Sekundenbereich); Alerts
  auf 200er-Verfügbarkeit sind auf /healthz zu stellen, nicht auf App-
  Routen.
- Die Feldliste `/healthz` ist NIE weitherzig zu erweitern: `wartung`
  ist die AUSNAHME mit dokumentiertem Zweck; weitere Felder nur mit
  neuem ADR.
- Der Pflege-Lauf geht NICHT durch `guarded_rescan` (kein Scan, kein
  Ingest) — er bleibt reine DB-Wartung; der nächtliche Rescan
  (03:30-Timer) bleibt unangetastet.
- Wartungsmodus ≠ Medienstamm-Gate: das BESTEHENDE 503-Verhalten
  (Medienstamm fehlt → ROUTENEIGENES 503 + `zeigeMedienWegDialog`)
  bleibt unverändert bestehen; das Gatter sitzt VOR ihm und dominiert
  im Pflegefenster.
