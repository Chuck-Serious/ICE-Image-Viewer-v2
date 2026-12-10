# T7-Zwischenstand nach S3 + User-Findings (10.12., ~14:30 MEZ)

Dieser Zwischenstand dokumentiert den konsolidierten Stand der Testversion
nach Abschluss der Scheibe S3 und sammelt die ersten Browser-Findings des
Users (siehe §3) — Quelle für die folgende Grill-Runde und die
Scheibengliederung der Weiterarbeit. Er SUPERSEDET keine bindenden
Verträge; Spec-6c (Ausführungsentwürfe @5fffbe0) bleibt die Wahrheit.

## 1. Commits (develop, alles gepusht, origin/develop gleichauf)

| Hash | Art | Inhalt |
|------|-----|--------|
| 42f97b3 | ROT | S1 Einstellungs-Speicher: 5 Nägel (Postalium, lesen()-Default ohne Zeilenanlegen, Roundtrip, Micro-DML ohne Eigen-Commit, Feldkonstanten) |
| 502ec91 | GRÜN | S1: Tabelle `einstellungen` (key/wert) + `app/einstellungen.py` — DB als EINZIGE Konfigquelle, `setzen()` als UPSERT-Micro-DML |
| 476064f | DOC | S1 Docstring-Glättung (Selbstbefund, kein Verhalten) |
| 3a7f077 | ROT | S2 Panel-READ Meldungen + Worker-Naht: 7 Nägel (404-Gate, Defaults, VERBATIM-POST, tage 422 Q12, ENV-Ignore-Nachweis, Template-Nagel, i18n-Keyspace) |
| 11f6f3b | GRÜN | S2: GET/POST `/admin/meldungen`, Worker-Naht `_default_jellyfin_konfig` liest EINZIG DB (ENV-Zeilen aus Drop-in geflogen, SIGNAL_ACCOUNT bleibt ENV), vierter Nav-Slot „Meldungen" |
| 620ddb3 | ROT | S3 Nummern-Editor: 8 Nägel (Gate, LAX-Semantik, Abmeldung→NULL, Anzeige-Contract, Template, i18n, Bestands-Nagel-Ext) |
| 8ea118b | GRÜN | S3: `PUT /admin/users/{id}/signalnummer` (LAX: trim/nicht-leer verbatim, leer = Abmeldung → NULL, KEINE Formatpolitik), `signal_nummer` in GET `/admin/users`, Signal-Spalte nur an Admin-Zeilen, colSpan 5→6, i18n viersprachig. Suite 591 passed |
| 0cd49a4 | I18N | User-verbatim-Politur de-ch `admin.users.signal.*` (+ mitgeschleppte datum/datumsync-Fixe, siehe §4) |

Gesamtbild: **T7-S1/S2/S3 inkl. Live-Proof (Jellyfin-SessionStarted über
DB-only-Konfig, Outbox 9 „versandt") vollständig, Suite 591 green,
Testversion :8000 liefert den Stand.**

Offene T7-Reste:
- S3b Benutzerliste-Revamp (BINDEND, T7-Vermerk 10.12. III): Block „Offene
  Anmeldungen" GESTRICHEN, Freigabe komplett in der Benutzerliste (Knopf an
  hängigen Einträgen, Clipboard-sofort, Anzeige-Fallback bei Clipboard-
  Versagen, Sortierung hängige zuerst, `expires_at` im Bearbeiten-Dialog).
- S4 Testknopf: synchron über Sendenaht, RUNDRUF an alle Admins mit Nummer,
  fixer Test-Einzeiler AUSSERHALB des Katalogs, sichtbare Negativ-Pfade.
