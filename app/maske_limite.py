"""Zugangsmissbrauch-Bremsen der Anmeldemaske (Spec-6c-Ergänzung 10.12. II).

Rollierende Stundensperre je IP-Adresse und Ziel ('anmelden', 'einloesen',
'anmeldestatus', 'antrag'). Die Grenzen stehen als BENANNTE Konstanten
(Hausregel: kein Env-Creep, kein Panel-Flip). Über der Limite verhalten
sich die Endpunkte unvernehmlich wie im Normal-Ablehnungszustand: kein
Rückschluss auf die Sperre, kein abweichender Fehlerkörper.

Hinweis zur IP: FastAPI liefert request.client.host (Direktverkehr der
Testversion). Hinter reverse Proxies ware X-Forwarded-For zu werten —
eigenes Thema, hier bewusst nicht ausgeklügelt.
"""

from typing import Final

#: Anmeldeversuche (POST /dev/login) je Stunde und IP — der von der Maske
#: ausgelöste "Druck"; ein Druck zahlt genau einmal.
#:
#: !!! TESTPHASE (User 10.12., Abend): fuer laufende Tests haushoch
#: gesetzt (User-Wechsel, Privat-Markierungen,Account-Unlock-Tests
#: brauchen hunderte Wechsel je Stunde). NORMALSTAND waere 3 —
#: Ruecknahme + Parameterdiskussion bewusst offen, siehe
#: docs/notizen/2026-12-10-testphase-drosselung.md.
#: Anmeldeversuche je öffentlicher IP und rollierender Stunde.
#: Rücknahme der Testphase-Drosselung am 10.12. (Notiz
#: docs/notizen/2026-12-10-testphase-drosselung.md): Testphase 500
#: erreichte in der ganzen Phase nie mehr als 14 Treffer je
#: (IP, Ziel)-Topf — Normalstand 3 würde aktives Testing wieder
#: verstellen; 10/Std. ist der herkömmliche Normalbetriebs-Mittelweg.
ANMELDEN_LIMITE: Final[int] = 10

#: Einlöse-Versuche (POST /auth/redeem) je Stunde und IP; Fehlversuche
#: (auch kurz geschätzte Codes) zählen. Überschreitung = 401 wie ein
#: falscher Code (Orakel-Schutz, keine Aufzählung). TESTPHASE: 500
#: (Normalstand 3, Ruecknahme offen — s. Notiz oben).
#: Rücknahme mit ANMELDEN_LIMITE (10.12.): Normalstand 3, Testphase
#: 500, jetzt 10 — gleiche Beweislage (max 7 je Topf in der Phase).
EINLOESE_LIMITE: Final[int] = 10

#: Hilfsriegel gegen Adressen-Kundschaft: breit genug, um legitime
#: Maske-Walkthroughs nie zu spüren; schmal genug gegen Bulk-Scans.
#: TESTPHASE: 1500 (Normalstand 9, Ruecknahme offen — s. Notiz oben).
#: Rücknahme mit den Limiten (10.12.): Normalstand 9, Testphase 1500,
#: jetzt 30 — Walkthrough-Testing (Maske durchprobieren) bleibt frei,
#: Bulk-Scan-Fenster bleibt schmal.
ANMELDESTATUS_RIEGEL: Final[int] = 30
ANTRAG_RIEGEL: Final[int] = 30

#: Rollierendes Fenster in Sekunden (Stunde).
SLIDING_FENSTER_SEKUNDEN: Final[int] = 3600
