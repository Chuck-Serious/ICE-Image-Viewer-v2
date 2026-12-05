# ADR-0007: Upload-Flow

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 2–4)

## Entscheidung
- Upload (Flag `upload`) landet in Album **`Uploads/<Benutzer>-<JJJJ-MM-TT>`**.
- Hochlader sehen ihr eigenes Upload-Album sofort; **alle anderen erst nach Admin-Freigabe** (Album sichtbar schalten – Admin kuratiert/einsortiert die Bilder).
- Upload-Bedienung erfolgt in den **Einstellungen oberhalb des Bildes** (Wunsch des Produkteinhabers, Runde 7), nicht in einer Albenansicht.
- Duplikate: Dateiname-Kollision erhält Suffix; kein Inhalts-Hash-Vergleich in v2.

## Konsequenzen
- Upload-Endpoint validiert Mime/Größe; Ziel liegt innerhalb des Bildstamms (Path-Traversal-Schutz).
- Admin-Oberfläche minimum: Albumsichtbarkeit togglen + Bilder ggf. verschieben (Dateisystem-Operation).
