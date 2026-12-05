# ADR-0002: Themenliste für den Neubau (offen bis zum Grilling)

**Datum:** 2026-12-05
**Status:** Aufgelöst – alle Themen durch ADR-0003 … 0008 entschieden (Grilling-Runde 1–7, 2026-12-05); Spec: `docs/SPEC.md`

## Kontext

Beim Grobanalyse von v0.1 kristallisierten sich Fragestellungen heraus, die für v2 entschieden werden müssen. Diese Liste ist der Fahrplan für das Grilling und wird nach den Interviews in einzelne ADRs aufgelöst.

## Offene Fragen

1. **Technologie-Stack:** Wieder Flask? Oder FastAPI/starlette, oder gar statischer Generator? Grundlage: Single-User-Heimnetz + Cloudflare Tunnel.
2. **Betrieb:** Weiter Docker/Compose? Wie wird der Merge-Reihenfolge-Feher (LUKS-Mount vor Containerstart) prinzipiell gelöst?
3. **Zugriffsschutz:** Offen wie v0.1, Basic Auth, oder richtig (Users/Sessions)?
4. **Schreiboperationen:** Rotation überschreibt Original-EXIF – gewollt? Oder JCD-Arbeitskopie + Unberührbarkeit der Originale?
5. **Medien-Spektrum:** Nur Fotos (png/jpg/gif/bmp) wie bisher, oder Videos?
6. **Performance:** Thumbnails/Caching – nötig für große Sammlungen?
7. **Upload:** Bleibt es reine Ansicht, oder.Dateiupload/Verwaltung im Web?

## Entscheidung

Wird je Thema in eigenen ADRs (0003+) festgehalten, sobald gepgrilt.
