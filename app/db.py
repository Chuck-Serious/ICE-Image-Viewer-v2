"""SQLite-Anbindung (TB-1, ADR-0006).

Eine Datenbankdatei im Volume; WAL-Modus fuer parallele Lesezugriffe,
da Jellyfin-Parallelbetrieb und mehrere uvicorn-Worker lesen sollen.
"""

import sqlite3


def open_database(db_path: str) -> sqlite3.Connection:
    """Öffnet die SQLite-Datenbank und schaltet den WAL-Modus ein."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn
