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
ANMELDEN_LIMITE: Final[int] = 3

#: Einlöse-Versuche (POST /auth/redeem) je Stunde und IP; Fehlversuche
#: (auch kurz geschätzte Codes) zählen. Überschreitung = 401 wie ein
#: falscher Code (Orakel-Schutz, keine Aufzählung).
EINLOESE_LIMITE: Final[int] = 3

#: Hilfsriegel gegen Adressen-Kundschaft: breit genug, um legitime
#: Maske-Walkthroughs nie zu spüren; schmal genug gegen Bulk-Scans.
ANMELDESTATUS_RIEGEL: Final[int] = 9
ANTRAG_RIEGEL: Final[int] = 9

#: Rollierendes Fenster in Sekunden (Stunde).
SLIDING_FENSTER_SEKUNDEN: Final[int] = 3600
