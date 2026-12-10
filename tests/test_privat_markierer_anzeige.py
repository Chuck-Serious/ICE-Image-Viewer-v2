"""Privat-Markierer-Anzeige (User-Befund 10.12., Finding 2).

Admins sehen private Bilder zwar, konnten aber NICHT erkennen, WELCHER
Benutzer ein Bild privat markiert hat. Die DB trägt marked_by längst
(private_marks, LETZTER Markierer — ADR-0006); der State-Endpunkt
(/api/views/state, Bulk) schluckte die Information bisher zum Boolean.

Bindende Schnitte:
- Backend: nutzerzustand_bulk liefert für ADMINS zusätzlich
  ``privat_von`` (E-MAIL des letzten Markierers, sonst None). Nicht-
  Admins erhalten IMMER None — die Existenz eines privat-Bildes bleibt
  für sie unerratbar (ADR-0006-Kontrakt intakt).
- Frontend: Metadaten-Zone zeigt neben/beim Privat-Checkbox die Zeile
  ``privat von <email>`` (klein, still) — NUR wenn ein Markierer
  bekannt ist; Admin-only可达 da Backend gate't.
"""

import sqlite3

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import hash_token

PFAD = "Urlaub/p00.jpg"


def baue_app(verzeichnis):
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def seed_benutzer(db_pfad: str, email: str, token: str,
                  *, admin: bool = False) -> None:
    moment = "2026-12-10T10:00:00+00:00"
    conn = sqlite3.connect(db_pfad)
    try:
        cur = conn.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, moment),
        )
        if admin:
            conn.execute(
                "UPDATE users SET is_admin = 1 WHERE email = ?", (email,)
            )
        benutzer_id = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (cur.lastrowid, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def markiere_privat(db_pfad: str, email: str, pfad: str) -> None:
    conn = sqlite3.connect(db_pfad)
    try:
        benutzer_id = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()[0]
        bild_id = conn.execute(
            "SELECT id FROM images WHERE path_rel = ?", (pfad,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO private_marks (image_id, marked_by, marked_at)"
            " VALUES (?, ?, ?)",
            (bild_id, benutzer_id, "2026-12-10T11:00:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def welt(tmp_path):
    bilder = tmp_path / "images" / "Urlaub"
    bilder.mkdir(parents=True)
    (bilder / "p00.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 32)

    client = baue_app(tmp_path)
    with client:
        assert client.post("/api/admin/rescan").status_code == 200
        db = str(tmp_path / "viewer.sqlite3")
        seed_benutzer(db, "pruefer1@example.org", "tok-1")
        seed_benutzer(db, "admin@example.org", "tok-admin", admin=True)
        yield SimpleNamespace(client=client, db=db)


def _als(welt, token: str) -> None:
    welt.client.cookies.set("device_token", token)


def test_admin_erhaelt_privat_von_email(welt):
    """Admin fragt den State ab: privat=true PLUS privat_von=E-Mail des
    letzten Markierers — das fehlte (Befund: 'können nicht feststellen,
    welcher User')."""
    markiere_privat(welt.db, "pruefer1@example.org", PFAD)
    _als(welt, "tok-admin")
    antwort = welt.client.get("/api/views/state?paths=" + PFAD)
    assert antwort.status_code == 200
    eintrag = antwort.json()[PFAD]
    assert eintrag["privat"] is True
    assert eintrag["privat_von"] == "pruefer1@example.org"


def test_nicht_admin_erhaelt_privat_von_stets_none(welt):
    """Nicht-Admin: privat bleibt TRUE nur für den EIGENEN Markierer
    (Bestand), aber privat_von ist STETS None — kein Errate-Orakel
    (ADR-0006: Existenz nicht ratbar, Markierer schon gar nicht)."""
    markiere_privat(welt.db, "admin@example.org", PFAD)
    _als(welt, "tok-1")
    antwort = welt.client.get("/api/views/state?paths=" + PFAD)
    eintrag = antwort.json()[PFAD]
    assert eintrag["privat"] is False  # fremde Markierung sichtbar? nein
    assert eintrag["privat_von"] is None


def test_eigener_markierer_erhaelt_keine_fremd_heimlich(welt):
    """Wer SELBST markiert hat, sieht privat=true — privat_von bleibt
    trotzdem None (Anzeige ist ADMIN-Zusatz, kein Selbst-Lektüre)."""
    markiere_privat(welt.db, "pruefer1@example.org", PFAD)
    _als(welt, "tok-1")
    eintrag = welt.client.get("/api/views/state?paths=" + PFAD).json()[PFAD]
    assert eintrag["privat"] is True
    assert eintrag["privat_von"] is None


def test_frontend_zeigt_markierer_bei_flag():
    """Viewer.html trägt die Anzeige-Zeile (md-privat-von) neben der
    Checkbox; viewer.js füllt sie aus dem State (privat_von) und
    versteckt sie, wenn None."""
    import pathlib

    BASIS = pathlib.Path(__file__).resolve().parents[1]
    html = (BASIS / "app" / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    assert 'id="md-privat-von"' in html
    js = (BASIS / "app" / "static" / "js" / "viewer.js").read_text(
        encoding="utf-8")
    assert '"md-privat-von"' in js
    assert "privat_von" in js  # Feld aus dem State gelesen
    assert '"privat von "' in js  # Beschriftung erzeugt im JS-Zweig
