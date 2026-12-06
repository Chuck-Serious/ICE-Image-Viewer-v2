"""SQLite-Anbindung (TB-1, ADR-0006).

Eine Datenbankdatei im Volume; WAL-Modus fuer parallele Lesezugriffe,
da Jellyfin-Parallelbetrieb und mehrere uvicorn-Worker lesen sollen.

Thread-Übergreifende Verwendung: FastAPI führt Generator-Dependencies
(Request-Connections) in einem Threadpool aus – die Verbindung kann in
einem Thread erstellt und in einem anderen geschlossen werden. Daher
wird ``check_same_thread=False`` gesetzt; sicher, weil jede Verbindung
ausschließlich von EINEM Request genutzt wird (Request-Scoping) und
SQLite selbst per WAL parallele Zugriffe koordiniert.
"""

import sqlite3


def open_database(db_path: str) -> sqlite3.Connection:
    """Öffnet die SQLite-Datenbank und schaltet den WAL-Modus ein."""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn
