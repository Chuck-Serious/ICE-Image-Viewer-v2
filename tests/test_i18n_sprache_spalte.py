"""TB-23a (#26): users.sprache-Spalte — isolierte ALTER-Nachrüstung.

Issue #26 benötigt einen persistenten Sprachwunsch pro Nutzer. Die Spalte
kommt ALS NACHRÜSTUNG (idempotenter ALTER-Block in app/schema.py), nicht
über die CREATE-Tabelle — die Parallellane TB-19b (#20) rüstet ebenfalls
Spalten nach; getrennte Blöcke mergen konfliktfrei, und bestehende
Installationen (Dauerstand-DB!) behalten ihre Daten.

Echte SQLite-Datei, kein Mocking (Hausmuster test_db.py).
"""

import sqlite3

from app.schema import init_database


def _verbinde(pfad) -> sqlite3.Connection:
    conn = sqlite3.connect(str(pfad))
    return conn


def _spalten(conn, tabelle: str) -> set[str]:
    return {zeile[1] for zeile in conn.execute(f"PRAGMA table_info({tabelle})")}


def test_frisches_schema_hat_sprache_spalte(tmp_path):
    """Initiale Inbetriebnahme: users trägt sprache (NULL = keine Wahl)."""
    conn = _verbinde(tmp_path / "frisch.sqlite3")
    try:
        init_database(conn)
        assert "sprache" in _spalten(conn, "users")
    finally:
        conn.close()


def test_bestehende_datenbank_wird_nachgeruestet_ohne_datenverlust(tmp_path):
    """Altinstallation ohne sprache-Spalte: ALTER rüstet nach, Bestand
    bleibt vollständig erhalten (Dauerstand-DB-Pfad)."""
    pfad = tmp_path / "bestand.sqlite3"
    conn = _verbinde(pfad)
    try:
        # Legacy-Shape der users-Tabelle (VOR TB-23a), von Hand gebaut:
        conn.execute(
            "CREATE TABLE users ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " email TEXT NOT NULL UNIQUE,"
            " is_admin INTEGER NOT NULL DEFAULT 0,"
            " created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO users (email, is_admin, created_at)"
            " VALUES ('chefin@example.org', 1, '2026-01-01')"
        )
        conn.commit()

        init_database(conn)

        assert "sprache" in _spalten(conn, "users")
        bestand = conn.execute(
            "SELECT email, is_admin FROM users"
        ).fetchall()
        assert bestand == [("chefin@example.org", 1)]
    finally:
        conn.close()


def test_migrationsblock_ist_idempotent(tmp_path):
    """Jeder Start ruft init_database — doppelt angewandt darf nichts
    brechen und nicht verdoppeln."""
    pfad = tmp_path / "idempotenz.sqlite3"
    conn = _verbinde(pfad)
    try:
        init_database(conn)
        init_database(conn)
        assert "sprache" in _spalten(conn, "users")
        # Genau EIN Definitionsstmt der Spalte (PRAGMA listet sie einmal):
        summe = [
            zeile[1]
            for zeile in conn.execute("PRAGMA table_info(users)")
            if zeile[1] == "sprache"
        ]
        assert len(summe) == 1
    finally:
        conn.close()
