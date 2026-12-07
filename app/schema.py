"""SQLite-Schema des Benutzerportals (TB-2, ADR-0003/0006).

Eine Tabellenfamilie, klein gehaltene Migration: Initiales DDL per
CREATE TABLE IF NOT EXISTS, idempotent bei jedem Start. Spalten, die
Tickets später nachrüsten, kommen als ISOLIERTE ALTER-Blöcke (siehe
unten) — datenerhaltend und idempotent per PRAGMA table_info.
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

# ── Spalten-Nachrüstung (ALTER-Blöcke) ────────────────────────────────────
#
# Stil-Rubrik: JE Ticket sein EIGENER, ISOLIERTER Block (Parallellanen
# rüsten ebenfalls Spalten nach, z.B. TB-19b) — bestehende Installationen
# werden datenerhaltend nachgerüstet, die CREATE-Tabelle bleibt unberührt.
# Idempotent per PRAGMA table_info: Vorhandenes wird nicht angefasst.


#: TB-23a (#26): Spalten der users-Tabelle, die hier nachgerüstet werden.
#: Format je Eintrag: (Spaltenname, SQL-Typdefinition).
_SPRACHE_SPALTEN_USERS: Final[tuple[tuple[str, str], ...]] = (
    ("sprache", "TEXT"),
)


def _rueste_users_spalten_nach(conn) -> None:
    """TB-23a (#26): users.sprache datenerhaltend nachrüsten (idempotent).

    NULL bedeutet 'keine eigene Wahl getroffen' — die Resolver-Kette
    (app/i18n.loese_sprache) fällt dann auf Accept-Language/Fallback.
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(users)")
    }
    for name, typdefinition in _SPRACHE_SPALTEN_USERS:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE users ADD COLUMN {name} {typdefinition}"
            )


def init_database(conn) -> None:
    """Legt das Portalschema an (idempotent), rüstet Spalten nach und
    schreibt die Transaktion fest."""
    conn.executescript(_PORTAL_SCHEMA)
    _rueste_users_spalten_nach(conn)
    conn.commit()
