# ADR-0001: v0.1 als Legacy-Archiv, Neubau ohne Übernahme des Codes

**Datum:** 2026-12-05
**Status:** Angenommen

## Kontext

Der ICE-Image-Viewer v0.1 (Flask, ~130 Zeilen `app.py`) ist eine funktionsfähige Minimal-App: Album-Navigation, EXIF-Anzeige, Rotation via exiftool, Cloudflare-Cache-Busting. Bekannte Schwächen: Flask-Dev-Server mit `debug=True` öffentlich gebunden, kein Schutz, Rotation überschreibt Original-EXIF, kein Thumbnail-Caching, Mini-Bugs.

Es steht ein Neubau (v2) an. Der Stand von v0.1 liegt zusätzlich im (privaten) Repo `ICE-Image-Viewer-v0.1`; das lokale Dateisystem hält die Referenzkopie.

## Entscheidung

- Der komplette v0.1-Quelltext wandert **unverändert** nach `legacy/` in dieses Repo.
- v2 wird **neu entwickelt**; Code wird nicht inkrementell migriert, sondern als Referenz konsultiert.
- Anforderungen an v2 entstehen über die Matt-Pocock-Pipeline (`grill-with-docs` → `to-spec` → `to-tickets` → `tdd`/`implement-spec`).

## Konsequenzen

- ✅ Kein Technologie-Backlash: neue Stack-Entscheidung (ADR-0002 ff.) frei wählbar.
- ✅ Altbewährtes (EXIF-Rotation, Cache-Busting-Problem, Mount-Reihenfolge!) bleibt als Wissen erhalten und fließt ins Glossar/ADRs ein.
- ⚠️ Bis zur Feature-Parität ist v2 im Alltag nicht nutzbar; v0.1-Container läuft solange weiter (Entwicklungssystem).
