# Issue Tracker: GitHub

Dieses Projekt nutzt **GitHub Issues** im Repo `Chuck-Serious/ICE-Image-Viewer-v2` als Issue-Tracker.

## Konventionen

- **Anlegen:** Via GitHub-Weboberfläche oder REST-API (`POST /repos/Chuck-Serious/ICE-Image-Viewer-v2/issues`)
- **Auth:** Fine-grained PAT (liegt lokal in `~/ai/github token`, gescoped auf dieses Repo), genutzt via git credential store
- **Tickets** folgen dem `to-tickets`-Format: Tracer-Bullets mit blockierenden Abhängigkeiten (als Text im Ticket-Body, Feld `Blocked by: #N`)
- **Specs:**_resultierende Specs aus `to-spec` werden als Issue mit Label `spec` angelegt und in `docs/` versioniert

## Labels (Defaults der Matt-Pocock-Skills)

| Label | Bedeutung |
|---|---|
| `needs-triage` | Frisch, noch nicht kategorisiert |
| `needs-info` | Information fehlt (Frage an Autor) |
| `ready-for-agent` | Genug Kontext für autonome Bearbeitung |
| `ready-for-human` | Braucht menschliche Entscheidung/Hände |
| `wontfix` | Bewusst zurückgestellt |

Zusätzliche projektspezifische Labels: `spec`, `enhancement`, `deployment`.
