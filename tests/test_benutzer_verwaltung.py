"""Benutzerverwaltung im Admin-Panel (TB-19b, Issue #20, W0.5).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) Schema: neue Spalte ``users.gesperrt`` (INTEGER NOT NULL DEFAULT 0,
    Issue-Semantik „Sperren = neue Spalte“) — frisch angelegte Datenbanken
    tragen sie im DDL, BESTEHENDE Datenbanken erhalten sie per Migration
    im Schema-Ensure-Stil (ALTER TABLE mit Existenzprüfung).
(2) GET /admin/users: komplette Benutzerliste (email, flags, is_admin,
    gesperrt, pending) hinter Session-Admin-Gate; 404 für Nicht-Admins
    (ADR-0006-Ratbarkeit, gleicher 404-Körper wie eine unbekannte Route).
(3) POST /admin/freigaben: Freigabe einer pending-Anmeldung aus dem Panel —
    REUSE des bestehenden Freigabe-Kerns von POST /admin/approve (gleicher
    Kern-Funktionsaufruf, kein zweiter Codepfad).
(4) POST /admin/sperren/{id}: Toggle Sperren/Entsperren mit Admin-Guard;
    404 für Nicht-Admins und unbekannte IDs.
(5) Sperr-Semantik: gesperrte Benutzer werden beim LOGIN abgewiesen
    (/auth/redeem und /dev/login; Fehlertext-Vertrag TB-23: {'key',
    'platzhalter'}, KEIN Fertigsatz) und laufende Sessions sterben beim
    nächsten Request (Sitzungs-Resolver prüft gesperrt zentral); Marks
    bleiben (keine Mutation an views/private_marks), Entsperren stellt
    Zugang wieder her.

Strategie wie test_admin_panel.py: echter FastAPI-Server via TestClient,
echte Temp-SQLite, per Cookie gesetzte echte Gerätetokens; kein Mocking.
"""

import sqlite3

import pytest

from app.schema import init_database


def verbinde(db_pfad: str) -> sqlite3.Connection:
    """Testverbindung mit Row-Zugriff nach Spaltenname."""
    conn = sqlite3.connect(db_pfad)
    conn.row_factory = sqlite3.Row
    return conn


def users_spalten(conn: sqlite3.Connection) -> dict:
    """PRAGMA table_info(users) als {Spaltenname: Zeile}."""
    return {
        zeile["name"]: zeile
        for zeile in conn.execute("PRAGMA table_info(users)")
    }


# ───────────────────── Seam (1): Schema + Migration gesperrt ──────────────


def test_neue_users_tabelle_traegt_gesperrt(tmp_path):
    """Frische Datenbank: CREATE TABLE enthält gesperrt INTEGER NOT NULL
    DEFAULT 0 (Issue-Semantik „Sperren = neue Spalte“)."""
    db_pfad = str(tmp_path / "viewer.sqlite3")
    conn = verbinde(db_pfad)
    try:
        init_database(conn)
        spalten = users_spalten(conn)
        assert "gesperrt" in spalten, "Spalte users.gesperrt fehlt im DDL"
        info = spalten["gesperrt"]
        assert info["type"].upper() == "INTEGER"
        assert info["notnull"] == 1, "gesperrt muss NOT NULL sein"
        assert str(info["dflt_value"]) == "0", "gesperrt muss DEFAULT 0 sein"
    finally:
        conn.close()


def test_bestehende_users_tabelle_wird_migriert(tmp_path):
    """Migration im Ensure-Stil: eine Datenbank mit ALTEM Schema (ohne
    gesperrt — Stand vor TB-19b) wird von init_database nachgerüstet;
    bestehende Zeilen landen auf DEFAULT 0 (nicht gesperrt)."""
    db_pfad = str(tmp_path / "altstand.sqlite3")
    conn = verbinde(db_pfad)
    try:
        # Altes Schema (Vor-TB-19b) plus Bestandszeile nachbauen:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                download INTEGER NOT NULL DEFAULT 0,
                upload INTEGER NOT NULL DEFAULT 0,
                rotate INTEGER NOT NULL DEFAULT 0,
                mark_private INTEGER NOT NULL DEFAULT 0,
                edit_description INTEGER NOT NULL DEFAULT 0,
                edit_capture_date INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users (email, created_at) VALUES ('alt@example.org', '2026-01-01');
            """
        )
        conn.commit()
        assert "gesperrt" not in users_spalten(conn)

        init_database(conn)  # der zu fordernde Ensure-Assert

        spalten = users_spalten(conn)
        assert "gesperrt" in spalten, "Migration fehlte: gesperrt nicht nachgetragen"
        assert spalten["gesperrt"]["notnull"] == 1
        assert str(spalten["gesperrt"]["dflt_value"]) == "0"
        zeile = conn.execute(
            "SELECT gesperrt FROM users WHERE email = 'alt@example.org'"
        ).fetchone()
        assert zeile["gesperrt"] == 0, "Bestandszeilen müssen auf 0 (nicht gesperrt) stehen"

        # Idempotenz: erneuter Lauf darf NICHTS kaputt machen (kein Fehler,
        # Spalte bleibt genau einmal vorhanden).
        init_database(conn)
        assert sum(1 for _ in conn.execute("PRAGMA table_info(users)")) == 11
    finally:
        conn.close()
