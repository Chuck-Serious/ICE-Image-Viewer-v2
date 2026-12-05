# ICE-Image-Viewer v2

Neubau des ICE-Image-Viewers (Foto-Alben im Heimnetz via Cloudflare-Tunnel).

- `legacy/` – unveränderter Stand von v0.1 (Flask-App), nur als Referenz
- `docs/adr/` – Architekturentscheidungen (Nummern fortlaufend)
- `docs/agents/` – Konfiguration für Agent-Skills (Issue-Tracker, Domain-Regeln)
- `GLOSSARY.md` – Fachbegriffe des Projekts
- `.scratch/` – Arbeitsflächen für Tickets/Entwürfe (lokal)

## Prozess

Anforderungen entstehen über die Matt-Pocock-Skill-Pipeline:
`grill-with-docs` (Interview → ADRs) → `to-spec` (Lastenheft) → `to-tickets` (Tracer-Bullets) → `tdd` / `implement-spec` (Umsetzung).

Issues: https://github.com/Chuck-Serious/ICE-Image-Viewer-v2/issues
