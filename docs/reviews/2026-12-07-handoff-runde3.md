# Handoff 07.12.2026 — Stand nach Runde 3 (Build 6a8f31b248)

## Wo wir stehen

- `develop` @ `17dcdfb` (gepusht), Suite **110 passed / 5 skipped**.
- Dauerstand :8000 läuft als systemd-User-Unit `ice-viewer-dev.service`,
  `MEDIA_PATH=/mnt/Daten/Pictures`, Dev-Login `demo@example.com`,
  Admin-Token `dev-admin-token` (Repo-Konstante), DB `~/ice-viewer-dev/viewer.sqlite3`.
- Katalog aktuell: 43 Bilder Rescan-Zuwachs (neu: Cube 23, Triumph 14);
  Stamm enthält nur noch `Logo.png` (+ Unterordner) — `#root` sei „Technik".

## Diese Runde gelandet (ältere Wellen siehe Dossiers unten)

- `d9616f0`: „Als privat" als Checkbox im Metadaten-Panel (Flag-Gating
  `mark_private` bleibt; Bulk-State liefert `privat` wahrheitsgetreu nur
  für Admin/Markierer — ADR-0006-Ratbarkeit); Resilienz: Medienstamm weg
  → 503.
- `6d3e08d`: 503-Gate VOR `/api/albums` + `/albums/{name}/images`
  (Dropdown-Fall), Logzeile `MEDINSTAMM_FEHLT Nutzer=… Album=…` in
  journalctl; FE: zentraler OK-Dialog (Abmelden+Reload,
  Überschreibschutz); `HEAD` auf Bildroute freigeschaltet (Sonde).
  Runtime-Verifikation der ganzen Kette durchgeführt (503 → Dialog →
  OK → Abmeldung → Normbetrieb nach Rücklegen).
- `17dcdfb`: `/media/logo.png` (öffentlich, aus MEDIA_PATH-Stamm,
  onerror-Blendung) als Anmeldelogo; `#root` filtert aus dem Dropdown;
  Boot fällt auf erstes Album **mit Bildern** zurück (User-Befund
  „hakelige Anmeldung").

## Bindende User-Entscheide (07.12.)

1. Medienstamm weg ⇒ keine 20-Kandidaten-Serie: sofort freundlicher
   OK-Dialog + Abmeldung; Albumliste prüft `isdir` vor Antwort.
2. Jeder 503/Soft-Delete-Anlass loggt Nutzer/Album/Zeit (journalctl
   grep-freundlich).
3. `Logo.png` im Stamm = Anmeldelogo; `#root` kein Benutzer-Album.
4. „Alle Alben"-Quersicht gewünscht → als #17 spezifiziert.

## Offene Tickets (Specs stehen in den Ticketkörpern)

- **#17** Alle-Alben-Quersicht (nächste Bauwelle, größter Nutzen)
- **#16** Admin-Filter „Nur gelöschte anzeigen"
- **#13** inotify-Watcher, **#14** nächtlicher Rescan (Jellyfin-Parallele)

## Feinheiten für die nächste Sitzung

- Badge = SHA-256-Content-Hash aller Static-Assets → nach jeder Änderung
  Badge-Echo an den User melden (Lesson 2026-12-06).
- Kernel-Cache-Kurier: cache-buster-fremde Wiederkehr eines bereits
  gelöschten Bildes zeigt evtl. noch bis Buster-Wechsel Altstand
  (dokumentiert; kein Bug, belongs to Cache-Strategie).
- User testet hands-on und meldet Details; Punkt-Fixe sofort, Rest
  ehrlich als Review-Rückstand kennzeichnen.
