"""Benutzerportal-Routen: Code-Einlösung und Sitzung (TB-2, ADR-0003).

Keine Passwörter: Der Nutzer löst einen Einmalcode ein und erhält ein
langlebiges Gerätetoken als HttpOnly-Cookie; in der DB liegt nur der
SHA256-Hash.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from app.deps import get_connection, get_settings
# REVIEW 10.12.: Modulkopf-Import statt funktionslokaler Blöcke —
# app.melden importiert NUR stdlib (kein Zurückimport möglich), der
# alte "Kreis"-Kommentar in den Hooks war eine unzutreffende Kopie.
from app.melden import (
    EREIGNIS_ANFRAGE_NEU,
    EREIGNIS_EINLOESUNG,
    reise_ein,
)
from app.maske_limite import (
    ANMELDEN_LIMITE,
    ANMELDESTATUS_RIEGEL,
    ANTRAG_RIEGEL,
    EINLOESE_LIMITE,
    SLIDING_FENSTER_SEKUNDEN,
)
from app.i18n import ANGEBOT_SPRAECHEN, anfangssprache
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


def sitzung_aus_cookie(request: Request, conn):
    """Löst das Gerätetoken-Cookie zu (Benutzer, Gerät) auf – oder None.

    Verglichen wird ausschließlich über den SHA256-Hash; Klartext-Tokens
    tauchen nie in der Datenbank auf (ADR-0003).

    TB-19b (Issue #20, bindend): ein GESPERRTER Benutzer (``users.gesperrt``)
    hat ab hier KEINE Sitzung mehr — der zentrale Check lässt die laufende
    Session beim NÄCHSTEN Request sterben (/auth/me → 401, Flags-Guards →
    401, Panel → 303). Marks bleiben unberührt; das Entsperren stellt die
    Geräteanbindung wieder her, ohne dass sich der Nutzer neu anmelden muss.
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    sitzung = conn.execute(
        "SELECT u.*, d.id AS device_id, d.label AS device_label, d.last_seen_at"
        " FROM devices d JOIN users u ON u.id = d.user_id"
        " WHERE d.token_hash = ?",
        (hash_token(token),),
    ).fetchone()
    if sitzung is not None and sitzung["gesperrt"]:
        return None
    return sitzung


#: Fehlertext-Key für die Login-Abweisung gesperrter Benutzer (TB-19b,
#: TB-23-Platzhalter-Policy: NUR Key + Platzhalter, nie ein Fertigsatz).
KEY_GESPERRT = "anmeldung.gesperrt"


class RedeemIn(BaseModel):
    """Body von POST /auth/redeem."""

    code: str
    label: str


def normalisiere_email(email: str) -> str:
    """Trimmt und kleinschreibt E-Mail-Adressen (eindeutige Benutzerkennung)."""
    return email.strip().lower()


def _maske_versuch(conn, ip: str, ziel: str, limite: int) -> bool:
    """Ergaenzung 10.12. II: registriert den Versuch im rollierenden
    Stundenfenster und teilt mit, ob die IP noch innerhalb der Limite
    liegt. Gezaehlt wird JEDER Aufruf — auch abgelehnte und solche
    über der Limite (sonst pendelt ein Angreifer gratis)."""
    from datetime import timedelta

    grenze = (datetime.now(timezone.utc)
              - timedelta(seconds=SLIDING_FENSTER_SEKUNDEN)).isoformat()
    schon = conn.execute(
        "SELECT COUNT(*) FROM maske_versuche"
        " WHERE ip = ? AND ziel = ? AND ts >= ?",
        (ip, ziel, grenze),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO maske_versuche (ip, ziel, ts) VALUES (?, ?, ?)",
        (ip, ziel, jetzt_iso()),
    )
    # Journal-Pflege im Selbstdurchlauf: Zeilen, die weit ausserhalb des
    # Fensters liegen, sterben hier still (Index-Range, Mikro-DML).
    conn.execute(
        "DELETE FROM maske_versuche WHERE ts < ?",
        ((datetime.now(timezone.utc)
          - timedelta(seconds=25 * 3600)).isoformat(),),
    )
    conn.commit()
    return schon < limite


class EmailIn(BaseModel):
    """Body mit einer E-Mail-Adresse."""

    email: str


@router.post("/request-access", status_code=202)
def request_access(payload: EmailIn, request: Request,
                   conn=Depends(get_connection)) -> dict:
    """Nimmt eine Zugangsanfrage entgegen → pending_request (ADR-0003).

    Der Admin sieht die Anfrage unter /admin/pending und kann sie freigeben;
    automatisch passiert hier nichts.
    """
    email = normalisiere_email(payload.email)
    if not email:
        raise HTTPException(status_code=422, detail="E-Mail fehlt")
    # Ergaenzung 10.12. II: breiter Anti-Scan-Riegel — im Ueberschreitfall
    # still 202 ohne INSERT (fuer den Aufrufer unlesbar).
    if not _maske_versuch(conn, request.client.host, "antrag",
                          ANTRAG_RIEGEL):
        return {"status": "pending"}
    # User-Finding 10.12.: Wiederholungsklicks/(Re-)Submits hatten BLIND
    # inserted — zwei offene Anmeldungen fuers dieselbe E-Mail im Panel.
    # Idempotenz pro OFFENER Anfrage: liegt fuer die E-Mail bereits eine
    # pending-Zeile, wird NICHT noch eine erzeugt; der Antwort-status
    # 'haengig' lässt das FE den passenden Text ("noch hängig") zeigen.
    offen = conn.execute(
        "SELECT id FROM pending_requests WHERE email = ? AND status = 'pending'",
        (email,),
    ).fetchone()
    if offen is not None:
        return {"status": "haengig"}
    conn.execute(
        "INSERT INTO pending_requests (email, requested_at, status) VALUES (?, ?, 'pending')",
        (email, jetzt_iso()),
    )
    # T5-Hook (Spec-Anschluss): der frische Antrag IST die Meldung
    # 'anfrage_neu' — synchrones Micro-DML im selben Commit-Kreis;
    # der idempotente 'haengig'-Zweig oben feuert bewusst NICHT
    # (Wiederholungsklicks bleiben meldungsstumm, Dedupe-Vertrag).
    reise_ein(conn, EREIGNIS_ANFRAGE_NEU, {"email": email})
    conn.commit()
    return {"status": "pending"}


@router.post("/anmeldestatus")
def anmeldestatus(payload: EmailIn, request: Request,
                  conn=Depends(get_connection)) -> dict:
    """Zustandserkundung der Progressiv-Enthuellung (Spec-Ergaenzung 10.12.).

    Die Maske kuendigt nach einer Anmelden-Ablehnung nur DEN naechsten
    Schritt. 'haengig' = offene pending-Anfrage; 'freigabe' = Konto
    existiert UND ein unbenutzter, unabgelaufener Einladungscode liegt
    vor; sonst 'unbekannt'. Bewusst EIGENER Endpoint: das
    dev-login-404 ohne Rueckschluss (dev_login.py) bleibt unangetastet.
    Bereits eingeloste Konten ohne Code laufen vollziehbar wieder durch
    den Antrag (Freigabe erzeugt einen frischen Code — Wiedereintritt).
    """
    email = normalisiere_email(payload.email)
    if not email:
        return {"status": "unbekannt"}
    # Ergaenzung 10.12. II: Riegel — im Ueberschreitfall 'unbekannt'
    # (wie kein Antrag; Adressen-Kundschaft lohnt nicht).
    if not _maske_versuch(conn, request.client.host, "anmeldestatus",
                          ANMELDESTATUS_RIEGEL):
        return {"status": "unbekannt"}
    offen = conn.execute(
        "SELECT 1 FROM pending_requests WHERE email = ? AND status = 'pending'"
        " LIMIT 1",
        (email,),
    ).fetchone()
    if offen is not None:
        return {"status": "haengig"}
    moment = datetime.now(timezone.utc)
    code_zeilen = conn.execute(
        "SELECT ic.expires_at FROM invite_codes ic"
        " JOIN users u ON u.id = ic.user_id"
        " WHERE u.email = ? AND ic.used_at IS NULL",
        (email,),
    ).fetchall()
    for zeile in code_zeilen:
        if datetime.fromisoformat(zeile["expires_at"]) > moment:
            return {"status": "freigabe"}
    return {"status": "unbekannt"}


@router.post("/redeem")
def redeem(payload: RedeemIn, response: Response, request: Request,
           conn=Depends(get_connection), settings=Depends(get_settings)) -> dict:
    """Löst einen Invite-Code in ein dauerhaftes Gerätetoken ein (ADR-0003).

    Der Code muss bekannt, ungenutzt und nicht abgelaufen sein. Das Token
    geht nur als HttpOnly-Cookie an den Client; in devices.token_hash liegt
    ausschließlich der SHA256-Hash.
    """
    # Ergaenzung 10.12. II: Einloesensperre — über der Limite antwortet
    # der Endpunkt EXAKT wie bei falschem Code (kein Orakel, keine
    # Aufzaehlung); gezaehlt werden auch scheiternde Versuche.
    if not _maske_versuch(conn, request.client.host, "einloesen",
                          EINLOESE_LIMITE):
        raise HTTPException(
            status_code=401,
            detail="Unbekannter oder bereits benutzter Code")

    code_zeile = conn.execute(
        "SELECT id, user_id, expires_at, used_at FROM invite_codes WHERE code = ?",
        (payload.code,),
    ).fetchone()

    if code_zeile is None or code_zeile["used_at"] is not None:
        raise HTTPException(status_code=401, detail="Unbekannter oder bereits benutzter Code")
    if datetime.fromisoformat(code_zeile["expires_at"]) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="Code abgelaufen")

    # TB-19b (Issue #20): gesperrte Benutzer werden beim LOGIN abgewiesen —
    # bevor ein Gerät entsteht. Vertrag TB-23 (Key + Platzhalter, kein Satz).
    benutzer_zeile = conn.execute(
        "SELECT email FROM users WHERE id = ? AND gesperrt = 1",
        (code_zeile["user_id"],),
    ).fetchone()
    if benutzer_zeile is not None:
        raise HTTPException(
            status_code=403,
            detail={"key": KEY_GESPERRT, "platzhalter": {"email": benutzer_zeile["email"]}},
        )

    # TB-23b (#27): Accept-Language-INIT im Signup-/Einlöse-Pfad — die
    # EINlösende Person spricht hier zum ersten Mal mit eigenem Browser-
    # Kopf. Griffe bewusst NUR bei users.sprache NULL (Vorschreib-/Alt-
    # bestand, vor TB-23b erzeugt): Eine bereits getroffene Wahl bleibt
    # unangetastet.
    sprach_zeile = conn.execute(
        "SELECT sprache, email FROM users WHERE id = ?",
        (code_zeile["user_id"],),
    ).fetchone()
    if sprach_zeile["sprache"] is None:
        conn.execute(
            "UPDATE users SET sprache = ? WHERE id = ?",
            (anfangssprache(request.headers.get("accept-language")),
             code_zeile["user_id"]),
        )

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
    # T4-Hook (Spec-Anschluss): die Einloesung IST die Meldung 'einloesung'
    # — synchrones Micro-DML in DIESEM Commit-Kreis (der Worker versendet
    # spaeter; Sponsor der Zeile ist hier). Geraetelabel ist Metrik, nicht
    # Anlass-Identitaet (siehe Spec T4-Auslegung, Dedupe je E-Mail).
    reise_ein(conn, EREIGNIS_EINLOESUNG, {
        "email": sprach_zeile["email"],
        "geraet": payload.label,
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
    return {"status": "ok"}


@router.get("/me")
def me(request: Request, conn=Depends(get_connection)) -> dict:
    """Wer bin ich? Benutzerdaten, Flags und Gerätekennung aus dem Cookie (ADR-0003).

    Ohne gültiges Gerätetoken: 401. Bei erfolgreichem Zugriff wird
    devices.last_seen_at aktualisiert (Geräteverwaltung, ADR-0003).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")

    conn.execute(
        "UPDATE devices SET last_seen_at = ? WHERE id = ?",
        (jetzt_iso(), sitzung["device_id"]),
    )
    conn.commit()

    # TB-8 (ADR-0005 „Ohne Recht: ausgrauen“): Das Frontend berechnet die
    # Grauschaltung aus DENSELBEN wirksamen Flags wie die Guards (inkl.
    # Admin-Bypass). Import verzögert, da app.guards seinerseits
    # sitzung_aus_cookie aus diesem Modul bezieht (Import-Zyklus meiden).
    from app.guards import user_flags

    return {
        "email": sitzung["email"],
        "is_admin": bool(sitzung["is_admin"]),
        "device_label": sitzung["device_label"],
        "flags": user_flags(sitzung),
        # TB-23b (#27): gespeicherte Sprachwahl (NULL = keine eigene Wahl
        # getroffen) — das FE kann sie für Persistenz-Checks ablesen.
        "sprache": sitzung["sprache"],
    }


class SpracheIn(BaseModel):
    """Body von PUT /auth/me/sprache."""

    sprache: str


@router.put("/me/sprache")
def setze_meine_sprache(payload: SpracheIn, request: Request,
                        conn=Depends(get_connection)) -> dict:
    """Persistiert die Sprachwahl des angemeldeten Benutzers (TB-23b, #27).

    ORTSENTSCHEID (Issue bietet 'PATCH /api/users/me/sprache' oder eine
    bestehende User-Settings-Route an): Diese Route lebt bewusst neben
    ``GET /auth/me`` im auth-Router — dieselbe sitzung_aus_cookie-Naht,
    kein zweites Rollenmodell, kein neuer Router; „/api"-Prefix bleibt
    den Katalog-/Views-Endpoints vorbehalten.

    Persistenzziel ist ``users.sprache`` (Spalte existiert seit TB-23a) —
    die Wahl überlebt damit Session-Clear und Neuanmeldung. Ohne gültige
    Session 401; eine nicht angebotene Marke → 422 und KEINE Mutation.
    Akzeptiert werden die Häuskonvention-Normalformen (kleingeschrieben,
    '_' ↔ '-', getrimmt) der vier Angebotssprachen.
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        raise HTTPException(status_code=401, detail="Kein gültiges Gerätetoken")

    marke = payload.sprache.strip().lower().replace("_", "-")
    if marke not in ANGEBOT_SPRAECHEN:
        raise HTTPException(status_code=422, detail="Unbekannte Sprache")

    conn.execute(
        "UPDATE users SET sprache = ? WHERE id = ?",
        (marke, sitzung["id"]),
    )
    conn.commit()
    return {"sprache": marke}


@router.post("/logout")
def logout(request: Request, response: Response,
           conn=Depends(get_connection), settings=Depends(get_settings)) -> None:
    """Meldet dieses Gerät ab: devices-Zeile löschen und Cookie entfernen (ADR-0003).

    Ohne gültiges Token wird einfach nichts gelöscht – Logout ist
    folglich immer erfolgreich (idempotent).
    """
    token = request.cookies.get(COOKIE_NAME)
    if token:
        conn.execute("DELETE FROM devices WHERE token_hash = ?", (hash_token(token),))
        conn.commit()
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
