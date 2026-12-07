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

## Nächtlicher Sicherheits-Rescan (TB-14, ADR-0011)

Planmäßiger Gesamt-Abgleich des SQLite-Katalogs mit dem Dateisystem
(Einmal-Lauf, `deploy/ice-viewer-rescan.service` + `.timer`, User-Units
analog Dauerstand). Einmalig aktivieren:

    systemctl --user enable --now ice-viewer-rescan.timer

Logs und Statistik (added/updated/deleted_soft) im Journal:

    journalctl --user -u ice-viewer-rescan | grep -E 'RESCAN_STATISTIK|MEDINSTAMM'

**Voraussetzung:** Das LUKS-Volume muss zur Laufzeit entsperrt und
gemountet sein (`/mnt/Daten/Pictures` erreichbar). Bei unmontiertem Stamm
kürzt der Lauf sauber ab (Logzeile `MEDINSTAMM_FEHLT … RESKIP`, Exit 0,
keine DB-Mutation) – der Timer produziert dann bewusst keinen
Failure-Eintrag; Details/Entscheidungen: `docs/adr/0011-naechtlicher-rescan-timer.md`.
