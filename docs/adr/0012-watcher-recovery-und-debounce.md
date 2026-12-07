# ADR-0012: Watcher-Recovery via Eltern-Observer, Debounce-Default 3,0 s, guarded_rescan-Kern

**Datum:** 2026-12-07 · **Status:** Angenommen (Remediations-Welle Backend, nach Second-Pass-Review)

## Kontext

Die Remediation des Backend-Befundsstands umfasst drei zusammenhängende Themen:

1. **Watcher-Defekt (höchste Priorität):** Startet die App, während `MEDIA_PATH`
   (produktiv `/mnt/Daten/Pictures`, LUKS-Container) fehlt bzw. nicht entsperrt
   ist, verharrt der Medien-Watcher dauerhaft im Zustand `medienstamm-fehlt`.
   Ursache: Der watchdog-Observer lief auf dem FEHLENDEN Pfad — ein Mount-Event
   kann dort prinzipiell nie ankommen, es gab keinen Self-Heal; erst ein
   App-Neustart holte den Bestand nach. Der>User lehnt eine Polling-Schleife
   (periodisches `os.path.isdir` mit sleep) bewusst ab.
2. **Debounce-Dauer:** Issue #13 wünschte eine Quiet-Periode von „~1–2 s";
   ADR-0010 hatte 3,0 s implementiert (Innenbereich 2–5 s) und dazu einen
   Env-Override `WATCHER_DEBOUNCE_SEKUNDEN` eingerichtet. Der Review-markierte
   den Env-Lesepfad als Scope Creep; der User entschied bewusst: Default
   bleibt 3,0 s (Abweichung vom Issue-Wunsch), verstellbar nur via
   Konstruktorparameter (Tests), kein Env.
3. **Duplizierte Mutationslogik:** isdir-Guard + `scan_images`+`ingest`+
   commit + Statistik-Log lagen dreifach vor (`routes_catalog.rescan`,
   `rescan_cli.naechtlicher_rescan`, `medien_watcher._rescan_einmal`); die
   `MEDINSTAMM_FEHLT`-Warnung stand zusätzlich zweimal im Watcher-Modul.
   Risiko: Drift zwischen den Skips — die „nie Soft-Deletes bei fehlendem
   Stamm"-Regel (bindend, cf. 988625b) ist zu wichtig für Kopien.

ADRs sind unveränderlich; diese Entscheidungen supersedieren die jeweiligen
Passagen aus ADR-0010 (Debounce-Passage, Mutationspfad-Beschreibung) und
präzisieren ADR-0011 (RESKIP bleibt inhaltlich unverändert).

## Entscheidung

1. **Recovery via Eltern-Observer (event-basiert, kein Polling):** Beobachtet
   das Startskip den fehlenden Medienstamm, montiert der Watcher einen
   ZWEITEN watchdog-Observer auf das ELTERNVERZEICHNIS von
   `MEDIA_PATH.rstrip("/")` (`os.path.dirname`, produktiv `/mnt/Daten` —
   existiert auch bei unmountetem LUKS). Feuert dort ein beliebiges
   Ereignis, ist der Rückkehr-Beweis AUSSCHLIESSLICH
   `os.path.isdir(MEDIA_PATH)` — nicht der Ereignistyp (Mounts können als
   create/move/raw-Events eintrudeln). Nach positivem Beweis: Zustand
   `aktiv`, Stamm-Observer (re-)registrieren, Eltern-Observer abbauen und
   sofort ein Katalog-Abgleich (Nachhol-Scan) über den selben Pfad wie der
   Start-Abgleich (synthetisches Ereignis → debounced Worker). Kante, bewusst
   dokumentiert: **Existiert auch das Elternverzeichnis nicht, bleibt der
   Degrade** (`WATCHER_RECOVERY_BLOCKIERT`-Warnlog) — Recovery in diesem
   Fall erst beim nächsten Lifespan-Neustart. Die Recovery greift
   KONDITIONAL nur, wenn der Medienstamm zuvor fehlte (Status-Gate);
   Stamm-Observer-Events lösen niemals blind Rescans über den Eltern-Pfad
   aus. Kein `sleep`/Polling im Produktionscode.
