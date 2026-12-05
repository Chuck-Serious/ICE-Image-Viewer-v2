# Glossar – ICE-Image-Viewer v2

Fachbegriffe des Projekts. Neue Begriffe sofort ergänzen (Consumer-Regeln: `docs/agents/domain.md`).

| Begriff | Bedeutung |
|---|---|
| **Album** | Ein Unterverzeichnis unterhalb des Bildstammverzeichnisses; die zentrale Navigationseinheit. |
| **Bildstammverzeichnis (image root)** | Der im Container eingebundene Ordner (`/app/images`), der per Bind-Mount auf einen Host-Pfad zeigt (klassisch `/mnt/Daten/Pictures`). |
| **Logo** | Kleingrafik, klassisch unter `Logos/` separat einge.mountet; in v0.1 doppelt gemountet (siehe ADR-Backup) |
| **Orientation** | EXIF-Tag, das die hardware-/kameraseitige Rotation eines Bildes beschreibt; die App setzt es **direkt in der Originaldatei** (exiftool `-overwrite_original`). |
| **Cache-Buster** | Zeitstempel in URL/Session, der Clients (bes. Cloudflare) zwingt, frisch gedrehte Bilder neu zu laden statt aus dem Cache. |
| **Tracer Bullet** | Ticket-Typ: vertikal durch alle Schichten gehenderMinimal-Schnitt (von Ticket v2 Pocock `to-tickets`). |
| **Legacy** | Der v0.1-Code, unverändert unter `legacy/` archiviert als Referenz für den Neubau. |
