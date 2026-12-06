"""Benutzerportal-Routen: Code-Einlösung und Sitzung (TB-2, ADR-0003).

Keine Passwörter: Der Nutzer löst einen Einmalcode ein und erhält ein
langlebiges Gerätetoken als HttpOnly-Cookie; in der DB liegt nur der
SHA256-Hash.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from app.deps import get_connection, get_settings
from app.schema import FLAG_COLUMNS
from app.security import (
    COOKIE_MAX_AGE_SECONDS,
    COOKIE_NAME,
    generate_device_token,
    hash_token,
)

router = APIRouter(prefix="/auth", tags=["Benutzerportal"])


def jetzt_iso() -> str:
    """Aktueller UTC-Zeitpunkt als ISO-String (eindeutig sortier- und parsebar)."""
    return datetime.now(timezone.utc).isoformat()


class RedeemIn(BaseModel):
    """Body von POST /auth/redeem."""

    code: str
    label: str


@router.post("/redeem")
def redeem(payload: RedeemIn, response: Response, request: Request,
           conn=Depends(get_connection), settings=Depends(get_settings)) -> dict:
    """Löst einen Invite-Code in ein dauerhaftes Gerätetoken ein (ADR-0003).

    Der Code muss bekannt, ungenutzt und nicht abgelaufen sein. Das Token
    geht nur als HttpOnly-Cookie an den Client; in devices.token_hash liegt
    ausschließlich der SHA256-Hash.
    """
    code_zeile = conn.execute(
        "SELECT id, user_id, expires_at, used_at FROM invite_codes WHERE code = ?",
        (payload.code,),
    ).fetchone()

    if code_zeile is None or code_zeile["used_at"] is not None:
        raise HTTPException(status_code=401, detail="Unbekannter oder bereits benutzter Code")
    if datetime.fromisoformat(code_zeile["expires_at"]) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="Code abgelaufen")

    token = generate_device_token()
    moment = jetzt_iso()
    conn.execute(
        "UPDATE invite_codes SET used_at = ? WHERE id = ?",
        (moment, code_zeile["id"]),
    )
    conn.execute(
        "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (code_zeile["user_id"], hash_token(token), payload.label, moment, moment),
    )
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
    return {"status": "ok"}