2. **Debounce-Default 3,0 s, config-frei, env-frei:** `DEBOUNCE_SEKUNDEN_
   DEFAULT = 3.0` bleibt — bewusst ABWEICHEND vom Issue-Wunsch „~1–2 s",
   denn bei Schubsverkehr (Kamera-Kopier-Session, Sync-Dienste) mindert das
   größere Fenster die Zahl der Vollescans (~20k Bilder) deutlich, und die
   Latenz von wenigen Sekunden ist für einen Fotobetrachter unkritisch.
   Verstellbar ist der Wert NUR über den Konstruktorparameter
   `debounce_sekunden` (Tests). Der Env-Lesepfad `WATCHER_DEBOUNCE_
   SEKUNDEN` ist entfernt; die Konstante landet nach wie vor NICHT in
   `app/config.py` (ADR-0010-Budget) — das Zusammenziehen mit `config.py`
   bleibt beim nächsten config-Kontakt dokumentierte Orientierung.
3. **guarded_rescan-Kern als alleiniger Mutationspfad:** Neue Datei
   `app/medienstamm.py` mit `Medienziele(media_path, db_path)` (NamedTuple,
   löst den Data Clump in Watcher-Konstruktor, CLI-Args und Kern) und
   `guarded_rescan(medienziele, herkunft) -> statistik | None`. Der Kern
   macht den bindenden isdir-Guard (bei fehlendem Stamm: `MEDINSTAMM_
   FEHLT`-WARNING Platzhalter-getrieben je `herkunft` ∈ {serve, watcher,
   cli}, Rückgabe None, KEINE DB-Mutation — insb. keine Soft-Deletes),
   führt dann DEN bestehenden `scan_images`+`ingest`-Fluss aus (nicht
   dupliziert), committet und schreibt die Statistik als `RESCAN_STATISTIK
   <Kontext> fertig: added=… updated=… deleted_soft=… Medienpfad=…` auf
   Logger `ice.resilienz` (journalctl-greppbar, Format-Layout unverändert).
   Alle drei Aufrufer nutzen den Kern: `/api/admin/rescan` (herkunft
   `serve`; Rückgabe None → wie bisher HTTP 500, Plus: moderne Warnlog-
   Zeile), `naechtlicher_rescan` (herkunft `cli`; None → Exit 0 wie
   bisher — RESKIP-Semantik unverändert) und `MedienWatcher._rescan_einmal`
   (herkunft `watcher`; None → Status `medienstamm-fehlt`, leere Statistik
   wie bisher).

## Konsequenzen

- Ein LUKS-Mount heilt den Watcher ohne Neustart: spätestens ~Debounce-
  Periode nach dem Mount-Event am Elternpfad ist der Katalog erneut auf
  Stand (Nachhol-Scan ist idempotent, cf. ADR-0010). Ohne Watcher gilt
  unverändert manueller Rescan + Nacht-Rescan als Rückfallebene.
- Operationell: Journalctl-Anfragen können bei `MEDINSTAMM_FEHLT` ZUSÄTZLICH
  nach `WATCHER_RECOVERY`/`WATCHER_RECOVERY_BLOCKIERT` grep'en — letzteres
  bedeutet explizit „Lifespan-Restart nötig". Inotify-Watches steigen von
  einem (Stamm) auf zwei (Stamm + Eltern; nur im Degrade) — bei beiden auf
  existierenden Verzeichnissen, kein zusätzliches Risiko bei 20k Unterordnern
  (nicht-rekursiver Eltern-Watch).
- Einträge am Elternpfad außerhalb des Stamms (z. B. Geschwister-Ordner)
  lösen zur Recovery-Zeit bloß einen billigen isdir-Beweis aus, keinen
  Scan — der Eltern-Observer läuft nicht-rekursiv und wird nach Erfolg
  abgebaut.
- Debounce ist nicht mehr per Env verstellbar: Wer produktiv braucht einen
  anderen Wert, bekommt ihn per Ticket (Code-Änderung) — gewollter Reibung,
  cf. Scope-Creep-Minderung. Supersediert die Env-Passage aus ADR-0010.
- `WATCHER_DEBOUNCE_SEKUNDEN` in Umgebungen/profilen ist ab sofort wirkungslos.
- `/api/admin/rescan` loggt erstmals selbst eine `RESCAN_STATISTIK`-Zeile
  (wer den Endpunkt betreibt, sieht jeden Lauf im Journal); das
  HTTP-Verhalten (200 + Statistik bzw. 500 bei fehlendem Stamm) ist
  bytekompatibel wie bisher.
- `_DynamicStderrHandler` (produzierter Code nur für pytest-capsys) ist
  entfernt; `rescan_cli` nutzt normale Logging-Konfiguration (StreamHandler
  auf stderr), Tests prüfen via caplog.
- `/healthz` meldet ausschließlich `status`, `service`, `media_path`,
  `medien_watcher`; die Watcher-Zähler `scanzaehler`/`zuletzt_statistik`
  sind entfernt (Op-Kanal bleibt das RESCAN_STATISTIK-Log).
