# ADR-0008: Stack, i18n und Betrieb

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 2–7)

## Stack
- **FastAPI** (API-first: JSON-API, weil eine native iPhone-App geplant ist – das Web-Frontend konsumiert dieselbe API) + **uvicorn** im Container.
- **Frontend:** Jinja2-Templates + Vanilla-JS (Gesten als eigenes Modul), **PWA**-Manifest; kein React/Node-Build.
- **SQLite** (ADR-0006), **exiftool** im Container (ADR-0004).
- **Docker Compose**: Bildordner als Volumes (wie gewohnt); Media-Pfad als Parameter, deploymentneutral (Prod-Host = bestehender Jellyfin-Server, Details offen). Mount-Reihenfolgenproblematik (LUKS) existiert nur im Dev-System – Prod normal; trotzdem Prestart-Check „Media-Verzeichnis enthält Daten“, sonst startet der Container nicht.

## i18n
- **Vier Sprachen:** Deutsch, Englisch, Französisch, **Schweizerdeutsch** (Gag). Mechanik: JSON-Wörterbücher (kein gettext-Framework), Auslieferung nach **Benutzer-Einstellung**, Default aus Accept-Language; Umstellung live in den Einstellungen.

## Bewusst gestrichen (v2-Minimalismus)
- Keine TV-Kopplung/Steuerungs-Protokolle (Screen-Mirroring reicht) – Slideshow startet in den Einstellungen des gerades bedienenden Geräts.
- Keine Thumbnails, keine Suche, kein Löschen von Bildern (nur Privat-Markierung), kein Inhalts-Dedup.
