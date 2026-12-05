# ADR-0004: Medienverarbeitung – EXIF-Mutation statt Pixelrotation, mutierendes Aufnahmedatum

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 2–7)

## Kontext
Erfahrungswert: TVs, Browser und Handys interpretieren EXIF-Orientation korrekt. Zusätzlich existieren eingescannte Negative ohne brauchbares Aufnahmedatum (Scan-Datum ≠ Aufnahme-Datum). Jellyfin auf dem Produktivserver liest dieselben Ordner.

## Entscheidung
- **Rotation** = Schreiben des EXIF-Orientation-Tags in die Originaldatei (exiftool, konsistent mit v0.1). Keine Pixelrotation, **keine Sicherheitskopien** (bewusster Verzicht, Akzeptanzklausel: nicht-EXIF-fähige Konsumenten könnten falsch herum darstellen).
- **Aufnahmedatum ist mutierbar** (Flag `edit_capture_date`): Schreiben von `-DateTimeOriginal` (und konsistent `-CreateDate`) in die Datei – nutzt auch Jellyfin das korrigierte Datum. Priorität in der App: EXIF → Dateidatum.
- Nach jeder Mutation: Bild-Antwort mit **Cache-Buster** neu ausliefern (Praxis aus v0.1: Cloudflare-Cache umgehen).

## Konsequenzen
- Metadaten-Schreiboperationen laufen über exiftool-Subprocess; Fehlerfälle (schreibgeschütztes Medium) müssen UI-sichtbar sein.
- DB speichert **keine**媒体kopien von Datum/Orientierung – die Datei ist Quelle der Wahrheit.
