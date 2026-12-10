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
ANMELDEN_LIMITE: Final[int] = 500

#: Einlöse-Versuche (POST /auth/redeem) je Stunde und IP; Fehlversuche
#: (auch kurz geschätzte Codes) zählen. Überschreitung = 401 wie ein
#: falscher Code (Orakel-Schutz, keine Aufzählung). TESTPHASE: 500
#: (Normalstand 3, Ruecknahme offen — s. Notiz oben).
EINLOESE_LIMITE: Final[int] = 500

#: Hilfsriegel gegen Adressen-Kundschaft: breit genug, um legitime
#: Maske-Walkthroughs nie zu spüren; schmal genug gegen Bulk-Scans.
#: TESTPHASE: 1500 (Normalstand 9, Ruecknahme offen — s. Notiz oben).
ANMELDESTATUS_RIEGEL: Final[int] = 1500
ANTRAG_RIEGEL: Final[int] = 1500

#: Rollierendes Fenster in Sekunden (Stunde).
SLIDING_FENSTER_SEKUNDEN: Final[int] = 3600
