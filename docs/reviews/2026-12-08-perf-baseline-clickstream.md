# Performance-Baseline: Click-Streaming-Test am Dauerstand (08.12.2026)

## Setup der Messung

- **System unter Test:** ICE-Image-Viewer v2 am Dauerstand `:8000`
  (systemd-User-Unit `ice-viewer-dev.service`),
  Medium: `/mnt/Daten/Pictures` (LUKS), Bestand 540 Bilder /
  2,5 GB, Ø 4,3 MB/Bild, max 31,5 MB.
- **Client-Seite:** Notebook des Product Owners, Weg:
  **Notebook → Cloudflare-Tunnel → SSH-Weiterleitung → Oracle-VPS → Viewer**.
- **Vorgehen:** 30 Bilder händisch durchgeklickt (17:45–17:48);
  parallel Mess-Sampler (2-Sekunden-Takte): CPU-Load, Interface-Bytes
  (Rx/Tx kumuliert), etablierte Verbindungen auf `:8000`,
  SQLite-WAL-Größe. Nachlauf: Journal-Auswertung, DB-Zähler.

## Kernzahlen (Server + Weg)

| Kennzahl | Wert |
|---|---|
| Load 1-min **Peak** während Streaming | **1,86** (von 4 Kernen) |
| Load Normalbetrieb (vor/nach Test) | 0,4–0,8 |
| RAM | 12 GiB frei von 22; File-Cache 11 GiB (Bestand 2,5 GB vollständig cache-warm) |
| Disk `/mnt/Daten` (LUKS) | 6 % belegt; Hot-Bilder faktisch aus RAM-Cache |
| **Transfer kumuliert** | **~75 MB** über den Tunnel |
| **Ø Payload pro betrachtetem Bild** | **~2,5 MB** (unter Bestands-Ø 4,3 — Browser-Cache half) |
| Effektiver Durchsatz im Burst | **~2,1 MB/s ≈ 17 Mbit/s** |
| Burst-Fenster | 17:46:00–17:46:24 (≈ 46 MB in 22 s), zweite Welle ≈ 9 MB |
| Bild-Requests im Journal | 46 (30 Blickkontakte + ~16 Prefetch-Nachbarn — Preload arbeitete korrekt) |
| Fehler im Journal | **0** (`MEDINSTAMM_FEHLT`: 0) |
| WAL-Verhalten | Churn bis ~90 KB, Checkpoint → 0; typisches „gesehen“-UPSERT-Muster |
| DB nach Test | 153 Einträge in `image_views`, keine Anomalien, kein Leak |

## Einzelbild-Latenz (identischer Stand, separat gemessen vor dem Test)

| Objekt | Serverzeit komplett |
|---|---|
| `/api/albums` | 6,6 ms |
| Kleines Bild (2,3 MB) inkl. Auslieferung | 17 ms |
| Großes Bild (14 MB) inkl. Auslieferung | 48–73 ms (stabil über 5 Läufe) |

## Interpretation / Basiswert-Schluss

1. **Der Server ist beim Streaming kein limitierender Faktor.**
   Von `Load 1,86` entfällt nur ein Bruchteil auf den Viewer; Rest ist
   Bodenrauschen (Hermes-Desktop, Jellyfin, Tunnel-Stack).
2. **Der Engpass ist der Transportweg** — gemessene ~17 Mbit/s effektiv
   im Burst passen zu „Cloudflare-Tunnel free tier + SSH-Hop
   single-stream“ auf gestreckter Strecke. Faustformel pro Klick
   (Ø 3 Streifen-Bilder ≈ 13 MB):
   - ≥100 Mbit/s: < 1,5 s  ·  20–50 Mbit/s: 2–6 s  ·  ≤10 Mbit/s: 10–15 s
3. **Empfundene „Zäpfchen“ bei großen Bildern** (12–32 MB) sind
   Tunnel-Familie + Dekodierzeit am Client, NICHT Server-Objekt.
4. **WAL-Muster dokumentiert:** `gesehen`-UPSERTs (ADR-0006-Pflicht)
   erzeugen sichtbare WAL-Churn; Checkpoint-Trimmung ist Teil des
   geplanten Nachtprozesses (Ticket #36, `wal_checkpoint(TRUNCATE)`).

## Wann die Baseline alarmieren sollte

- Load-Peaks beim puren Streaming deutlich **> 2** (4-Kern-Host) ohne
  parallelen Endkodierer/Nachtlauf → Profilaufnahme nötig.
- Ø MB/Bild deutlich **> 4,3** im Tunnelstream → Browser-Cache greift
  nicht mehr (evtl. Cache-Buster-Aggressivität geändert?)
- Journal-Zählung der image-Requests weicht stark von der
  (Klicks × 1,5)-Faustformel ab → Preload-Verhalten defekt?
- WAL dauerhaft **> 100 MB** ohne Rückkehr gegen 0 → Checkpoint-
  Schlinge hakt; prüfen ob Nachtpflege aktiv (#36).
- Falls in Zukunft **Netzniveau misslich wirkt**: Erster Vergleichtest
  via lokalem Weg (LAN, ohne Tunnel) mit `curl -o /dev/null` vom
  Notebook aus; die Differenz zur obigen Tunnelzahl ist die
  Wegverlust-Sektion — erst danach am Server schrauben.

## Nachmerzen zur Weiterentwicklung

- **Anzeigemaßstab („skalierte Varianten für den Streifen, Originale
  nur bei Export“)** stünde in Spannung zur ADR-0006-Entscheidung
  „keine Thumbnails“ — bei Ø 4,3 MB/Bild ist das Fernnutzungsargument
  gestärkt; gehört auf die #39-Mobile-/v2.1-Diskussionsbank.
- Messmethode reproducierbar: Sampler liegt als
  `~/.hermes/cache/scratch/sampler.sh` (Hinweis: Scratch wird geprünt —
  falls Archiv gewünscht, in `deploy/` oder `docs/` kopieren).

*Gemessen & dokumentiert am 08.12.2026, Hermes-Desktop-Sitzung
(Kontext: Abendauswertung des Klick-Tests, User hat 30 Bilder
durchgeklickt und auf dem 30. gemeldet).*
