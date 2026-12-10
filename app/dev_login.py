"""Dev-Autologin: feature-gated Entwicklungszugang (TB-8, ADR-0003).

ZWECK (Prototyp-Schnittstelle): Damit die Filmstreifen-UI (ADR-0005)
ohne den noch fehlenden Portal-Flow (TB-2s UI kommt später) über einen
echten Cookie bedebar ist, legt dieser Endpunkt für erlaubte E-Mails
ein GANZ NORMALES Gerätetoken an – exakt über die bestehende
Sicherheitsmechanik (zufälliges Token, SHA256-Hash in ``devices``,
HttpOnly-Cookie). Es gibt KEINEN Shortcut in produktiven Routen:
Alle /api- und /auth-Endpunkte prüfen weiterhin regulär das Cookie.

FEATURE-GATE: ``Settings.dev_autologin_emails`` (Env ``DEV_AUTOLOGIN_
EMAILS``, CSV). LEER = Feature aus → immer 404, unabhängig vom Payload.

Sicherheitsvereinbarungen:
- Sowohl bei ausgeschaltetem Feature als auch bei unbekannter/
  nicht freigegebener E-Mail wird ausschließlich 404 geantwortet
  (kein Rückschluss, ob das Feature an ist oder ob ein Benutzer
  existiert).
- Das Feature ist ausschließlich für Entwicklungs-Deployments gedacht:
  Wer eine freigegebene E-Mail kennt, erhält gültigen Zugang. In
  Produktionsumgebungen bleibt die Env daher leer/ungesetzt.
- Der Sessionszustand ist identisch zu /auth/redeem: Löschen des
  Geräts (Selbst-Logout via /auth/logout oder Admin-Trennung) beendet
  auch einen Dev-Autologin-Zugang.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlite3 import Connection

from app.deps import get_connection
from app.maske_limite import ANMELDEN_LIMITE
from app.routes_auth import KEY_GESPERRT, normalisiere_email, _maske_versuch
from app.security import (
    COOKIE_MAX_AGE_SECONDS,
    COOKIE_NAME,
    generate_device_token,
    hash_token,
)

router = APIRouter(tags=["Entwicklung"])

#: Label aller via Autologin erzeugten Geräte (Geräteverwaltung, ADR-0003).
DEV_AUTOLOGIN_LABEL = "dev-autologin"


class DevLoginIn(BaseModel):
    """Body von POST /dev/login."""

    email: str


@router.post("/dev/login")
def dev_login(
    nutzlast: DevLoginIn,
    request: Request,
    response: Response,
    conn: Connection = Depends(get_connection),
) -> dict:
    """Legt (feature-gated) ein echtes Gerätetoken als HttpOnly-Cookie an.

    200 → {"status": "ok", "email": ...} plus Cookie wie bei /auth/redeem.
    404 in allen Ablehnungsfällen (Feature aus, E-Mail unbekannt/
    nicht in der CSV-Allowlist, leere Eingabe).
    """
    settings = request.app.state.settings
    erlaubte = settings.dev_autologin_emails
    if not erlaubte:  # Feature aus (leere Env-CSV)
        raise HTTPException(status_code=404, detail="Nicht gefunden")

    email = normalisiere_email(nutzlast.email)
    if not email:
        raise HTTPException(status_code=404, detail="Nicht gefunden")
    # Ergaenzung 10.12. II (User: max. 3 Anmeldeversuche/h je IP, auch
    # mit unterschiedlichen Adressen): GEZAEHLT wird VOR der Allowlist —
    # unbekannte Adressen sind der Scan-Fall. Der vierte Versuch wird
    # unvernehmlich wie jeder andere Ausschluss behandelt (404), aber
    # registriert (Anti-Pendeln).
    if not _maske_versuch(conn, request.client.host, "anmelden",
                          ANMELDEN_LIMITE):
        raise HTTPException(status_code=404, detail="Nicht gefunden")
    if email not in erlaubte:
        raise HTTPException(status_code=404, detail="Nicht gefunden")

    benutzer = conn.execute(
        "SELECT id, gesperrt, email FROM users WHERE email = ?", (email,)
    ).fetchone()
    if benutzer is None:
        raise HTTPException(status_code=404, detail="Nicht gefunden")

    # TB-19b (Issue #20): GESPERRTER Benutzer → 403 statt 404 (die erlaubte
    # E-Mail IST bekannt, der Zugang wird verwehrt); Vertrag TB-23:
    # Key + Platzhalter, KEIN Fertigsatz.
    if benutzer["gesperrt"]:
        raise HTTPException(
            status_code=403,
            detail={"key": KEY_GESPERRT, "platzhalter": {"email": benutzer["email"]}},
        )

    token = generate_device_token()
    moment = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (benutzer["id"], hash_token(token), DEV_AUTOLOGIN_LABEL, moment, moment),
    )
    # T4-Hook (Spec-Anschluss): der Autologin meldet sich als
    # 'einloesung' (Gerätesignatur 'dev-autologin') — synchrones
    # Micro-DML im selben Commit-Kreis wie redeem (EINE Schaltstelle pro
    # Login-Weg; Dedupe kürzt Doppel-Feuer auf die E-Mail, siehe
    # Spec T4-Auslegung).
    from app.melden import EREIGNIS_EINLOESUNG, reise_ein

    reise_ein(conn, EREIGNIS_EINLOESUNG, {
        "email": email,
        "geraet": DEV_AUTOLOGIN_LABEL,
    })
    conn.commit()

    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"status": "ok", "email": email}
