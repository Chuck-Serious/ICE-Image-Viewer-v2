# Abend-Handover 09.12.2026 — Welle 6c, Tag-Abschluss

Zweck: morgens ohne Suchen weiterarbeiten. Alles unten ist geprüft
(git-Zustand, healthz, Suites) — kein „müsste eigentlich" im Text.

## Stand (geprüft)

- develop @ **db80c17**, origin/develop identisch (rev-list 0 0),
  Arbeitsbaum sauber. Suite: **526 passed** (letzte Voll-Läufe 09./10.12.).
- Testversion läuft: systemd-user `ice-viewer-dev.service`, :8000,
  healthz ok. Restart-Befehl: `systemctl --user restart ice-viewer-dev.service`.
- Runner exakt: `cd ~/ICE-Image-Viewer-v2 &&
  /home/ubuntu/ICE-Image-Viewer-v2/.venv/bin/python -m pytest -q`

## Was heute fertig ist (User-bestaätigt)

1. **T1 Anmeldemaske als Zustandsmaschine** (Progressiv-Enthüllung,
   Spec-Ergänzung 10.12.): Grundzustand nur E-Mail + Anmelden;
   anmeldestatus-Erkundung steuert unbekannt/haengig/freigabe; Auto-
   Weiter bei 16 Hexzeichen; keine versteckten Zweitaktionen.
2. **Missbrauch-Bremsen** (10.12. II): 3/h je IP auf Anmelden +
   Einlösen, Riegel 9/h auf Erkundung/Antrag, Länge des Codes völlig
   unsichtbar (kein maxlength, keine Ziffer in i18n), „1234"-Orakel
   via 5-s-Verzögerung. Modul `app/maske_limite.py`, Journal
   `maske_versuche` (räumt sich selbst auf, 25-h-Tail).
3. **Panel-Freigabe-Race gefixt** (db80c17): Code-Anzeige NACH dem
   Listen-Reload (vormals wischte `melde("")` den Code weg). Nagel
   friert Reihenfolge ein.
4. **Volle Kette vom User durchlaufen bestätigt:** ice.polar@gmail.com
   hat sich mit Einladungscode angemeldet (Einlösung erfolgreich).

## Morgen: T2 — Melden-Fundament (READY, keine offenen Fragen)

Strikt nach **Spec-Ergänzung 10.12. III** (docs/reviews/
2026-12-09-wave-spec-6c.md, Ende der Datei) — das ist das Ergebnis
einer /grill-me-Runde mit 5 Entscheidungen, KEINE Annahmen mehr nötig:

- Tabelle `melden_outbox` mit vollem Postalium EINSTIG (keine
  sprache-Spalte!), Index (zustand, naechster_versuch_at).
- Empfaenger als JSON-Array user_ids; `reise_ein()` synchron +
  60-s-Dedupe; Ereignisse anfrage_neu / freigabe (Code Klartext) /
  einloesung (+Besitzer-Selbstinfo falls Nummer).
- KEINE Settings-Ablage in T2 (T7 baut selbst).
- Meldungstexte PAUSCHAL ENGLISCH als Literale in `app/melden.py`
  (bewusste Hausregel-Abweichung); melden.*-Locale-Keys entfallen.
- T7-Vermerk im selben Spec-Abschnitt (Benutzerliste übernimmt
  Freigabe, hängige zuerst, Clipboard-Autokopie, …) — NICHT Teil von T2.

Vorgehen wie gehabt: Spec gelesen → ROT (Nägel: Outbox-Insert,
Dedupe-Fenster, Migrations-Idempotenz) → GRÜN → Voll-Suite →
(Kettenregel: neue Kette vor Übergabe selbst durchspielen) →
Commit/Push. Danach waiting on user: T3-Go (Worker) bzw. Lane T3–T8.

## Danach in der Pipeline (Lane 6c)

T3 Signal-Worker → T4/T5 Hooks (einloesung/devlogin, anfrage/freigabe)
→ T6 Jellyfin-Poller → T7 Panel „Meldungen" (inkl. T7-Vermerk-Umbau
Benutzerliste!) → T8 Gültigkeitstagem-Feld → T9 Abnahme.
Randnotiz: Wallpapers-Interim 555(JPG)+556(HEIC) bleibt bis #44.

## Offene Baustellen außerhalb 6c (Backlog, nicht dringend)

- Issues offen: #44 (Zwillings-Entwirrung F1=c/F2 bindend), #45
  (Rescan-UNIQUE-500), #39, #38, #28, #18, #16, #15, #12, #11, #10,
  #9, #8, #1.
- de-ch-Feinschliff der Maske-Texte (`antrag.*`, `einloesung.*`)
  wartet auf User-Wortlaut (verbatim-Politik).
- Bestands-Einladungscodes (pruefer1/pruefer2/demo-Umkreis) laufen am
  16.12. ab — T7/T8-Feld (Gültigkeitstage) macht das künftig
  einstellbar; bis dahin rein informativ.

## Heiße Regale für morgen früh

- **Anmelde-Limits betreffen auch uns:** eigene Testreihen von einer
  IP zählen mit (3/h je Ziel). Journal-Reset:
  `DELETE FROM maske_versuche WHERE ip='127.0.0.1';` auf
  `~/ice-viewer-dev/viewer.sqlite3` (Service vorher stoppen ist beim
  SQLite-Tempo unnötig, aber kannst du machen).
- DEV_AUTOLOGIN: demo@example.com (Admin) + pruefer1/pruefer2; Feature
  aus → 404; Antrags-/Sperren-Tests nur mit NICHT-autologin-Adresse.
- skill `software-development/ice-image-viewer-dev` +
  `references/house-conventions.md` sind aktuell (Masken-Stufe +
  Probe-Endpoint + Bremsen dokumentiert).

## Fragen offen?

Keine blockierenden. Ein Detail: Für T3 (Signal-Worker) ist der
Meldungswortlaut pauschal englisch entschieden, aber Schmuckfrage
(Emoji, Signaturzeile ja/nein) nicht — klärt sich beim T3-GRÜN mit
dem User in einem Satz.
