# ADR-0006: Datenmodell & Performance

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 2–4)

## Kontext
Produktivsystem: ~20.000 Bilder (Testsystem: 502). Jellyfin läuft parallel auf denselben Ordnern.

## Entscheidung
- **SQLite** (eine Datei im Volume): Benutzer, Geräte/Tokens, Flags, „gesehen“ (pro Nutzer+Bild), Favorit (pro Nutzer), Beschreibung (global pro Bild), Privat-Markierung (global, mit Markierer-Referenz), Upload-Alben-Registry.
- Bild-Schlüssel = **Pfad relativ zum Bildstamm** (bei 20k stabil genug; Hash-basierte Keys wurden bewusst verworfen).
- **Keine Thumbnails** (bewusste Entscheidung des Produkteinhabers: Overhead auf Disk/Traffic nicht wert) – stattdessen Paging/Infinite-Scroll und Lazy Loading der Vollbilder.
- **Medienzugriff ehrlich gecacht** (Privat-Semantik): Sammlungs-API schließt private Bilder sofort aus; Datei-Routen mit `Cache-Control: private` + Revalidierung; Direkt-URLs kurzlebig-signiert. Absolute Tilgung aus fremden Geräte-Caches ist explizit **nicht** garantiert.

## Semantiken
- **Privat:** nur Markierer und Admin sehen das Bild; Entmarkieren: Admin oder Markierer.
- **Favorit/Gesehen:** strikt pro Benutzer.
- **Filter-Defaults:** kein Nutzerfilter gespeichert ⇒ „neueste ungesehene“, sonst letzter Filter des Nutzers; leeres „ungesehen“-Ergebnis zeigt Bestätigung („alles gesehen ✓“) und Rückfall auf den gespeicherten Filter. Letzter Filter wird **pro Gerät** gemerkt.

## Konsequenzen
- Schema-Migrations klein halten (eine Tabellenfamilie); WAL-Modus für parallele Lesezugriffe.
- Keine Photometrik/Indexdienst-Threads nötig – simple Verzeichnisscan-Ingest reicht.
