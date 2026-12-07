# ADR-0011: Nächtlicher Sicherheits-Rescan als systemd-User-Timer

**Datum:** 2026-12-07 · **Status:** Angenommen (TB-14, Issue #14)

## Kontext

Die Selbstheilung (37b655b, Serve-Schicht) korrigiert den SQLite-Katalog
nur für Bilder, die tatsächlich aufgerufen werden – Abweichungen bei
nie berührten Bildern (Zu- und Abgang von Dateien, Retten-Vorgänge,
unterbrochene Läufe) blieben unbemerkt. Der Katalog ist die Wahrheit
der UI; seine planmäßige Angleichung an das Dateisystem ist beschlossen
(User-Entscheid 2026-12-07). Ergänzend läuft/separat entsteht ein
Live-Watcher (inotify, TB-13); der nächtliche Lauf dient als bodennahe
Absicherung und erreicht auch Bilder, die keiner berührt. Betrieb ist
das systemd-User-Setup der Dauerstand-Unit
(`~/.config/systemd/user/ice-viewer-dev.service`, Linger aktiv); der
Medienstamm liegt auf einem LUKS-Container, der nach Sleep/Boot
(noch) unmontiert sein kann.

## Entscheidung

1. **systemd-User-Timer statt Cron/im Container:** Betrieben wird auf
   dem Linux-Host als User-Setup mit Linger; die Units liegen als
   Dateien im Repo (`deploy/ice-viewer-rescan.service` + `.timer`),
   die Aktivierung macht der Betreiber explizit
   (`systemctl --user enable --now ice-viewer-rescan.timer`).
2. **Timer-Zeit 03:30, `Persistent=true`:** Nachttimeslot weit abseits
   echter Nutzungszeiten (keine Konkurrenz mit Bedienung/Uploads);
   `Persistent=true` holt verpasste Läufe nach Schlaf/Shutdown nach –
   ausgerechnet der Rechner-Aus ist auf einem Familienclient der häufigste
   Grund, dass ein Lauf sonst schlicht entfallen wäre. Abhängigkeiten
   minimal: `Wants=network-online.target`/`After=network-online.target`
   nur der Ordnung halber; der Scan selbst liest lokale Dateien.
3. **Skip-Regel bei unmontiertem LUKS (bindend):** Ist `MEDIA_PATH` kein
   Verzeichnis, wird der Lauf SAUBER abgekürzt – WARNING-Logzeile mit
   Keyword `MEDINSTAMM_FEHLT` plus `RESKIP` (Logger `ice.resilienz`, wie
   bei der Serve-Resilienz, journalctl-grep-freundlich),
   **Exit-Code 0** und **KEINE** DB-Mutation. Exit-Code-Politik: bewusst
   0 statt `failed`, damit der nächtliche Lauf keinen Fehlerstaub in
   `systemctl --user list-timers` und im Journal hinterlässt – man soll
   am Tagesrhythmus "failed" hängenbleiben können, ohne dass der
   Routine-Skip jedes Mal Alarm bedeutet; die Begründung steht in der
   Logzeile selbst. NIE Soft-Deletes in diesem Fall: gegen einen
   scheinbar leeren/unmontierten Stamm stuft der Lauf sonst den gesamten
   Bestand als gelöscht ab – dieselbe Gefahr wie im Serve-Pfad, daher
   dieselbe isdir-Konvention (ADR-Konvention "Guard vor jeder Mutation").
4. **CLI statt HTTP:** Der Nachtlauf ruft die BESTEHENDE Logik direkt
   auf (`scan_images` + `ingest`, exakt wie `/api/admin/rescan` – kein
   Duplikatcode), ohne Admin-Token und ohne Login-Kontext. Er läuft
   unabhängig vom Webserver (auch, wenn der Dauerstand gerade down ist);
   Gleichzeitigkeit ist dank SQLite-WAL und idempotentem Ingest
   unproblematisch, ein doppelter Abgleich mit dem Watcher harmlos.
   Entry-Point: `python -m app.rescan_cli` (`app/rescan_cli.py`).
5. **Env-Kompatibilität zum Dauerstand:** Dieselben Variablen
   (`MEDIA_PATH`, `DB_PATH`) über `load_config()` aus der Umgebung;
   die Service-Unit trägt dieselben `Environment=`-Zeilen wie die
   Dauerstand-Unit (`MEDIA_PATH=/mnt/Daten/Pictures`,
   `DB_PATH=%h/ice-viewer-dev/viewer.sqlite3`), damit Rescan und
   Dauerstand garantiert denselben Bestand sehen. Eine
   `EnvironmentFile=`-Zeile fehlt bewusst, solange der Dauerstand
   selbst keine nutzt – keine zweite Env-Quelle nebeneinander pflegen;
   stellt der Dauerstand später auf eine Env-Datei um, zieht der
   Rescan analog nach.
6. **Statistik im Log:** Im Erfolgsfall schreibt der Lauf
   `RESCAN_STATISTIK … added=… updated=… deleted_soft=…` (INFO, gleicher
   Logger) – Auszählung per `journalctl --user -u ice-viewer-rescan`.

## Konsequenzen

- Der Nachtlauf ergänzt Selbstheilung und Watcher, ersetzt keines davon:
  404-/503-Resilienz beim Serve und Live-Erkennung bleiben bindend.
- Aktivierung geschieht manuell (Parent/Betreiber); ohne aktivierten
  Timer ändert sich am Verhalten der App nichts.
- Weiche Löschung bleibt soft (Zeile samt Flags bleibt bestehen), ein
  wiederauftauchendes Bild wird reaktiviert – Markierungen gehen beim
  Nachholen nicht verloren.
- Getestet in `tests/test_nacht_rescan.py`: Skip-Regel (kein DB-Mut,
  Exit 0, Logzeile), idempotenter Kleinscan gegen Temp-Fixture,
  Unit-Datei-Assertions (Timer-Zeit/Persistent, oneshot, Env-Zeilen).
