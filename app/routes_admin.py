"""Admin-Routen des Benutzerportals (TB-2, ADR-0003).

Vereinfachte Absicherung gemäß Ticket: statischer Vergleich des Headers
X-Admin-Token gegen settings.admin_token (timing-sicher); die eigentliche
Admin-Authentifizierung folgt in TB-3.
"""

import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from app.deps import get_connection
from app.journal import lese_journal
from app.melden_worker import signal_rpc_sender

# ── Spec-6c/T7 S4: Testknopf ──
#: Fixer englischer Einzeiler der Testsendung — bewusst KEIN Eintrag im
#: melde_text-Katalog (T2-Vertrag: „Testmeldung nicht im Katalog"):
#: sie ist keine Betriebsmeldung, nur ein Lebendigkeitsnachweis der Naht.
TESTMELDUNG_TEXT: Final[str] = (
    "ICE-Image-Viewer test message: this is a synchronized round-trip "
    "probe, no action required.")

#: Sendernaht des Testknopfs — MODULATTRIBUT bewusst (Tests injizieren
#: einen Fake-Sender via monkeypatch); Werkseinstellung ist der Echt-
#: Sender der Melden-Naht (erbt SIGNAL_RPC_TIMEOUT_SEKUNDEN intern —
#: hier dreht der Knopf am GLEICHEN Stellrad wie der Worker):
_TEST_SENDER = signal_rpc_sender

from app.einstellungen import (
    INVITE_GUELTIGKEIT_TAGE,
    JELLYFIN_API_KEY,
    JELLYFIN_URL,
    lesen,
    setzen,
)
from app.guards import require_admin as _guards_require_admin
from app.config import APP_VERSION
from app.i18n import anfangssprache, fehlertext, loese_sprache
from app.logo_pool import loesche_logo, pool_auflistung, speichere_logo
from app.melden import EREIGNIS_FREIGABE, reise_ein
from app.medienstamm import letzte_rescan_statistik
from app.nachtlauf import lese_bericht
from app.routes_auth import normalisiere_email, sitzung_aus_cookie
from app.routes_web import statik_version, vorlagen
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
def approve_freigaben(payload: EmailIn, request: Request,
                      conn=Depends(get_connection)) -> dict:
    """Pendant des Panel-Endpunkts mit X-Admin-Token-Gate (Automatisierung).

    Ruft denselben Freigabe-Kern wie POST /admin/freigaben (TB-19b):
    ein Codepfad, zwei Türen (Header-Token vs. Panel-Session).
    """
    return freigabe_kern(conn, payload.email,
                         request.headers.get("accept-language"))


def freigabe_kern(conn, email_roh: str,
                  accept_language: str | None = None) -> dict:
    """Gibt eine E-Mail frei und erzeugt einen weitergebenden Einlösecode (ADR-0003).

    Existiert eine pending_request, wird sie auf 'approved' gesetzt. Der
    Benutzer wird benötigt, damit der Code direkt an ein Konto gebunden
    ist (Flags zunächst 0; der Admin vergibt Rechte via /admin/users-Nachtrag
    oder direkten DB-Update später). GETEILTER KERN (TB-19b, Issue #20):
    sowohl der bestehende per X-Admin-Token gesicherte Endpunkt
    /admin/approve als auch der panel-seitige POST /admin/freigaben
    (Session) fahren durch DIESEN einen Codepfad — „existierendes
    POST /admin/approve wiederverwenden“.

    TB-23b (#27): Neuanlage durch Sprach-INIT — users.sprache erhält die
    Stufe-2-Auflösung des requestseitigen Accept-Language-Kopfs, sonst
    Fallback 'de' (app.i18n.anfangssprache).
    """
    email = normalisiere_email(email_roh)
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
            "INSERT INTO users (email, sprache, created_at) VALUES (?, ?, ?)",
            (email, anfangssprache(accept_language), moment),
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
    # T5-Hook (Spec-Anschluss): die Freigabe IST die Meldung 'freigabe'
    # — synchrones Micro-DML im selben Commit-Kreis; der Code geht im
    # KLARTEXT mit (Spec 10.12. III: Signal = privater Kanal). Hier im
    # GETEILTEN Kern (TB-19b) feuert der Hook automatisch für BEIDE
    # Route-Oberflächen (Panel-Session UND X-Admin-Token).
    reise_ein(conn, EREIGNIS_FREIGABE, {"email": email, "code": code})
    # Spec-6c/T7 S6b Schreiber D: die Freigabe journalisiert (WER-/WEM-
    # Kontext email; der CODE bleibt AUs dem Journal — Nur-Reproduktions-
    # Prinzip für geheime Zeichenketten).
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Freigabe: {email} (Einlösecode erzeugt)",
        details={"benutzer_id": int(benutzer_id)},
    )
    conn.commit()
    return {"email": email, "code": code}


# ══════════════ Admin-Panel-SEITE (TB-19a, Issue #19, W0.4) ══════════════
#
# Eigener Router, weil der obige API-Router PREFIX-seitig den Header-Gate
# require_admin (X-Admin-Token, serverseitige Automatisierung) trägt –
# die Panel-Seite verwendet hingegen die REGULÄRE Sitzung des Portals
# (Gerätetoken-Cookie, aufgelöst via sitzung_aus_cookie; KEINE zweite
# Session-Art, W0.4: „gleiche Auth-Infrastruktur“).
#
# KONVENTIONS-ENTSCHEID TB-19a (dokumentiert, Issue #19):
# - keine/ungültige Session  → 303 Redirect auf '/' (Anmeldemaske).
#   Begründung: Für eine BROWSER-Seite ist der Redirect das Pendant zum
#   401 der API – der FE-Handler (viewer.js) landet bei 401 ohnehin auf
#   der Anmeldemaske; wir ersparen ihm den Umweg über einen JSON-Fehler.
# - gültige Session, is_admin = 0 → 404 mit DEMSELBEN Körper wie eine
#   unbekannte Route ({'detail': 'Not Found'}). Begründung: Issue-Konvention
#   „keine Infoleak – gleiche Antwort wie unbekannte Route“: Nicht-Admins
#   erfahren weder Existenz noch Status des Panels. (Eine bloße 403 würde
#   dagegen verraten, dass /admin existiert.) Die Guards-Konvention 401/403
#   (guards.require_admin) bleibt für die API-Endpoints unverändert.
panel_router = APIRouter(include_in_schema=False)