- S5 i18n-Parität + gemeinsamer Live-Test mit echter Nummer.
- de-ch-Politur `admin.meldungen.{erfolg,fehler}` (S2-Rest, Erstfassungen
  „Iistellige gspeichert." stehen).

## 2. Betriebsrealität

- Testversion: systemd **User-Unit** `ice-viewer-dev.service` (:8000,
  DEV_AUTOLOGIN demo=admin+pruefer1/2, DB `~/ice-viewer-dev/viewer.sqlite3`).
  Restart ohne sudo: `systemctl --user restart ice-viewer-dev.service`.
- Rescan-Timer: `ice-viewer-rescan.service`, Environment
  `MEDIA_PATH=/mnt/Daten/Pictures`, ExecStart `python -m app.rescan_cli`.
- melden_worker läuft, Jellyfin-Poll-Position folgt live.

## 3. User-Findings vom 10.12. (~14:20, Browser-Review von :8000)

Vorläufige Einordnung — Gegenstand der Grill-Runde, KEINE Fix-Werkstatt:

1. **„Offene Anmeldungen" wird noch angezeigt** — keine Fehlfunktion: das
   Block-Streichen ist Bestandteil der GEPLANTEN Scheibe S3b. Finding
   erhöht die Dringlichkeit, verlangt aber keinen Hotfix vorher.
2. **`ice.polar@gmail.com` als offene Anmeldung sichtbar** — Leben-Datensatz
   im Pending-Bestand (Folgewirkung von F1/S3b).
3. **Derselbe Account auch unter „Benutzer" mit Status „pending (Anfrage
   offen)"** — doppelte Darstellung desselben Sachverhalts an zwei Orten;
   S3b-Kernfrage (was zeigt die Liste nach dem Revamp?).
4. **Ordner-Umbenennung „Wallpaper" → „Logos" in MEDIA_PATH unsichtbar**:
   fehlende/neue Bilder werden im Panel nicht nachvollzogen. Betrifft
   media_scan/rescan-Welt (Timer vs. Watcher vs. manueller Rescan) —
   möglicherweise Deckung mit offenen Issues #44/#45; Klärung nötig.
5. **Section „Meldungen" heißt dem Inhalt nach „Konfiguration"** + Felder
   Jellyfin-URL/API-Schlüssel sollen lang URLs voll anzeigen (Breite).
   Kleiner UI-Punkt, schneidet aber die F6/F7-Rechtschreib-/Struktur-Frage.
6. **Nav-Buttons oben → echte Reiter (Tabs), 5 Stück**: Benutzer, Betrieb,
   Konfiguration (umbenannt aus Meldungen), Logo, Journal. Damit Fallen die
   bisherigen Anker-Slots (slot-benutzer/… mit Scroll-Navigation) weg oder
   werden umgebaut — Architektur-Entscheid (Hash-Routing je Tab).
7. **Neuer Tab „Journal", zeilenweises Log** — QUELLE noch undefiniert:
   Betrieb/Nachtlauf-Protokoll? melden_outbox-Historie? journalctl der Units?
   (Neues Scan-/Rescan-Logmaterial aus F4?) Definition ist Voraussetzung
   jeder Implementation; schneidet F4.

## 4. Review-Rückstand / Buchung

- Beim GRÜN-Commit von S3 (8ea118b) sind die de-ch-Polituren des Users
  (datum/datumsync-Fixe) durch `git add -A` MITGERUNDT worden — inhaltlich
  sauber, trennscharf dokumentiert in 0cd49a4 nachgeholt. Regel-Merkposten:
  User-Edits auf der Platte vor dem Commit prüfen/erst fragen.
- Anhang-Building-Blocks (antrag.* i18n) bleiben als Präjudiz-Rückstand
  notiert (nicht-so-gewollt, Grill-Präjudiz 10.12.).

## 5. Nächster Schritt (vereinbart)

KEINE Hotfixes vor der Grill-Runde: die Findings werden als Design-Baum
ausgegrillt (Reihenfolge Tab-Architektur vs. S3b, Journal-Quelle, F4-
Mechanik, Namens-/Breiten-Cascade), Ergebnis fließt als bindende Ergänzung
in Spec-6c, DANACH Scheibenschnitt ROT/GRÜN wie gehabt.
