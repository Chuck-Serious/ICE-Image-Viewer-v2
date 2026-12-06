"""Datenbank-Tests: echte SQLite-Datei, kein Mocking (TB-1, ADR-0006)."""

import tempfile
from pathlib import Path

from app.db import open_database


def test_datenbank_wird_im_wal_modus_geoeffnet():
    """WAL-Modus fuer parallele Lesezugriffe (ADR-0006)."""
    with tempfile.TemporaryDirectory() as tmp:
        pfad = Path(tmp) / "viewer.sqlite3"
        conn = open_database(str(pfad))
        try:
            modus = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert modus.lower() == "wal"
        finally:
            conn.close()


def test_verbindung_ist_thread_uebergreifend_schliessbar(tmp_path):
    """Race der Request-Dependencies (Browser: parallele Requests).

    FastAPI erstellt die Generator-Connection in einem Threadpool-Thread,
    nutzt sie dort und schließt sie womöglich in einem anderen (beliebter
    500er mit check_same_thread=True). Genau diese sequentielle
    thread-übergreifende Nutzung MUSS funktionieren (TB-1-Nachtrag beim
    Prototyping). Gleichzeitiger Zugriff auf EINE Verbindung ist dagegen
    nicht das abgedeckte Muster (SQLite-Verschränkung wäre separate Frage).
    """
    import sqlite3
    import threading

    db_pfad = str(tmp_path / "threads.sqlite3")
    ergebnisse: dict[str, sqlite3.Connection] = {}
    barrier = threading.Barrier(2, timeout=5)

    def erstellen():
        ergebnisse["conn"] = open_database(db_pfad)
        barrier.wait()  # B erst lassen, wenn A die Verbindung hat

    def schliessen():
        barrier.wait()
        conn = ergebnisse["conn"]
        conn.execute("CREATE TABLE t (x INTEGER)")  # Nutzung in fremdem Thread
        conn.commit()
        conn.close()  # Schließen in anderem Thread als erstellt

    a = threading.Thread(target=erstellen)
    b = threading.Thread(target=schliessen)
    a.start(); b.start(); a.join(timeout=5); b.join(timeout=5)

    assert a.is_alive() is False and b.is_alive() is False, "Deadlock im Thread-Handshake"
