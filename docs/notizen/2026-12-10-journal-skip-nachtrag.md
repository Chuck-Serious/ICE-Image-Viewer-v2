# Notiz — Journal-Nachtrag „Skip mitjournalisieren" (verschoben, 10.12. 22:15)

## Anlass (User-Bericht, Live-Situation)
Neue Bilddatei in Wallpapers/ gelegt, Handrescan im Panel gestartet:
Panel meldete „Rescan übersprungen: Bildstamm nicht erreichbar (nichts
wurde geändert)." — gleichzeitig erschien das Bild Sekunden später in
der Slideshow. Journal zeigte: 21:59:27 Serve-Rescan „0 neu", 22:02:06
Watcher-Rescan „1 neu".

## Befunde (belegt, Terminal 10.12.)
1. Journal-Zeiten sind UTC (+00:00); User-Verwirrung „Zukunft/
   Vergangenheit" war reiner Zeitzonenunterschied (MEZ = UTC+1).
   Spaltenkopf „Zeit (UTC)" sagt es, wird aber leicht überlesen.
2. Race-Kette: Handrescan lief zu EARLY (Copy gerade erst fertig → „0
   neu" ist EHRlich), inotify-Watcher feuerte debounced danach und
   ingestierte („1 neu") → Slideshow zeigt das Bild ab da.
3. BLINDE STELLE S6b: ein RESKIP (isdir-Guard) schreibt KEINE Journal-
   Zeile — die Panel-Meldung „übersprungen" ist mit dem Journal nicht
   gegenprüfbar. (Auch:_skip-Pfad des Nachtlaufs bucht, aber der
   guarded_rescan-Skip vor dem Innendurchlauf tut es nicht.)

## Beschlossen (User 10.12.: „merke dir für später")
- NACHTRAG, nicht Teil von S3b: RESKIP in guarded_rescan mitjournali-
  sieren (quelle=rescan, „Skip: Bildstamm nicht erreichbar", herkunft
  als Anhang) — ROT→GRÜN mit Nagel, JEDOCH erst nach dem aktuellen
  Scheibenzug (S3b→S4→S5) bzw. beim nächsten Journal-Kontakt.
- Optional, unpriorisiert: zusätzliche Ortszeit-Anzeige im Journal-
  Reiter (Tooltip oder zweite Spalte) — Kernkopf „Zeit (UTC)" bleibt.
