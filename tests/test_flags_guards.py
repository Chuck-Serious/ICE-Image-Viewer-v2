"""Tests für die Rechte-Guards (TB-3, ADR-0003, SPEC §2).

Getestet werden ausschließlich die vorgegebenen Nahtstellen des Tickets,
jeweils über das HTTP-Interface gegen eine echte temporäre SQLite-Datei:

1. require_* lässt bei gültigem Admin-Cookie immer durch (auch Flags = 0).
2. Flag = 0 → 403 mit Detail „Keine Berechtigung: <flag>“.
3. Ohne bzw. mit ungültigem Gerätetoken → 401.
4. Admin-Bypass trotz Flag = 0.
5./6. Guards wirken auf die Demonstrationsrouten rotate / capture-date.
7. Flags werden pro Request frisch aus der DB gelesen (kein Caching-Leak).

Für Nahtstelle 1 (alle Flags generisch) hängen die Tests einen Probe-Router
mit je einem Endpunkt pro Flag an die Test-App – rein testlokal, produktiver
Code bleibt unberührt.
"""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from app.catalog import ensure_schema
from app.config import Settings
from app.guards import require_admin, require_flag
from app.main import create_app
from app.schema import FLAG_COLUMNS
from app.security import hash_token

#: Bekannte Klartext-Tokens der Seed-Geräte (Cookies im Test).
TOKEN_NORMAL = "test-token-normaler-nutzer"
TOKEN_ADMIN = "test-token-admin-nutzer"


