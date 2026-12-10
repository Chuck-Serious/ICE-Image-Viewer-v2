# Notiz 10.12.2026 (später Abend) — Nachsitz-Runde: vier Fixes/Tickets geschlossen

> **Sitzungsende (User: „Schluss, alles festhalten bis zur nächsten Runde").**
> HEAD `02b7ca6`, develop gepusht, Dauerstand deployed+aktiv, Voll-Suite **649 passed**.

## Was diese Runde brachte (chronologisch)

1. **Greifer im Leerzustand gefixt** (User-Finding der Tagessicht, pruefer1).
   Ursache: `#filmstreifen` (position:fixed) bildet einen **Stapelkontext** —
   die Kind-Greifer mit z:55 verloren DENNOCH gegen das Overlay (z:50),
   obwohl der Zahlenvergleich stimmt. Beweis via `elementFromPoint`.
   Fix: beide Greifer hängen am **body** und sind `position:fixed`;
   Bestandsnagel in test_web_ui.py genagelt (Markup-Nest + fixed).
   **Von User live bestätigt.**

2. **F2 — Privat-Markierer-Anzeige** (`1152b87`): `/api/views/state`
   liefert für ADMINS zusätzlich `privat_von` (E-Mail des letzten
   Markierers); Nicht-Admins stets None (ADR-0006 Errate-Verbot intakt).
   UI: stille Zeile „privat von …" unter dem Privat-Flag im
   Metadaten-Panel; eigene Markierung schwenkt sofort mit.
   **Von User live bestätigt** („Beim Flag Privat ist der Markierer zu
   sehen").

3. **TB-10 — Beschreibung erfassen** (`3508985`): `images.beschreibung`
   TEXT als isolierter ALTER-Block; `POST /api/images/{pfad}/beschreibung`
   (Guard `edit_description` 401/403 VOR Validierung, trim, NUR Weißraum
   = löschen/NULL, Deckel 2000 → 422 vor Schreib, 404 unbekannt);
   Lesekette (Album-Liste, Quersicht, get_active_image) reist mit; FE:
   Textarea wird gefüllt, Knopf speichert (Flag-Gate), Toast
   `beschreibung.gespeichert` — **i18n 4×91 Keys Parität; die de-ch
   Fassung („Beschreibung gspeichert.") ist Erstfassung, wartet auf
   User-Politur.** **Von User live bestätigt** („Beschreibung geht").

4. **TB-46 (#46) — Gerätelabel „OS · Browser"** (`02b7ca6`): reine
   Funktion `geraeteLabel(ua, plattform)` in viewer.js; UA-Parsen
   CLIENT-seitig (Issue-Entscheid). Kaskadenordnung bindend genagelt:
   Android VOR Linux, Edge/Opera/Samsung VOR Chrome-Token, Safari nur
   ohne Chrome. Payload der Einlösung ruft sie (60er-Schnitt bleibt).
   **Bestand unangetastet** (kein Retro-Fit; dev-autologin-Konstante
   unberührt; GENAU EINE Erzeugungsstelle). Funktionsprobe mit 7 echten
   UAs via node. Live-Proof (neues Gerät einlöst → Profil „Gerät:") steht
   noch aus, liegt beim User.

## Analyse (nicht umgesetzt — User-Entscheid noch offen): Sprachwahl-Umfang

User-Befund: Umschalten auf fr/en wirkt kaum (nur dynamischer JS-Katalog,
z.B. „Ouvrir l'administration"). **ANALYSE-ERGEBNIS: spec-konform, kein
Defekt.** Bindend: Wellenspec 07.12. — TB-23c = „Vollübersetzungen de
(extrahiert aus TEXTE), fr, en, de-ch", also NUR der JS-Textkatalog (91
Keys); statisches HTML-Chrome + Admin-Panel sind hartes Deutsch,
„Impressum-i18n" explizites Nicht-Ziel. Mechanik selbst bewiesen
(`<html lang>` folgt der Resolver-Kette live). **Drei Wege vorgelegt,
User noch unentschieden:** (1) Issue „Chrome-i18n" anlegen (empfohlen),
(2) direkt umsetzen (Viewer-Chrome machbar, Admin-Panel groß), (3) so
lassen. → nächster Runde vorgelegt.

## Offene Punkte für die nächste Runde

- **#44/#45 (Alt-Codes)** — terminiert auf den **16.12.** (bindend).
- **Journal-Skip-Anomalie** — Live-Proof vom User ausstehend
  (docs/notizen/2026-12-10-journal-skip-nachtrag.md).
- **Sprachwahl-Umfang** — Entscheid aus obiger Analyse (Weg 1/2/3).
- de-ch-Toasts (TB-10/Beschreibung) — User-Politur ausständig.
- TB-46 Live-Proof (Gerätelabel bei frischer Einlösung).

## Arbeitsweise (hat sich wieder bewährt)

ROT→GRÜN je Scheibe, Nägel nachziehen, Voll-Suite vor jedem Push,
Langsprecher-Regel: User-Report → erst Analyse gegen die Spec, dann
Fix. Kein Fancy.
