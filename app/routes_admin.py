"""Admin-Routen des Benutzerportals (TB-2, ADR-0003).

Vereinfachte Absicherung gemäß Ticket: statischer Vergleich des Headers
X-Admin-Token gegen settings.admin_token (timing-sicher); die eigentliche
Admin-Authentifizierung folgt in TB-3.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.deps import get_connection
from app.routes_auth import normalisiere_email
from app.schema import FLAG_COLUMNS
from app.security import generate_invite_code, invite_expiry, tokens_match


def require_admin(request: Request) -> None:
    """Gate: gültiger X-Admin-Token erforderlich (vereinfacht bis TB-3)."""
    supplied = request.headers.get("x-admin-token", "")
    settings = request.app.state.settings
    if not supplied or not tokens_match(supplied, settings.admin_token):
        raise HTTPException(status_code=401, detail="Ungültiger oder fehlender Admin-Token")


router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(require_admin)])


class EmailIn(BaseModel):
    """Body mit einer E-Mail-Adresse."""

    email: str


@router.get("/pending")
def liste_offene_anfragen(conn=Depends(get_connection)) -> dict:
    """Zeigt alle offenen Zugangsanfragen (pending) für den Admin."""
    zeilen = conn.execute(
        "SELECT id, email, requested_at, status FROM pending_requests"
        " WHERE status = 'pending' ORDER BY requested_at"
    ).fetchall()
    return {"items": [dict(z) for z in zeilen]}


@router.post("/approve")
def approve_freigeben(payload: EmailIn, conn=Depends(get_connection)) -> dict:
    """Gibt eine E-Mail frei und erzeugt einen weitergebenden Einösecode (ADR-0003).

    Existiert eine pending_request, wird sie auf 'approved' gesetzt. Der
    Benutzer wird benötigt, damit der Code direkt an ein Konto gebunden
    ist (Flags zunächst 0; der Admin vergibt Rechte via /admin/users-Nachtrag
    oder direkten DB-Update später).
    """
    email = normalisiere_email(payload.email)
    if not email:
        raise HTTPException(status_code=422, detail="E-Mail fehlt")

    conn.execute(
        "UPDATE pending_requests SET status = 'approved'"
        " WHERE email = ? AND status = 'pending'",
        (email,),
    )

    benutzer = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if benutzer is None:
        moment = datetime.now(timezone.utc).isoformat()
        cursor = conn.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, moment),
        )
        benutzer_id = cursor.lastrowid
    else:
        benutzer_id = benutzer["id"]

    code = generate_invite_code()
    erstellt = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (code, benutzer_id, erstellt.isoformat(), invite_expiry(erstellt).isoformat()),
    )
    conn.commit()
    return {"email": email, "code": code}


class NewUserIn(BaseModel):
    """Body von POST /admin/users (Voreintrag mit Flags, ADR-0003)."""

    email: str
    download: bool = False
    upload: bool = False
    rotate: bool = False
    mark_private: bool = False
    edit_description: bool = False
    edit_capture_date: bool = False
    is_admin: bool = False


@router.post("/users", status_code=201)
def lege_benutzer_an(payload: NewUserIn, conn=Depends(get_connection)) -> dict:
    """Trägt einen Benutzer vorab mit Flags ein und erzeugt seinen Einösecode (ADR-0003).

    Dies ist der Weg „Admin hinterlegt E-Mails vorab“: Der Account existiert
    ab sofort mit seinen Flags, erst die Einlösung des Codes legt ein Gerät an.
    """
    email = normalisiere_email(payload.email)
    if not email:
        raise HTTPException(status_code=422, detail="E-Mail fehlt")
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise HTTPException(status_code=409, detail="E-Mail bereits hinterlegt")

    flag_werte = {flag: int(getattr(payload, flag)) for flag in FLAG_COLUMNS}
    spalten = ",".join(FLAG_COLUMNS)
    platzhalter = ",".join("?" * len(FLAG_COLUMNS))
    cursor = conn.execute(
        f"INSERT INTO users (email, {spalten}, is_admin, created_at)"
        f" VALUES (?, {platzhalter}, ?, ?)",
        (email, *flag_werte.values(), int(payload.is_admin),
         datetime.now(timezone.utc).isoformat()),
    )

    code = generate_invite_code()
    erstellt = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (code, cursor.lastrowid, erstellt.isoformat(), invite_expiry(erstellt).isoformat()),
    )
    conn.commit()
    return {"email": email, "code": code}
