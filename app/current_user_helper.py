"""Nutzer-Auflösung aus dem Gerätetoken-Cookie (TB-6).

Bewusster Thin Wrapper statt Extraktion: `sitzung_aus_cookie` bleibt in
app/routes_auth.py (deps.py-Risiko wegen paralleler TB-3-Umbauten).
Hier wird sie lediglich importiert und mit 401-Semantik versehen.

Vereinheitlichungsabsicht: Sobald TB-3 die Nutzer-Auflösung als gemeinsame
Dependency konsolidiert, wandert dieser Wrapper dorthin und die Aufrufer
wechseln auf die geteilte Dependency – der Import hier markiert die Stelle.
"""

from fastapi import HTTPException, Request

from app.routes_auth import sitzung_aus_cookie


def aktueller_nutzer_oder_401(request: Request, conn):
    """Löst das Gerätetoken-Cookie zum Benutzer – oder wirft 401 (ADR-0003)."""
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")
    return sitzung
