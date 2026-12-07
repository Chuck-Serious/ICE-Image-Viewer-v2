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
    gesperrt INTEGER NOT NULL DEFAULT 0,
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


#: Nachträglich eingeführte Spalten (Migration im Ensure-Stil): je Ziel-
#: tabelle eine Liste von Spaltendefinitionen, die per ALTER TABLE
#: nachgetragen werden, FALLS sie fehlen. Bindend seit TB-19b: ``gesperrt``
#: (Issue #20, Semantik „Sperren = neue Spalte“) — bestehende Datenbanken
#: vor dem Tick erhalten die Spalte mit DEFAULT 0 (Bestand gilt als nicht
#: gesperrt), frische Datenbanken tragen sie schon im DDL oben.
_NACHTRAEGLICHE_SPALTEN: Final[dict[str, tuple[str, ...]]] = {
    "users": ("gesperrt INTEGER NOT NULL DEFAULT 0",),
}


def init_database(conn) -> None:
    """Legt das Portalschema an (idempotent) und schreibt die Transaktion fest.

    Teil der Idempotenz ist die Spalten-Migration: fehlende Spalten aus
    :data:`_NACHTRAEGLICHE_SPALTEN` werden per ALTER TABLE ergänzt
    (Existenzprüfung via PRAGMA table_info, kein scheiterndes Duplikat-ALTER).
    """
    conn.executescript(_PORTAL_SCHEMA)
    for tabelle, spalten in _NACHTRAEGLICHE_SPALTEN.items():
        vorhanden = {
            zeile[1]  # PRAGMA table_info: Index 1 = Spaltenname (fabrikunabhängig)
            for zeile in conn.execute(f"PRAGMA table_info({tabelle})")
        }
        for definition in spalten:
            spaltenname = definition.split(maxsplit=1)[0]
            if spaltenname in vorhanden:
                continue
            conn.execute(f"ALTER TABLE {tabelle} ADD COLUMN {definition}")
    conn.commit()