def erfordere_panel_admin(request: Request, conn=Depends(get_connection)):
    """Session-Gate für Panel-ACTION-Endpoints (TB-19b, Issue #20).

    Anders als die PANEL-SEITE (303-Redirect, s. Modulkommentar oben)
    antworten die AJAX-Endpoints der Benutzerverwaltung durchgehend 404:
    - ohne/ungültige Session  → 404 'Not Found'
    - gültige Session ohne is_admin → 404 'Not Found' (ADR-0006-Ratbarkeit:
      Panel-Management-Endpunkte verraten Nicht-Admins nichts).
    Zurückgegeben wird die Sitzungszeile des Administrators.
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None or not sitzung["is_admin"]:
        raise HTTPException(status_code=404, detail="Not Found")
    return sitzung


#: Router für die Panel-ACTIONS der Benutzerverwaltung (TB-19b): gleiche
#: reguläre Session-Authentifizierung wie die Panel-Seite, kein
#: X-Admin-Token im HTML (der Browser schickt sowieso nur Cookies).
panel_api_router = APIRouter(
    dependencies=[Depends(erfordere_panel_admin)], include_in_schema=False
)


@panel_api_router.get("/admin/users")
def benutzerliste(conn=Depends(get_connection)) -> dict:
    """Komplette Benutzerverwaltungs-Liste für das Panel (TB-19b, Issue #20).

    ANTWORTVERTRAG (Reihenfolge ist Prominenz-Vertrag, Test genagelt):
    {"pending": [offene Zugangsanfragen (dict je Zeile)],
     "nutzer":  [alle Benutzerkonten mit id, email, flags (wirksam,
                 Admin-Bypass wie in /auth/me), is_admin, gesperrt,
                 pending (offene Anfrage zu dieser E-Mail)]}
    """
    from app.guards import user_flags

    pending_zeilen = [
        dict(zeile)
        for zeile in conn.execute(
            "SELECT id, email, requested_at, status FROM pending_requests"
            " WHERE status = 'pending' ORDER BY requested_at, id"
        )
    ]
    offene_emails = {}
    for zeile in conn.execute(
            "SELECT email, requested_at FROM pending_requests"
            " WHERE status = 'pending' ORDER BY requested_at, id"):
        offene_emails.setdefault(
            zeile["email"].strip().lower(), zeile["requested_at"])
    # Spec-6c/T7 S3b: expires_at der OFFENEN Einlösung je Benutzer
    # (frühestes ungenutztes invite; genutzte Codes zählen nicht mehr —
    # die Anzeige im Bearbeiten-Dialog zeigt NUR die lebende Frist).
    expiring = {
        zeile["user_id"]: zeile["expires_at"]
        for zeile in reversed(list(conn.execute(
            "SELECT user_id, expires_at FROM invite_codes"
            " WHERE used_at IS NULL ORDER BY expires_at")))
    }
    nutzer = [
        {
            "id": zeile["id"],
            "email": zeile["email"],
            "flags": user_flags(zeile),
            "is_admin": bool(zeile["is_admin"]),
            "gesperrt": bool(zeile["gesperrt"]),
            "pending": zeile["email"].strip().lower() in offene_emails,
            # Spec-6c/T7 S3: die Anzeige der Empfangsnummer reist mit
            # (None = keine Nummer hinterlegt / bewusst abgemeldet).
            "signal_nummer": zeile["signal_nummer"],
            # Spec-6c/T7 S3b: Anfragezeit (für die Zeilen-Sortierung
            # „hängige zuerst, innerhalb nach Anfragezeit") und die
            # Frist der offenen Einlösung (Editor-Anzeige).
            "anfrage_am": offene_emails.get(
                zeile["email"].strip().lower()),
            "einloesung_expires_at": expiring.get(zeile["id"]),
        }
        for zeile in conn.execute("SELECT * FROM users ORDER BY email")
    ]
    # F3 (Grill-Runde 3): hängige Anträge zuerst — INNERHALB nach
    # Anfragezeit (älteste zuerst, Feux-de-prominenz aus der alten
    # Sammelliste), dann Rest alphabetisch (SQL-basieller Linien).
    nutzer.sort(key=lambda n: (
        0 if n["pending"] else 1,
        n["anfrage_am"] or "",
        n["email"],
    ))
    return {"pending": pending_zeilen, "nutzer": nutzer}


class SignalNummerIn(BaseModel):
    """Body von PUT /admin/users/{id}/signalnummer (Spec-6c/T7 S3).

    Bewusst EIN einfaches Textfeld: der Editor kennt KEINE
    Formatpolitik (keine Plus/Ziffern-Prüfung) — trimmen und
    nicht-leer ist die ganze Regel; nach Trim leer heißt bewusste
    „keine Meldungen"-Abmeldung. Falscheingaben entdeckt der
    Live-Test (Testknopf/Rundruf, S4), nicht das Panel."""

    signal_nummer: str = ""


@panel_api_router.put("/admin/users/{benutzer_id}/signalnummer")
def setze_signal_nummer(benutzer_id: int, satz: SignalNummerIn,
                        conn=Depends(get_connection)) -> dict:
    """Signal-Empfangsnummer EINES Benutzers setzen/löschen (T7 S3).

    LAX-Vertrag (Spec-6c, bindend): randweiße Abschneiden, dann
    nicht-leer VERBATIM in ``users.signal_nummer`` (KEINE Plus/Ziffern-
    Formatpolitik); leer nach Trim → NULL = bewusste Abmeldung — der
    Empfängerkreis der Meldekette trifft die Zeile danach nicht mehr
    (melden.NUMMER_BELIEFERBAR_SQL, hier NICHT erneut ausformuliert).
    404 'Not Found' für unbekannte IDs (Muster /admin/sperren);
    Router-Dependency erfordere_panel_admin deckt die Session ab.
    """
    zeile = conn.execute(
        "SELECT id FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Not Found")
    nummer = (satz.signal_nummer or "").strip()
    conn.execute(
        "UPDATE users SET signal_nummer = ? WHERE id = ?",
        (nummer or None, benutzer_id),
    )
    # Spec-6c/T7 S6b Schreiber D: Nummern-Setzen/Löschen journalisieren —
    # die NUMMER selbst bleibt draußen (Secret-Disziplin des Journals).
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Signal-Nummer {'gesetzt' if nummer else 'gelöscht'} "
        f"für Benutzer #{benutzer_id}",
    )
    conn.commit()
    return {"id": benutzer_id, "signal_nummer": nummer or None}


@panel_api_router.post("/admin/freigaben")
def panel_freigabe(payload: EmailIn, request: Request,
                   conn=Depends(get_connection)) -> dict:
    """Freigabe einer pending-Anmeldung aus dem Panel (TB-19b, Issue #20).

    REUSE: fährt durch denselben Freigabe-Kern wie das bestehende
    POST /admin/approve (freigabe_kern) — Konto + Einladungscode +
    'approved', nur eben hinter der Panel-Session statt dem Header-Token.
    """
    return freigabe_kern(conn, payload.email,
                         request.headers.get("accept-language"))


class MeldungenIn(BaseModel):
    """Body von POST /admin/meldungen — die DREI Panel-Felder (T7/S2).
    Werte kommen VERBATIM in die Ablage (kein serverseitiger Trim); nur
    invite_gueltigkeit_tage wird normalisiert (Ganzzahl-Text)."""

    jellyfin_url: str
    jellyfin_api_key: str
    invite_gueltigkeit_tage: str


@panel_api_router.get("/admin/meldungen")
def meldungen_lesen(conn=Depends(get_connection)) -> dict:
    """Liest die Meldungs-Einstellungen für das Panel (T7/S2).

    Defaults: leere Jellyfin-Werte (Überwachung aus), tage '7'
    (Spec Q12-Default, INVITE_VALIDITY_DAYS bleibt bis T8 gebunden).
    """
    return {
        "jellyfin_url": lesen(conn, JELLYFIN_URL, ""),
        "jellyfin_api_key": lesen(conn, JELLYFIN_API_KEY, ""),
        "invite_gueltigkeit_tage": lesen(conn, INVITE_GUELTIGKEIT_TAGE, "7"),
    }


@panel_api_router.post("/admin/meldungen")
def meldungen_speichern(payload: MeldungenIn,
                        conn=Depends(get_connection)) -> dict:
    """Speichert die Meldungs-Einstellungen aus dem Panel (T7/S2).

    Ablage: einstellungen-Tabelle via setzen() als Micro-DML, der
    Endpunkt COMMITTET selbst (hier herrscht er über die Transaktion).
    VALIDIERUNG (Spec Q12-Bereich): invite_gueltigkeit_tage Ganzzahl
    1–30, sonst 422; url/key VERBATIM — die Worker-Naht trimmt beim
    Lesen, die Ablage tut nichts (leere Werte = bewusste Leerung,
    legale Disabled-Fassung).
    """
    try:
        tage = int(payload.invite_gueltigkeit_tage.strip())
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="invite_gueltigkeit_tage: Ganzzahl 1-30 erwartet")
    if not 1 <= tage <= 30:
        raise HTTPException(
            status_code=422,
            detail="invite_gueltigkeit_tage: Ganzzahl 1-30 erwartet")
    setzen(conn, JELLYFIN_URL, payload.jellyfin_url)
    setzen(conn, JELLYFIN_API_KEY, payload.jellyfin_api_key)
    setzen(conn, INVITE_GUELTIGKEIT_TAGE, str(tage))
    # Spec-6c/T7 S6b Schreiber D: Konfiguration-Speichern journalisieren —
    # die WERTE (URL/Key) bleiben draußen, nur die AKTION ist Geschichte.
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Konfiguration gespeichert (Gültigkeit {tage} Tage)",
    )
    conn.commit()
    return {"status": "ok"}


@panel_api_router.post("/admin/meldungen/test")
def meldungen_testsendung(conn=Depends(get_connection)) -> dict:
    """Testknopf (Spec-6c/T7 S4): SYNCHRONE Sendung über die Sendernaht
    (signal_rpc_sender), bewusst OHNE Outbox/Dedupe-Puffer/Worker —
    das Ergebnis (empfangen oder misslungen) kehrt IM SELBEN Ruf zurück,
    damit das Panel ehrlich antworten kann (kein stiller ACK).

    - Empfangskreis: RUNDRUF an ALLE Admins mit signal_nummer
      (User-Entscheid 10.12.); NULL/Trim-leere Nummern fallen still
      heraus, Doppelnummern genau einmal (Worker-Muster).
    - Keine erreichbare Nummer im Kreis → 409 mit strukturierter Meldung
      (NICHT stilleLeere Sendung).
    - Sendernaht-Missfolg → 502; der MISSFOLG wandert zusätzlich ins
      Journal (quelle=admin), der Erfolg ebenso — Endzustände bleiben
      sichtbar (S6b-Philosophie).
    - Text: fixer englischer Einzeiler ALS MODULKONSTANTE —
      außerhalb des melde_text-Katalogs (T2-Vertrag: Testmeldung ist
      keine Betriebsmeldung). Der Timeout steckt in der NAHT
      (signal_rpc_sender erbt SIGNAL_RPC_TIMEOUT_SEKUNDEN); hier kein
      eigenes timeout=Nest.
    """
    nummern: list[str] = []
    for zeile in conn.execute(
            "SELECT signal_nummer FROM users"
            " WHERE is_admin = 1 AND signal_nummer IS NOT NULL"
            " ORDER BY id"):
        wert = (zeile["signal_nummer"] or "").strip()
        if wert and wert not in nummern:
            nummern.append(wert)

    if not nummern:
        raise HTTPException(
            status_code=409,
            detail={"key": "admin.meldungen.test.keine_nummer"},
        )

    from app.journal import journalisiere

    try:
        _TEST_SENDER(nummern, TESTMELDUNG_TEXT)
    except Exception as sender_bruch:  # noqa: BLE001 — Naht relativ egal
        journalisiere(
            conn, "admin",
            f"Test-Sendung misslungen ({len(nummern)} Empfänger)",
            details={"fehler": str(sender_bruch)[:200]},
        )
        conn.commit()
        raise HTTPException(
            status_code=502,
            detail={"key": "admin.meldungen.test.fehlgeschlagen",
                    "platzhalter": {}},
        ) from sender_bruch

    journalisiere(
        conn, "admin",
        f"Test-Sendung: Rundruf an {len(nummern)} Admins",
    )
    conn.commit()
    return {"ok": True, "empfaenger": len(nummern)}


@panel_api_router.post("/admin/sperren/{benutzer_id}")
def sperre_um(benutzer_id: int, conn=Depends(get_connection)) -> dict:
    """TOGGLE Sperren/Entsperren für EINEN Benutzer (TB-19b, Issue #20).

    Semantik (bindend, Issue #20): Sperren = Spalte ``users.gesperrt``.
    Gesperrte Benutzer werden beim LOGIN abgewiesen (Antwort nur Key +
    Platzhalter, TB-23-Platzhalter-Policy) und ihre laufenden Sessions
    sterben beim nächsten Request (zentraler Check im Sitzungs-Resolver).
    Marks (gesehen/Favorit/privat) bleiben unberührt — KEIN Hartlöschen
    (= TB-19d). Wieder Entsperren ist jederzeit möglich.

    404 'Not Found' für unbekannte IDs sowie ohne Nicht-Admin-Session
    (Router-Dependency erfordere_panel_admin; Ratbarkeit ADR-0006).
    """
    zeile = conn.execute(
        "SELECT gesperrt FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Not Found")
    neuer_wert = 0 if zeile["gesperrt"] else 1
    conn.execute(
        "UPDATE users SET gesperrt = ? WHERE id = ?", (neuer_wert, benutzer_id)
    )
    # Spec-6c/T7 S6b Schreiber D: Sperren/Entsperren journalisieren.
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Benutzer #{benutzer_id} "
        f"{'gesperrt' if neuer_wert else 'entsperrt'}",
    )
    conn.commit()
    return {"id": benutzer_id, "gesperrt": bool(neuer_wert)}


#: Key des Letzter-Admin-Schutzes (TB-23-Policy: Backend liefert Key +
#: Platzhalter, das FE löst gegen die aktive Sprachdatei auf).
KEY_LETZTER_ADMIN = "admin.users.letzter_admin"


class FlagsSatzIn(BaseModel):
    """Body von PUT /admin/users/{id}/flags (TB-19c, Issue #21).

    VOLLSTÄNDIGER Flags-Satz, kein Delta: ALLE sechs Flag-Spalten und
    is_admin sind PFLICHTFELDER (keine Defaults) — ein halber Satz wird
    mit 422 abgewiesen, bevor etwas mutiert (race-safe, ADR-0003).
    """

    download: bool
    upload: bool
    rotate: bool
    mark_private: bool
    edit_description: bool
    edit_capture_date: bool
    is_admin: bool


@panel_api_router.put("/admin/users/{benutzer_id}/flags")
def setze_flags(benutzer_id: int, satz: FlagsSatzIn,
                conn=Depends(get_connection)) -> dict:
    """Setzt den VOLLSTÄNDIGEN Flags-Satz EINES Benutzers (TB-19c, Issue #21).

    Voller Satz statt Delta (bindend, Issue #21): der Body enthält ALLE
    sechs Flags UND is_admin — fehlt ein Schlüssel, antwortet Pydantic 422
    und nichts wird mutiert (race-safe: ein veralteter Stand im Browser
    kann keine halben Sätze schreiben). Die Antwort spiegelt wie die
    Benutzerliste id, email, is_admin und die WIRKSAMEN Flags (inkl.
    Admin-Bypass, ADR-0003).

    Letzter-Admin-Schutz: der EINZIGE Administrator kann ``is_admin``
    nicht im selben Satz ablegen (409, Key + Platzhalter nach TB-23-
    Policy) — ohne Admin bleibt das Panel unbedienbar. Mit zwei Admins
    klappt die Degradierung des ANDEREN; Flags eines Admins sind ohnehin
    wirksam-Bypass (sei es nun Spalte 0 oder 1).

    404 'Not Found' für unbekannte IDs sowie ohne Admin-Session
    (Router-Dependency erfordere_panel_admin; Ratbarkeit ADR-0006).
    """
    from app.guards import user_flags

    zeile = conn.execute(
        "SELECT * FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Not Found")

    if zeile["is_admin"] and not satz.is_admin:
        resterende = conn.execute(
            "SELECT COUNT(*) AS anzahl FROM users"
            " WHERE is_admin = 1 AND id != ?",
            (benutzer_id,),
        ).fetchone()["anzahl"]
        if resterende == 0:
            raise HTTPException(
                status_code=409,
                detail=fehlertext(
                    KEY_LETZTER_ADMIN, {"email": zeile["email"]}
                ),
            )

    zuweisungen = ", ".join(f"{flag} = ?" for flag in FLAG_COLUMNS)
    conn.execute(
        f"UPDATE users SET {zuweisungen}, is_admin = ? WHERE id = ?",
        (*[int(getattr(satz, flag)) for flag in FLAG_COLUMNS],
         int(satz.is_admin), benutzer_id),
    )
    # Spec-6c/T7 S6b Schreiber D: Flags-Satz journalisieren (als AMPEL-
    # Satz, nicht six-Column-Rohbau — schlicht, nachvollziehbar).
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Flags gesetzt für Benutzer #{benutzer_id} "
        f"({'Administrator' if satz.is_admin else 'Basis'})",
        details={flag: int(getattr(satz, flag)) for flag in FLAG_COLUMNS}
        | {"is_admin": int(satz.is_admin)},
    )
    conn.commit()

    frisch = conn.execute(
        "SELECT * FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    return {
        "id": benutzer_id,
        "email": frisch["email"],
        "is_admin": bool(frisch["is_admin"]),
        "flags": user_flags(frisch),
    }


# ══════════ Hartlöschen-Sonderpfad (TB-19d, Issue #22) ══════════
#
# SEMANTIK (bindend, Issue #22): Sperren (TB-19b) bleibt die Primäraktion;
# das HART-Löschen eines Kontos ist ein geschützter SONDERPFAD mit
# ausdrücklicher Entscheidung über sein Bildmarker-Erbe. Zwei Varianten,
# nie stillschweigend:
#
#   (a) marker_mit=0 — nur die users-Zeile fällt; die Zeilen in
#       image_views / favorites / private_marks bleiben als bewusste
#       WAISEN liegen (ADR-0013: tragen zur Ansicht nichts mehr bei,
#       keine Datenvernichtung ohne Opt-in; Wiederanlauf-Konten starten
#       mit leeren Zählern, weil sie eine NEUE id bekommen).
#   (b) marker_mit=1 — Nutzer UND alle seine Marker-Zeilen fallen
#       (explizite Checkbox im Panel).
#
# Unabhängig von der Variante fällt die KONTOINFRASTRUKTUR mit: Geräte-
# Anbindungen (devices — Sitzungen sterben damit faktisch, der Join in
# sitzung_aus_cookie findet keine users-Zeile mehr) und ungenutzte
# Einlösecodes (invite_codes). Offene Zugangsanfragen (pending_requests)
# bleiben bewusst: sie leben auf E-Mail-Ebene und führen zum Wiederanlauf.
#
# FK-INTEGRITÄT (ADR-0013): PRAGMA foreign_keys ist in app/db.py NICHT
# aktiv (nur WAL) — SQLite erzwingt die deklarierten REFERENCES nirgends.
# Der Waisen-Entscheid ist daher bewusst HIER im Endpunkt (und testseitig
# in tests/test_hartloeschen.py abgesichert), nicht der Datenbank
# überlassen.
#
# Ratebarkeit (ADR-0006): beide Endpunkte hängen hinter
# erfordere_panel_admin — die Existenz privater Markierungen (und ihrer
# Zähler) sieht nur, wer ohnehin Admin ist.
#: Marker-Zuordnungstabellen: (Tabelle, Eigentümerspalte). Reihenfolge
#: zählt im Antwortvertrag der Zähler/der gelöschten Stückzahlen.
MARKER_QUELLEN: Final = (
    ("image_views", "user_id"),
    ("favorites", "user_id"),
    ("private_marks", "marked_by"),
)


def _sichere_marker_tabellen(conn) -> None:
    """Idempotenter Ensure der Markertabellen: image_views/favorites
    (views_state) und private_marks (catalog) entstehen LAZY beim ersten
    Zugriff — der Sonderpfad darf wegen eines noch nie berührten Bestands
    nicht mit 'no such table' sterben (CREATE IF NOT EXISTS, billig)."""
    from app.catalog import ensure_schema as _ensure_katalog
    from app.views_state import ensure_views_schema

    _ensure_katalog(conn)
    ensure_views_schema(conn)


def _marker_zaehler(conn, benutzer_id: int) -> dict:
    """Zeilenzahlen je Marker-Tabelle plus Gesamtsumme (nur Zahlen —
    keine Pfade/Ids, Panel-Warnungsvertrag Issue #22)."""
    _sichere_marker_tabellen(conn)
    stand: dict[str, int] = {}
    gesamt = 0
    for tabelle, spalte in MARKER_QUELLEN:
        anzahl = conn.execute(
            f"SELECT COUNT(*) AS anzahl FROM {tabelle} WHERE {spalte} = ?",
            (benutzer_id,),
        ).fetchone()["anzahl"]
        stand[tabelle] = anzahl
        gesamt += anzahl
    stand["gesamt"] = gesamt
    return stand


@panel_api_router.get("/admin/users/{benutzer_id}/marker")
def marker_stand(benutzer_id: int, conn=Depends(get_connection)) -> dict:
    """Marker-ZÄHLER eines Benutzers (TB-19d, Issue #22) — Grundlage der
    Panel-Warnung VOR dem Hartlöschen. 404 'Not Found' für unbekannte
    IDs sowie ohne Admin-Session (Router-Dependency; Ratbarkeit)."""
    zeile = conn.execute(
        "SELECT id, email FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return {"id": zeile["id"], "email": zeile["email"],
            **_marker_zaehler(conn, benutzer_id)}


@panel_api_router.delete("/admin/users/{benutzer_id}")
def loesche_benutzer_hart(benutzer_id: int,
                          marker_mit: int = Query(default=0, ge=0, le=1),
                          conn=Depends(get_connection)) -> dict:
    """Hartlöschen als geschützter Sonderpfad (TB-19d, Issue #22).

    marker_mit (nur 0/1, sonst 422) wählt die Variante: 0 = nur Nutzer,
    Marker bleiben als Waisen (ADR-0013); 1 = Nutzer + alle seine Marker.
    Der Letzter-Admin-Schutz (Muster TB-19c) verweigert das Löschen DES
    einzigen Administrators mit 409 (Key admin.users.letzter_admin +
    {email}-Platzhalter). Gesperrte und pending-Nutzer sind löschbar.

    404 'Not Found' für unbekannte IDs sowie ohne Admin-Session.
    """
    zeile = conn.execute(
        "SELECT * FROM users WHERE id = ?", (benutzer_id,)
    ).fetchone()
    if zeile is None:
        raise HTTPException(status_code=404, detail="Not Found")

    if zeile["is_admin"]:
        andere_admins = conn.execute(
            "SELECT COUNT(*) AS anzahl FROM users"
            " WHERE is_admin = 1 AND id != ?",
            (benutzer_id,),
        ).fetchone()["anzahl"]
        if andere_admins == 0:
            raise HTTPException(
                status_code=409,
                detail=fehlertext(
                    KEY_LETZTER_ADMIN, {"email": zeile["email"]}
                ),
            )

    # Antwortvertrag: STETS die drei Marker-Quellen nennen (im Variant-(a)-
    # Fall mit 0) — die FE-Erfolgsmeldung zählt daraus die Summe; nichts
    # wird stillschweigend übergangen (Issue #22).
    entfernt: dict[str, int] = {tabelle: 0 for tabelle, _ in MARKER_QUELLEN}
    if marker_mit:
        _sichere_marker_tabellen(conn)
        for tabelle, spalte in MARKER_QUELLEN:
            cursor = conn.execute(
                f"DELETE FROM {tabelle} WHERE {spalte} = ?",
                (benutzer_id,),
            )
            entfernt[tabelle] = cursor.rowcount

    # Kontoinfrastruktur fällt in BEIDEN Varianten mit dem Konto:
    conn.execute("DELETE FROM devices WHERE user_id = ?", (benutzer_id,))
    conn.execute("DELETE FROM invite_codes WHERE user_id = ?",
                 (benutzer_id,))
    # pending_requests bleibt (E-Mail-Ebene, Wiederanlauf — ADR-0013).
    conn.execute("DELETE FROM users WHERE id = ?", (benutzer_id,))
    # Spec-6c/T7 S6b Schreiber D: Hartlöschen journalisieren (Variante
    # AND Markerzahlen als Anhang — der berichtete Kontext aus Issue #22).
    from app.journal import journalisiere

    journalisiere(
        conn, "admin",
        f"Benutzer #{benutzer_id} ({zeile['email']}) hart gelöscht "
        f"(Marker {'mit' if marker_mit else 'ohne'})",
        details={name: int(count) for name, count in entfernt.items()},
    )
    conn.commit()

    return {
        "id": benutzer_id,
        "email": zeile["email"],
        "geloescht": True,
        "marker_mit": bool(marker_mit),
        "marker_entfernt": entfernt,
    }


# ══════════ Journal-Leseendpoint (Spec-6c/T7 S6b) ══════════


@panel_api_router.get("/admin/journal")
def journal_lesen(
    quelle: Literal[
        "rescan", "outbox", "nachtlauf", "admin"] | None = Query(
        default=None),
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0),
    conn=Depends(get_connection)) -> dict:
    """Journalzeilen NEUESTE-ZUERST für den gleichnamigen Reiter (S6c
    dockt an; der Reiter ist der ZIELPUNKT, hier nur derLESNAHT).

    - quelle (optional): eine der VIER Katalogkategorien — ein fremder
      Wert antwortet 422 (Pydantic-Validation, NIE String-Interpolation
      in die Query; Panel-AJAX-Konvention 404 ohne Admin-Session läuft
      über die Router-Dependency erfordere_panel_admin).
    - limit deckelt HARTE 200 (Mehr-laden arbeitet über offset, nicht
      über billige Vergrößerung); offset ist zustandslos paginierend.
    """
    return lese_journal(
        conn,
        quelle=quelle,
        limit=limit,
        offset=offset,
    )


@panel_router.get("/admin", response_class=HTMLResponse)
def panel_grundgeruest(request: Request, conn=Depends(get_connection)):
    """Admin-Panel als leerer Wirt (TB-19a): Kopf, Navigation, Slots.

    Den konkreten Kriterienentscheid (Redirect vs. 404 vs. 403) siehe
    Modulkommentar oberhalb von panel_router.

    TB-19d (#22): die Panel-Sprache kommt aus der BINDENDEN Resolver-Kette
    (app.i18n.loese_sprache — users.sprache > Accept-Language > 'de') und
    wird als ``<html lang>`` gerendert; i18n.js lädt genau diese Sprachdatei
    nach. Nachgeliefert werden nur die NEUEN Lösch-Texte (TB-19d); die
    bestehenden Hardcoded-Bausteine der anderen Bereiche folgen einem
    eigenen Migrationsschritt (TODO(i18n)-Vormerkungen im Template).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    if sitzung is None:
        return RedirectResponse(url="/", status_code=303)
    if not sitzung["is_admin"]:
        raise HTTPException(status_code=404, detail="Not Found")
    return vorlagen.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "statik_v": statik_version(),
            # POLISH 0.8: Versionszeile im Betriebsbereich.
            "app_version": APP_VERSION,
            # Ergänzung 2 (User 10.12. IV): E-Mail der angemeldeten Person
            # ins body-data-attribut — die Benutzertabelle markiert
            # DIESE Zeile (Selbst-Sicht beim Rundumblick).
            "aktuelle_email": sitzung["email"],
            "sprache": loese_sprache(sitzung["sprache"],
                                     request.headers.get("accept-language")),
        },
    )


# ══════════ Betriebsbereich-API (TB-19e, Issue #23, W0.5) ══════════
#
# EIGENER Router, bewusst getrennt vom Header-Gate-API-Router oben UND
# vom Panel-Seiten-Router: Der Betriebsbereich spricht die REGULÄRE
# Portal-Sitzung an (Gerätetoken-Cookie) und borgt deshalb den
# sessionbasierten Admin-Guard aus app.guards (401 ohne/ungültige
# Session, 403 für Nicht-Admins — bestehende Guards, ADR-0003; bewusst
# ALIAS-importiert, weil dieses Modul bereits den X-Admin-Token-Gate
# require_admin trägt). Keine Umbenennungen, eigener Abschnitt für den
# Serien-Merge mit TB-19b (dieselbe Datei, anderes Thema).
#
# Der Rescan selbst läuft WEITERHIN über den existierenden Endpoint
# POST /api/admin/rescan (routes_catalog, guarded_rescan-Kern) — hier
# entsteht KEIN zweiter Mutationspfad (ADR-0012). Nur die Status-
# Ablesezelle ist neu.
betrieb_router = APIRouter(
    prefix="/api/admin/betrieb",
    tags=["Admin"],
    dependencies=[Depends(_guards_require_admin)],
)


@betrieb_router.get("/status")
def betriebsstatus(request: Request) -> dict:
    """Watcher-Livezustand + letzte RESCAN_STATISTIK (TB-19e, Issue #23).

    - watcher_status: 1:1-Durchreichung von app.state.medien_watcher
      (.status: 'aktiv'/'medienstamm-fehlt'/'degradiert-watchdog-fehlt'/
      'gestoppt', Objektmodell app/medien_watcher.py). Fehlte das State-
      Attribut (entartete Testaufbauten), antwortet 'unbekannt'.
    - letztes_rescan: Snapshot aus dem App-nahen Cache im guarded_rescan-
      Kern (app.medienstamm.letzte_rescan_statistik — KEIN Log-Parse),
      None solange kein Lauf erfolgte.
    - nachtlauf_bericht (#41): PERSISTENTER Bericht des Nachtprozesses
      aus der JSON-Datei neben der DB (app.nachtlauf.lese_bericht) —
      CROSS-PROZESS lesbar, anders als der In-Process-Cache darüber,
      der den CLI-Lauf nie sieht. None, wenn nie gelaufen / Datei fehlt /
      unlesbar (der Endpoint darf am Nachtlauf-Rückstand nicht sterben).
    """
    watcher = getattr(request.app.state, "medien_watcher", None)
    settings = getattr(request.app.state, "settings", None)
    return {
        "watcher_status": (
            watcher.status if watcher is not None else "unbekannt"
        ),
        "letztes_rescan": letzte_rescan_statistik(),
        "nachtlauf_bericht": (
            lese_bericht(settings.db_path) if settings is not None else None
        ),
    }


# ════════ Nacht-Rescan-Timer-Ensure (TB-19f, Issue #24) ════════
#
# Drittes Tripel im Betriebsbereich: Aktivieren / Deaktivieren / Status
# des systemd-USER-Timers ice-viewer-rescan (TB-14-Units aus deploy/,
# Namen per tests/test_nacht_rescan.py verifiziert). Alles läuft im
# BENUTZERKONTEXT (systemctl --user), NIEMALS mit sudo; Aktivierung
# läuft ÜBERS PANEL, nie von Hand enablen. Die Aufrufe geschehen als
# LIST-ARGV über subprocess.run, im Ganzen durch
# tests/test_timer_ensure.py genagelt. Fehlercontainment:
# Unit fehlt / systemd nicht erreichbar / gestoertes subprocess →
# STRUKTURIERTE Fehlerantwort (Key + Platzhalter, TB-23-Policy), ein
# App-Crash ist ausgeschlossen (breiter Fang im _systemctl-Seam).
_UNIT_TIMER = "ice-viewer-rescan.timer"
_UNIT_SERVICE = "ice-viewer-rescan.service"
# #36 (Welle 6b, Block 3): zweites Tripel für das Nacht-Pflegefenster —
# gleiche _systemctl-List-argv-Seam, gleiche Status-Klassifizierung nach
# AUSGABE-TOK, Aktivierung NUR übers Panel (Konvention TB-19f).
_PFLEGE_UNIT_TIMER = "ice-viewer-pflege.timer"
_PFLEGE_UNIT_SERVICE = "ice-viewer-pflege.service"
_UNIT_DEPLOY_VERZEICHNIS = Path(__file__).resolve().parent.parent / "deploy"
_UNIT_INSTALL_VERZEICHNIS = Path.home() / ".config" / "systemd" / "user"


class _SystemdFehler(Exception):
    """Containment-Anker: der systemctl-Aufruf selbst scheiterte
    (Binary fehlt, systemd-user nicht erreichbar, Timeout, …)."""


class _UnitDateiFehler(Exception):
    """Die Quelldatei der TB-14-Units fehlt im deploy/-Verzeichnis."""


def _systemctl(argumente: list[str]) -> subprocess.CompletedProcess:
    """Ein systemctl --user-Lauf: LIST-ARGV, capturen, KEINE Shell.

    Jede Stoerung (FileNotFoundError, Timeout, …) wird hier gefangen und
    als _SystemdFehler weitergereicht — die Endpunkte übersetzen sie in
    die strukturierte Fehlerantwort, der Prozess crasht nie.
    """
    try:
        return subprocess.run(
            ["systemctl", "--user", *argumente],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except Exception as fehler:  # noqa: BLE001 — Containment per AC
        raise _SystemdFehler(str(fehler)) from fehler


def _units_installieren(*unit_namen: str) -> None:
    """Kopiert die Unit-Dateien nach ~/.config/systemd/user/
    (idempotent — copy2 überschreibt harmlos beim erneuten Aktivieren).
    Ohne Argumente: das Rescan-Paar (TB-14-Vorgaben, Kompatibilität)."""
    if not unit_namen:
        unit_namen = (_UNIT_SERVICE, _UNIT_TIMER)
    _UNIT_INSTALL_VERZEICHNIS.mkdir(parents=True, exist_ok=True)
    for name in unit_namen:
        quelle = _UNIT_DEPLOY_VERZEICHNIS / name
        if not quelle.is_file():
            raise _UnitDateiFehler(str(quelle))
        shutil.copy2(quelle, _UNIT_INSTALL_VERZEICHNIS / name)


def _lauf_oder_fehler(argumente: list[str], operation: str):
    """Führt einen systemctl-Lauf aus und übersetzt rc != 0 in die
    strukturierte Fehlerantwort (Key + {operation}-Platzhalter)."""
    prozess = _systemctl(argumente)
    if prozess.returncode != 0:
        raise HTTPException(
            status_code=503,
            detail=fehlertext(
                "admin.betrieb.timer.systemctl_fehlgeschlagen",
                {"operation": operation},
            ),
        )
    return prozess


def _interpretiere_is_enabled(prozess: subprocess.CompletedProcess) -> str:
    """Ausgabetok schlägt Returncode (Runtime-Finding TB-19f): systemctl
    --user is-enabled meldet eine BEKANNTE, nicht aktivierte Unit als
    'disabled' mit rc=1 — die Ausgabe zählt. Nur ohne jede Ausgabe
    (systemd kennt die Unit nicht) → 'nicht-installiert'."""
    ausgabe = (prozess.stdout or "").strip()
    if ausgabe:
        return ausgabe.splitlines()[0]
    return "nicht-installiert"


def _interpretiere_is_active(prozess: subprocess.CompletedProcess) -> str:
    """wörtlicher Active-State ('active'/'inactive'/'unknown'…);
    ohne Ausgabe ehrlich 'unbekannt'."""
    ausgabe = (prozess.stdout or "").strip()
    return ausgabe.splitlines()[0] if ausgabe else "unbekannt"


_KALENDER_ZEIT_MUSTER = re.compile(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}")


def _parse_naechster_lauf(list_timers_ausgabe: str) -> str | None:
    """Nächsten Lauf aus list-timers-Spalte NEXT ziehen (Kalenderzeit
    YYYY-MM-DD HH:MM:SS — spaltenfreies Muster, sprachrobust); keine
    Datenzeile → None."""
    treffer = _KALENDER_ZEIT_MUSTER.search(list_timers_ausgabe or "")
    return treffer.group(0) if treffer else None


def _timer_status_fuer(unit_timer: str) -> dict:
    """Tripel-Status für EINE Timer-Unit: is-enabled + is-active +
    list-timers (--no-legend); Antwort {'zustand'
    ('aktiv'/'inaktiv'/'nicht-installiert'), 'is_enabled', 'is_active',
    'naechster_lauf' (YYYY-MM-DD HH:MM:SS | None)}. systemd nicht
    erreichbar → _SystemdFehler (Endpunkt übersetzt in 503)."""
    is_enabled = _interpretiere_is_enabled(
        _systemctl(["is-enabled", unit_timer]))
    is_active = _interpretiere_is_active(
        _systemctl(["is-active", unit_timer]))
    naechster_lauf = _parse_naechster_lauf(
        _systemctl(["list-timers", "--no-legend", unit_timer]).stdout or "")
    if is_enabled == "nicht-installiert":
        zustand = "nicht-installiert"
    elif is_active == "active":
        zustand = "aktiv"
    else:
        zustand = "inaktiv"
    return {
        "zustand": zustand,
        "is_enabled": is_enabled,
        "is_active": is_active,
        "naechster_lauf": naechster_lauf,
    }


@betrieb_router.get("/timer")
def timer_status() -> dict:
    """Tripel-Status (TB-19f): is-enabled + is-active + list-timers
    (--no-legend) zum Nacht-Rescan-Timer; Antwort wie
    :func:`_timer_status_fuer`. systemd nicht erreichbar → strukturierte
    Fehlerantwort (503)."""
    try:
        ergebnis = _timer_status_fuer(_UNIT_TIMER)
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext(
                "admin.betrieb.timer.systemd_unerreichbar",
                {"meldung": str(fehler)},
            ),
        ) from fehler
    return ergebnis


@betrieb_router.post("/timer/aktivieren")
def timer_aktivieren() -> dict:
    """Panelseitige Aktivierung (Issue #24-AC, 'nie von Hand enablen'):
    Units → ~/.config/systemd/user/, daemon-reload, enable --now — im
    User-Kontext (systemctl --user), ohne sudo. Fehler → strukturiert
    (unit_fehlt / systemd_unerreichbar / systemctl_fehlgeschlagen)."""
    try:
        _units_installieren(_UNIT_SERVICE, _UNIT_TIMER)
        _lauf_oder_fehler(["daemon-reload"], "daemon-reload")
        _lauf_oder_fehler(["enable", "--now", _UNIT_TIMER], "enable")
    except _UnitDateiFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext("admin.betrieb.timer.unit_fehlt",
                              {"datei": Path(str(fehler)).name}),
        ) from fehler
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext("admin.betrieb.timer.systemd_unerreichbar",
                              {"meldung": str(fehler)}),
        ) from fehler
    return {"name": _UNIT_TIMER, "aktiviert": True}


@betrieb_router.post("/timer/deaktivieren")
def timer_deaktivieren() -> dict:
    """Panelseitige Deaktivierung: disable --now (User-Kontext, kein
    sudo). Die Unit-Dateien in ~/.config/systemd/user/ BLEIBEN bewusst
    liegen (Issue-AC) — hier wird nichts gelöscht."""
    try:
        _lauf_oder_fehler(["disable", "--now", _UNIT_TIMER], "disable")
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext("admin.betrieb.timer.systemd_unerreichbar",
                              {"meldung": str(fehler)}),
        ) from fehler
    return {"name": _UNIT_TIMER, "deaktiviert": True}


# ════════ Nacht-Pflegefenster-Timer-Ensure (#36, Welle 6b, Block 3) ════════
#
# Zweites Tripel im Betriebsbereich — PARITÄTISCH zum TB-19f-Tripel
# (gleiche _systemctl-Seam, gleiche Klassifizierung, gleiche
# Fehlercontract-Policy), eigene fehlertext-Keys im
# admin.betrieb.pflege.timer.*-Namensraum. Unit-Paar: deploy/
# ice-viewer-pflege.{service,timer} (OnCalendar 04:00, User-Kontext,
# TimeoutStartSec-Deckel 30 min). Endzustand nach Wellentests:
# DEAKTIVIERT (Konvention — Aktivierung NUR über diese Knöpfe).


@betrieb_router.get("/pflege-timer")
def pflege_timer_status() -> dict:
    """Tripel-Status für den Pflege-Timer (analog GET /timer)."""
    try:
        return _timer_status_fuer(_PFLEGE_UNIT_TIMER)
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext(
                "admin.betrieb.pflege.timer.systemd_unerreichbar",
                {"meldung": str(fehler)},
            ),
        ) from fehler


@betrieb_router.post("/pflege-timer/aktivieren")
def pflege_timer_aktivieren() -> dict:
    """Panelseitige Aktivierung des Pflege-Timers (analog TB-19f-Muster)."""
    try:
        _units_installieren(_PFLEGE_UNIT_SERVICE, _PFLEGE_UNIT_TIMER)
        _lauf_oder_fehler(["daemon-reload"], "daemon-reload")
        _lauf_oder_fehler(
            ["enable", "--now", _PFLEGE_UNIT_TIMER], "enable")
    except _UnitDateiFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext("admin.betrieb.pflege.timer.unit_fehlt",
                              {"datei": Path(str(fehler)).name}),
        ) from fehler
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext(
                "admin.betrieb.pflege.timer.systemd_unerreichbar",
                {"meldung": str(fehler)},
            ),
        ) from fehler
    return {"name": _PFLEGE_UNIT_TIMER, "aktiviert": True}


@betrieb_router.post("/pflege-timer/deaktivieren")
def pflege_timer_deaktivieren() -> dict:
    """Panelseitige Deaktivierung des Pflege-Timers (Unit-Dateien
    bleiben liegen, wie im TB-19f-Muster)."""
    try:
        _lauf_oder_fehler(
            ["disable", "--now", _PFLEGE_UNIT_TIMER], "disable")
    except _SystemdFehler as fehler:
        raise HTTPException(
            status_code=503,
            detail=fehlertext(
                "admin.betrieb.pflege.timer.systemd_unerreichbar",
                {"meldung": str(fehler)},
            ),
        ) from fehler
    return {"name": _PFLEGE_UNIT_TIMER, "deaktiviert": True}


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
def lege_benutzer_an(payload: NewUserIn, request: Request,
                     conn=Depends(get_connection)) -> dict:
    """Trägt einen Benutzer vorab mit Flags ein und erzeugt seinen Einlösecode (ADR-0003).

    Dies ist der Weg „Admin hinterlegt E-Mails vorab“: Der Account existiert
    ab sofort mit seinen Flags, erst die Einlösung des Codes legt ein Gerät an.

    TB-23b (#27): users.sprache per Sprach-INIT bei Neuanlage — Stufe-2-
    Auflösung des anlegenden Accept-Language-Kopfs, sonst 'de' (siehe
    app.i18n.anfangssprache).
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
        f"INSERT INTO users (email, sprache, {spalten}, is_admin, created_at)"
        f" VALUES (?, ?, {platzhalter}, ?, ?)",
        (email, anfangssprache(request.headers.get("accept-language")),
         *flag_werte.values(), int(payload.is_admin),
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


# ══════════════ Logo-Verwaltung (TB-19g, Issue #25) — logo_router ══════════════
#
# EIGENER, MARKIERTER Abschnitt (Serien-Merge-Konvention wie betrieb_router /
# panel_api_router): Backend-Endpoints der Logo-Pflege. Guard-Wahl analog
# Betriebsbereich — sessionbasiert über app.guards.require_admin (401 ohne
# Session, 403 Nicht-Admin, Issue-AC). Der ÖFFENTLICHE Pool-Selector für die
# Anmeldemaske (GET /media/login-logo, ETag/no-cache/304) lebt bewusst NICHT
# hier, sondern in routes_web (vorm Login, wie /media/logo.png zuvor).
#
# KEIN Katalog-Mutationspfad: Upload/Delete agieren auf Dateisystem-Ebene im
# MEDIA_PATH-Root; die App-Logik (Katalog #root) versorgt der inotify-Watcher
# selbstständig (ADR-0012) — hier wird NICHT gescannt, auch kein Rescan
# angestoßen (Kontrakt durch Test genagelt).

logo_router = APIRouter(
    prefix="/api/admin/logos",
    tags=["Admin"],
    dependencies=[Depends(_guards_require_admin)],
)


def _medienpfad_aus_app(request: Request) -> str:
    """MEDIA_PATH aus den Settings (create_app hinterlegt app.state)."""
    return request.app.state.settings.media_path


@logo_router.get("")
def liste_logos(request: Request) -> dict:
    """Pool-Listing fürs Panel (TB-19g): Magick-valide Bilder DIREKT im
    MEDIA_PATH-Root mit Name/Größe/Datum — Antworthertrag ``{'items':
    [{'name', 'mime', 'groesse', 'geaendert'}]}``, sortiert nach Name.
    Fehlender Medienstamm → 503 (Medienstamm-Konvention)."""
    return {"items": pool_auflistung(_medienpfad_aus_app(request))}


@logo_router.post("", status_code=201)
async def lade_logo_hoch(request: Request, datei: UploadFile = File(...)) -> dict:
    """Upload einer Pool-Datei (multipart/form-data, Feld 'datei').

    Magic-Byte-Gate (415 für Nicht-Bilder), Größen-Grenze ≤ 5 MB (413),
    serverseitige Dateinamen-Normalisierung mit Kollisions-Suffix
    (app.logo_pool.speichere_logo); Rückgabe: finaler Name. Kein Rescan.
    """
    name = speichere_logo(
        _medienpfad_aus_app(request), datei.filename or "",
        await datei.read(),
    )
    return {"name": name}


@logo_router.delete("/{name}")
def entferne_logo(name: str, request: Request) -> dict:
    """ECHTES Löschen einer Pool-Datei (Trash-frei, Issue-AC); unbekannte
    Namen (inkl. Traversal in Unteralben) → 404. Die App-Logik zieht die
    Änderung per inotify nach (ADR-0012) — bewusst kein Rescan hier."""
    loesche_logo(_medienpfad_aus_app(request), name)
    return {"name": name, "geloescht": True}
