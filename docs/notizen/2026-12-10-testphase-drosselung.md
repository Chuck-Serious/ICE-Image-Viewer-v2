# Notiz 10.12.2026 — Testphase-Drosselung (Maske-Limite haushoch)

> **ERLEDIGT (10.12. Abend, User-Freigabe „Rest erledigen"):**
> Rücknahme durchgeführt — Beweislage aus `maske_versuche` (ganze
> Phase): MAX 14 Versuche je (IP, Ziel)-Topf, Spitze 6/Minute. Es
> kam nie großer Druck an. Neue Wahl (User-Unangenemt-Abwägung 3↔
> Sicherheit): ANMELDEN_LIMITE = 10, EINLOESE_LIMITE = 10,
> ANMELDESTATUS_RIEGEL = 30, ANTRAG_RIEGEL = 30 — neuer Mittelstand
> zwischen altem Riegel (3/9, blockierte Tests bei händischem
> Durchklicken) und Testphase (500/1500). Semantik/Mechanik weiter
> unverändert (rollierende Stunde, 127.0.0.1 eigener Topf).

## Motivation

Die am 10.12. eingebaute Anti-Missbrauch-Drossel (`app/maske_limite.py`,
Spec-6c-Ergänzung 10.12. II) blockierte die laufenden Tests massiv:
Account-Wechsel (u. a. Privatmarkierung-Kontrolle „sieht der andere
Benutzer meine privaten Bilder?"), Unlock-Tests und mehrfache
An-/Abmeldungen laufen alle über dieselbe öffentliche IP und trafen
bereits nach 3 Versuchen/Std. je Ziel auf die unsichtbare Wand
(Fehlerbilder: „unbekannt" statt Konto, 401 trotz gültigem Code).

Meilenstein-Doku des Treffers: Ein 4. Einlöseversuch mit NACHWEISLICH
gültigem Code (e52ce…, pruefer2) antwortete 401 „Unbekannter oder
bereits benutzter Code" — Indistinguishable von einem echten Fehlschlag.

## Änderung (TESTPHASE)

`app/maske_limite.py` — Konstanten haushoch gesetzt:

| Konstante | Normalstand | Testphase |
|---|---|---|
| ANMELDEN_LIMITE | 3 | 500 |
| EINLOESE_LIMITE | 3 | 500 |
| ANMELDESTATUS_RIEGEL | 9 | 1500 |
| ANTRAG_RIEGEL | 9 | 1500 |

Mechanik unverändert: rollierende Stunde je öffentlicher IP und Ziel,
jeder Versuch zählt (auch abgewiesene), 127.0.0.1 = eigener Topf.

`tests/test_portal_auth.py` — die drei Grenzfall-Tests säen jetzt die
AKTUELLE Konstante statt magischer Zahlen (3/9). Semantik unverändert:
„Gesät = Limite, knapp darüber = Riegel greift." Tests sind damit
robust gegenüber jeder künftigen Parameterwahl.

## Verifikation

- Voll-Suite: 604 passed (`pytest tests/ --ignore=tests/test_journal.py`;
  test_journal.py ist der bewusste RED-Nagel für S6b, app.journal fehlt noch).
- Deploy auf :8000: NEUSTART AUSSTEHEND (Consent) — bis dahin läuft die
  Instanz mit alten Konstanten weiter.

## Rücknahme + offene Parameterdiskussion (Ticket, nach S5)

Rückweg: Konstanten auf gewünschte Normalwerte setzen, Suite, Deploy.
Offene Fragen für das spätere Ticket (zusammen mit Merkliste):
- Sind 3/h/Je-Ziel richtige Werte für den Live-Betrieb? (Haushalt mit
  mehreren Geräten hinter EINER IP teilt sich den Topf!)
- Separater/larger Topf für `einloesen` vs. `anmelden`?
- UX: `anmeldestatus` antwortet über der Riegel mit „unbekannt" — für
  legitime Nutzer die verwirrendste Ecke (führt zu „bin ich
  ausgesperrt?"-Eindrücken). Dritter Status oder mildere Ablehnung?
- X-Forwarded-For-Thema: bewusst zurückgestellt (Modulkopf-Doku);
  wird relevant spätestens bei S5 Live hinter Reverse-Proxy.

## Verwandte Merkliste (kontextnah, gleiche Ticket-Familie „Zugang")

- Admin-Geräteliste je Benutzer (label/created/last_seen) — zwei
  Geräte desselben Kontos sind im Panel heute ununterscheidbar.
- Notfall-Admin-Zugang ohne offenen Code (Diskussionsstand: versteckte
  Recovery-Angabe im E-Mail-Feld, Versand des Recovery-Codes via
  Signal an die hinterlegte signal_nummer; Voraussetzung: Nummer
  hinterlegt — hat aktuell nur ice.polar).
