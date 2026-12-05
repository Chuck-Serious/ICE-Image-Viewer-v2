# ADR-0005: UI – Drei Zonen, Wischgesten, Speichern-beim-Zurückkehren

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 6–7; Visual Contract: `docs/prototypes/ui-layout.html`)

## Entscheidung

### Layout (Browser wie Handy, ein Konzept)
- **Zentrum:** Aktuelles Bild – Handy: Vollbild; Browser: so groß wie das Fenster.
- **Filmstreifen:** links das vorherige (Chronik), rechts das nächste gemäß Filter/Sortierung; kein eigenes Widget, die Nachbarn lugen als Antizipation herein.
- **Einstellungen (oben):** Browser: Leiste, per Maus an den oberen Rand aufziehbar. Handy: nach **unten wischen** öffnet sie **bildüberdeckend in Vollbildgröße**, nach oben wischen schließt sie.
- **Metadaten & Beschreibung (unten):** analog gespiegelt (Browser: unterer Rand; Handy: nach **oben wischen**, überdeckt Bild, enthält Textfeld).
- **Benutzerportal** ist kein eigener Bereich: aufgegangen in den Einstellungen (Profil, eigene Geräte, Abmelden, Sprache/Theme-Defaults).

### Inhalte
- *Einstellungen:* Filter & Sortierung · Slideshow (Start/Dauer 3/5/10/30 s) · Dark Mode (Default: System) · Sprache · Upload · Als-Privat · Download · Profil · Abmelden.
- *Metadaten:* Aufnahmedatum (editierbar bei Flag) · Kameratyp · Dateiname · Größe · Orientierung mit Dreh-Buttons (je Flag) · Favorit-Checkbox · Beschreibungstext (je Flag).

### Interaktionsregeln
- **Wischen:** links/rechts = blättern, **Wrap-around** am Ende/Anfang des Filters mit Hinweis („wieder am Anfang“).
- **Speichern-beim-Zurückkehren:** Änderungen in Einstellungen und Metadaten-Zone werden **beim Zuklappen der Zone committed und wirksam**; Rotation löst Neuladen des Bildes mit Cache-Buster aus.
- **Filterwechsel:** Sprung zum ersten Treffer des neuen Filters.
- **Ohne Berechtigung: ausgrauen** (nicht verstecken), Tooltip nennt die benötigte Berechtigung; Mengengerüst nach Erstnutzung prüfen („ob es zuviel wird“).

## Konsequenzen
- Kein React/SPA-Build: Jinja-Templates + Vanilla JS + PWA-Manifest (installierbar auf iOS-Home-Screen als Vorstufe zur späteren nativen App).
- Gestenlogik als isoliertes, testbares JS-Modul (Pointer Events, keine Library).
