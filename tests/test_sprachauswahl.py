"""TB-23b (#27): Sprachauswahl — Einstellungszone, Persistenz-Endpoint,
Accept-Language-INIT bei Neuanlage.

Abgedeckte Nahtstellen:

(PAIR 1) Backend-Setting-Endpoint ``PUT /auth/me/sprache``
    - 401 ohne gültige Session (Gerätetoken-Cookie),
    - Persistenz: Wahl landet in ``users.sprache``, überlebtLogout/
      Neu-Anmeldung (Neueinlösen eines zweiten Codes desselben Kontos),
      schlägt in ``GET /auth/me`` und im resolver-gerenderten
      ``<html lang>`` von ``GET /`` nieder,
    - Validierung: nur die vier Angebotssprachen (de/fr/en/de-ch),
      Normalisierung (Groß-/Kleinschreibung, '_' vs '-'), sonst 422 und
      keine Mutation.

(PAIR 2) Accept-Language-INIT bei NEUANLAGE (Stufe 2 der Resolver-Kette,
    sonst 'de'): Neuanlage-Pfade ``POST /admin/users`` und
    ``POST /admin/approve`` sowie NULL-Rückstandsbefüllung im
    Signup-/Einlöse-Pfad ``POST /auth/redeem`` (nur wenn users.sprache
    noch NULL ist — niemals Überschreiben einer getroffenen Wahl).

(PAIR 3) Einstellungszone: Select ``#auswahl-sprache`` mit VIER endonymen
    Labels (Deutsch / Français / English / Schwyzerdütsch), Werte
    de/fr/en/de-ch, hartcodiert (KEINE neuen i18n-Keys), initiale
    Auswahl serverseitig aus der resolvieren Sprache. Disjunkt zum
    Filter-Dropdown #auswahl-filter (TB-28-Lane).

(PAIR 4) Commit-Naht: ``committiereEinstellungen`` führt die Sprachwahl
    wie alle anderen Einstellungen erst beim Zuklappen der Zone aus
    (kein Mid-Edit-Flackern), persistiert per ``PUT /auth/me/sprache``,
    führt ``window.I18N.wechsle`` (neue JSON fetchen, Dialogtexte neu)
    aus und lädt die Seite neu, damit die server-seitig gerenderten
    statischen Labels nachziehen (ABWÄGUNG dokumentiert in viewer.js).

Strategie: property-verankerte String-Asserts nach test_tastatur.py-
Muster (Ankerfenster großzügig), Integrationstests über TestClient
(Hausmuster test_portal_auth.py — echte temp-SQLite, kein Mocking).
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

#: Flag-Spalten der users-Tabelle (Reihenfolge fix, siehe app/schema.py).
FLAG_SPALTEN = (
    "download", "upload", "rotate", "mark_private",
    "edit_description", "edit_capture_date",
)


def baue_client(tmp_path) -> TestClient:
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def portal(tmp_path):
    """Liefert Client + DB-Pfad für einen Test."""
    client = baue_client(tmp_path)
    with client:
        yield SimpleNamespace(client=client, db_pfad=tmp_path / "viewer.sqlite3")


def seed_benutzer_mit_code(db_pfad, code, *, email="lisa@example.org",
                           sprache=None):
    """Legt direkt in der DB einen Benutzer samt ungenutztem Code an.

    ``sprache`` — Startwert für users.sprache (None = ungefragt, Resolver
    fällt dynamisch auf Accept-Language/'de').
    """
    platzhalter = ", ".join("?" * len(FLAG_SPALTEN))
    spalten = ", ".join(FLAG_SPALTEN)
    werte = [0] * len(FLAG_SPALTEN)
    conn = sqlite3.connect(db_pfad)
    jetzt = datetime.now(timezone.utc)
    ablauf = jetzt + timedelta(days=7)
    try:
        cur = conn.execute(
            f"INSERT INTO users (email, sprache, {spalten}, created_at)"
            f" VALUES (?, ?, {platzhalter}, ?)",
            (email, sprache, *werte, jetzt.isoformat()),
        )
        conn.execute(
            "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
            " used_at) VALUES (?, ?, ?, ?, NULL)",
            (code, cur.lastrowid, jetzt.isoformat(), ablauf.isoformat()),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def seed_nur_code(db_pfad, code, *, email="lisa@example.org"):
    """Zusätzlicher Einladecode für BESTEHENDEN Benutzer (Neuanmeldung)."""
    conn = sqlite3.connect(db_pfad)
    jetzt = datetime.now(timezone.utc)
    ablauf = jetzt + timedelta(days=7)
    try:
        benutzer = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
        assert benutzer is not None, f"Seed-Reihenfolge: {email} fehlt"
        conn.execute(
            "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
            " used_at) VALUES (?, ?, ?, ?, NULL)",
            (code, benutzer[0], jetzt.isoformat(), ablauf.isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def users_sprache(db_pfad, email):
    """Direkter DB-Blick: users.sprache des Benutzers (Wahrheitsquelle)."""
    conn = sqlite3.connect(db_pfad)
    try:
        zeile = conn.execute(
            "SELECT sprache FROM users WHERE email = ?", (email,)
        ).fetchone()
        return None if zeile is None else zeile[0]
    finally:
        conn.close()


def melde_an(client, db_pfad, code, *, email="lisa@example.org",
             accept_language=None):
    """Seedet (falls nötig) und löst den Code ein → Cookie im Client."""
    if users_sprache(db_pfad, email) is None and not _user_existiert(db_pfad, email):
        seed_benutzer_mit_code(db_pfad, code, email=email)
    kopf = {"Accept-Language": accept_language} if accept_language else {}
    antwort = client.post("/auth/redeem", json={"code": code, "label": "Test"},
                          headers=kopf)
    assert antwort.status_code == 200, antwort.text
    return antwort


def _user_existiert(db_pfad, email):
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT 1 FROM users WHERE email = ?", (email,)
        ).fetchone() is not None
    finally:
        conn.close()


# ═══════════════ PAIR 1: PUT /auth/me/sprache — Setting-Endpoint ══════════


def test_put_meine_sprache_ohne_sitzung_401(portal):
    """Ohne Gerätetoken-Cookie: 401, keine Mutation möglich."""
    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "fr"})
    assert antwort.status_code == 401, antwort.text


def test_put_meine_sprache_persistiert_in_users_spalte(portal):
    """Wahl landet in users.sprache und schlägt in /auth/me UND im
    resolver-gerenderten <html lang> nieder (Sofort-Wirkung nach Reload)."""
    melde_an(portal.client, portal.db_pfad, "code-spra1")

    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "fr"})
    assert antwort.status_code == 200, antwort.text
    assert antwort.json()["sprache"] == "fr"

    assert portal.client.get("/auth/me").json()["sprache"] == "fr"
    assert users_sprache(portal.db_pfad, "lisa@example.org") == "fr"

    html = portal.client.get("/", headers={"Accept-Language": "de"}).text
    assert '<html lang="fr"' in html, (
        "Persistierte Wahl muss den Server-Renderer an <html lang> führen"
    )


def test_put_meine_sprache_ueberlebt_logout_und_neuanmeldung(portal):
    """Bindend: Wahl überlebt Session-Clear/Neuanmeldung — nach Logout und
    Wiedereinlösen eines ZWEITEN Codes desselben Kontos steht sie erneut."""
    seed_benutzer_mit_code(portal.db_pfad, "code-spra2")
    melde_an(portal.client, portal.db_pfad, "code-spra2")
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "de-ch"}
    ).status_code == 200

    portal.client.post("/auth/logout")
    assert portal.client.get("/auth/me").status_code == 401  # Session tot

    seed_nur_code(portal.db_pfad, "code-spra3")
    melde_an(portal.client, portal.db_pfad, "code-spra3")
    assert portal.client.get("/auth/me").json()["sprache"] == "de-ch"


def test_put_meine_sprache_weist_unbekannte_marke_ab(portal):
    """Nur die vier Angebotssprachen: 422, users.sprache unangetastet."""
    melde_an(portal.client, portal.db_pfad, "code-spra4")
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "fr"}
    ).status_code == 200

    antwort = portal.client.put("/auth/me/sprache", json={"sprache": "xx"})
    assert antwort.status_code == 422, antwort.text
    assert users_sprache(portal.db_pfad, "lisa@example.org") == "fr"


def test_put_meine_sprache_normalisiert_marke(portal):
    """Groß-/Kleinschreibung und '_' → '-' werden akzeptiert (Hauskonven­tion
    der Resolver-Normalisierung, app/i18n._normalisiere-Equivalent)."""
    melde_an(portal.client, portal.db_pfad, "code-spra5")

    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": " EN "}
    ).json()["sprache"] == "en"
    assert portal.client.put(
        "/auth/me/sprache", json={"sprache": "de_ch"}
    ).json()["sprache"] == "de-ch"
