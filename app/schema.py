"""SQLite-Schema des Benutzerportals (TB-2, ADR-0003/0006).

Eine Tabellenfamilie, klein gehaltene Migration: Initiales DDL per
CREATE TABLE IF NOT EXISTS, idempotent bei jedem Start.
"""

from typing import Final

#: Flag-Spalten der users-Tabelle – pro Benutzer, kein Rollensystem (ADR-0003).
FLAG_COLUMNS: Final[tuple[str, ...]] = (
    "download",
    "upload",
    "rotate",
    "mark_private",
    "edit_description",
    "edit_capture_date",
)

_PORTAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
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

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    token_hash TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_pending_requests_email_status
    ON pending_requests (email, status);

CREATE TABLE IF NOT EXISTS invite_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    user_id INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
"""


def init_database(conn) -> None:
    """Legt das Portalschema an (idempotent) und schreibt die Transaktion fest."""
    conn.executescript(_PORTAL_SCHEMA)
    conn.commit()