def baue_app(verzeichnis):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher (HTTP-Testclient)."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def seed_benutzer(db_pfad, *, normale_flags=None):
    """Legt direkt in der DB zwei Benutzer samt Gerätetokens an (Test-Seeding).

    Admin: is_admin = 1, sämtliche Flag-Spalten 0 (Bypass demonstrieren).
    Normaler Benutzer: selektive Flags gemäß Flag-Spalten, Rest 0.
    """
    flags = {"download": False, "upload": False, "rotate": False,
             "mark_private": False, "edit_description": False,
             "edit_capture_date": False}
    flags.update(normale_flags or {})
    jetzt = "2026-12-06T12:00:00+00:00"

    conn = sqlite3.connect(db_pfad)
    try:
        spalten = ",".join(FLAG_COLUMNS)
        platzhalter = ",".join("?" * len(FLAG_COLUMNS))

        cur = conn.execute(
            f"INSERT INTO users (email, {spalten}, is_admin, created_at)"
            f" VALUES (?, {platzhalter}, 0, ?)",
            ("lieschen@example.org", *(int(flags[f]) for f in FLAG_COLUMNS), jetzt),
        )
        normaler_id = cur.lastrowid

        cur = conn.execute(
            "INSERT INTO users (email, created_at, is_admin) VALUES (?, ?, 1)",
            ("chef@example.org", jetzt),
        )
        admin_id = cur.lastrowid

        for user_id, token in ((normaler_id, TOKEN_NORMAL), (admin_id, TOKEN_ADMIN)):
            conn.execute(
                "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (user_id, hash_token(token), f"Gerät {user_id}", jetzt, jetzt),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def rechte(tmp_path):
    """Client + DB-Pfad; zwei Benutzer: Chef (Admin) vs. Lieschen (selektive Flags)."""
    client = baue_app(tmp_path)
    with client:
        seed_benutzer(tmp_path / "viewer.sqlite3",
                      normale_flags={"download": True, "edit_description": True})
        yield SimpleNamespace(client=client, db_pfad=tmp_path / "viewer.sqlite3",
                              bilder=tmp_path / "images")


@pytest.fixture()
def demo_bild(rechte, monkeypatch):
    """Seedet ein aktives Bild im Index (plus Dummy-Datei) und stubbt die
    EXIF-Schreiboperationen (Subjekt dieser Tests sind die Guards, nicht
    exiftool – dessen echter Roundtrip lebt in tests/test_exif_ops.py).
    Liefert die Liste der aufgezeichneten Stub-Aufrufe."""
    album_ordner = rechte.bilder / "Jahr2025"
    album_ordner.mkdir(parents=True, exist_ok=True)
    (album_ordner / "urlaub.jpg").write_bytes(b"\xff\xd8 gefaktes-jpeg")
    conn = sqlite3.connect(rechte.db_pfad)
    try:
        ensure_schema(conn)  # Index-DDL idempotent anlegen (Tabelle images)
        conn.execute(
            "INSERT OR REPLACE INTO images (path_rel, album, mtime, scanned_at) "
            "VALUES (?, ?, ?, ?)",
            ("Jahr2025/urlaub.jpg", "Jahr2025", 0.0, "2026-12-06T12:00:00"),
        )
        conn.commit()
    finally:
        conn.close()

    aufgerufen: list[tuple] = []
    monkeypatch.setattr(
        "app.exif_ops.set_orientation",
        lambda pfad, orientierung: aufgerufen.append(("orientierung", orientierung)),
    )
    monkeypatch.setattr(
        "app.exif_ops.set_datetime_original",
        lambda pfad, zeitpunkt: aufgerufen.append(("datum", zeitpunkt)),
    )
    monkeypatch.setattr(
        "app.exif_ops.get_orientation", lambda pfad: "Rotate 90 CW"
    )
    return aufgerufen


def haenge_probe_router_an(client):
    """Test-lokaler Probe-Router: je ein POST-Endpunkt pro Flag plus Admin-Guard.

    Erlaubt es, alle sechs require_flag-Instanzen (und require_admin) an
    echten HTTP-Endpunkten zu prüfen, obwohl produktionseitig nur rotate und
    capture-date Demonstrationsrouten besitzen (TB-3).
    """
    probe = APIRouter(prefix="/probe")

    def ok() -> dict:
        """NoOp-Antwort des Probe-Endpunkts."""
        return {"ok": True}

    for flag in FLAG_COLUMNS:
        probe.add_api_route(
            f"/{flag}", ok, methods=["POST"],
            dependencies=[Depends(require_flag(flag))],
        )
    probe.add_api_route(
        "/admin", ok, methods=["POST"],
        dependencies=[Depends(require_admin)],
    )
    client.app.include_router(probe)


def dbs_update(db_pfad, sql, parameter=()):
    """Führt ein UPDATE direkt an der DB aus (für Nahtstelle 7: Flags ändern)."""
    conn = sqlite3.connect(db_pfad)
    try:
        conn.execute(sql, parameter)
        conn.commit()
    finally:
        conn.close()


# Nahtstelle 1: Admin-Cookie kommt überall durch …
def test_admin_cookie_kommt_durch_alle_guards(rechte):
    """is_admin = 1 impliziert alle Flags wirksam: jeder Probe-Endpunkt → 200."""
    haenge_probe_router_an(rechte.client)
    rechte.client.cookies.set("device_token", TOKEN_ADMIN)
    for pfad in ["/probe/admin", *[f"/probe/{f}" for f in FLAG_COLUMNS]]:
        resp = rechte.client.post(pfad)
        assert resp.status_code == 200, pfad
        assert resp.json() == {"ok": True}, pfad


# Nahtstelle 2 + 7 (lesend): Flag = 0 → 403 mit deutschem Detail …
def test_flag_null_liefert_403_mit_deutschem_detail(rechte):
    """Nutzer ohne rotate-Flag → 403, Detail beginnt mit „Keine Berechtigung:“."""
    haenge_probe_router_an(rechte.client)
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    resp = rechte.client.post("/probe/rotate")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Keine Berechtigung: rotate"


def test_selektive_flags_werden_aus_db_gelesen(rechte):
    """Nur gesetzte Flags lassen durch; alle anderen liefern 403 (Flag-Wirkung)."""
    haenge_probe_router_an(rechte.client)
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    durchgelassen = []
    verweigert = []
    for flag in FLAG_COLUMNS:
        resp = rechte.client.post(f"/probe/{flag}")
        (durchgelassen if resp.status_code == 200 else verweigert).append(flag)
    assert durchgelassen == ["download", "edit_description"]
    assert sorted(verweigert) == [
        "edit_capture_date", "mark_private", "rotate", "upload",
    ]


def test_nicht_admin_wird_am_admin_guard_verweigert(rechte):
    """is_admin = 0 → 403 am require_admin-Probe-Endpunkt."""
    haenge_probe_router_an(rechte.client)
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    resp = rechte.client.post("/probe/admin")
    assert resp.status_code == 403
    assert "Keine Berechtigung" in resp.json()["detail"]


# Nahtstelle 3: Authentifizierung …
def test_ohne_oder_ungueltigem_token_liefert_401(rechte):
    """Ohne Cookie bzw. mit unbekanntem Token → 401, nicht 403."""
    haenge_probe_router_an(rechte.client)
    assert rechte.client.post("/probe/download").status_code == 401

    rechte.client.cookies.set("device_token", "fasel-" + TOKEN_NORMAL)
    assert rechte.client.post("/probe/download").status_code == 401


# Nahtstelle 4: Bypass auch an den Demonstrationsrouten …
def test_admin_bypass_bei_flag_null_an_demonstration(rechte, demo_bild):
    """Admin (rotate-Spalte = 0) kommt dennoch durch den rotate-Guard (ADR-0003)."""
    resp = rechte.client.post("/api/images/Jahr2025/urlaub.jpg/rotate")
    assert resp.status_code == 401  # ganz ohne Gerätetoken bleibt es 401

    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    assert rechte.client.post("/api/images/Jahr2025/urlaub.jpg/rotate").status_code == 403

    rechte.client.cookies.set("device_token", TOKEN_ADMIN)
    resp = rechte.client.post("/api/images/Jahr2025/urlaub.jpg/rotate",
                              json={"direction": "cw90"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert ("orientierung", "Rotate 90 CW") in demo_bild


# Nahtstelle 5: Demonstration rotate …
def test_demonstrationsroute_rotate_prueft_flag(rechte, demo_bild):
    """rotate erlaubt → 200 {ok, cache_buster, …}; ohne rotate → 403 („Keine Berechtigung“).
    Seit TB-7 führt die Route echte EXIF-Mutation aus – die guards-Naht prüft
    die Autorisierung, die Schreibwirkung ist hier gestubbte Aufzeichnung."""
    pfad = "/api/images/Jahr2025/urlaub.jpg/rotate"
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    assert rechte.client.post(pfad).status_code == 403

    dbs_update(rechte.db_pfad, "UPDATE users SET rotate = 1 WHERE email = ?",
               ("lieschen@example.org",))
    resp = rechte.client.post(pfad, json={"direction": "cw270"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert ("orientierung", "Rotate 270 CW") in demo_bild


# Nahtstelle 6: Demonstration capture-date …
def test_demonstrationsroute_capture_date_prueft_flag(rechte, demo_bild):
    """capture-date analog: erst 403, nach DB-Update edit_capture_date → 200."""
    pfad = "/api/images/Jahr2025/urlaub.jpg/capture-date"
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    assert rechte.client.post(pfad).status_code == 403

    dbs_update(rechte.db_pfad,
               "UPDATE users SET edit_capture_date = 1 WHERE email = ?",
               ("lieschen@example.org",))
    resp = rechte.client.post(pfad, json={"datetime": "2024-03-05T12:34:56"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert any(art == "datum" for art, _ in demo_bild)


# Nahtstelle 7: kein Caching-Leak …
def test_flagaenderung_in_db_ist_automatisch_sichtbar(rechte):
    """Flags ändern sich in der DB → der nächste Request sieht sofort die neuen Werte."""
    haenge_probe_router_an(rechte.client)
    rechte.client.cookies.set("device_token", TOKEN_NORMAL)
    assert rechte.client.post("/probe/mark_private").status_code == 403

    dbs_update(rechte.db_pfad, "UPDATE users SET mark_private = 1 WHERE email = ?",
               ("lieschen@example.org",))
    assert rechte.client.post("/probe/mark_private").status_code == 200

    dbs_update(rechte.db_pfad, "UPDATE users SET mark_private = 0 WHERE email = ?",
               ("lieschen@example.org",))
    assert rechte.client.post("/probe/mark_private").status_code == 403
