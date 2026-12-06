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

    FastAPI erstellt die Generator-Connection in einem Threadpool-Thread
    und schließt sie womöglich in einem anderen (beliebter 500er mit
    check_same_thread=True). Die Verbindung MUSS thread-übergreifend
    nutz- und schließbar sein (TB-1-Nachtrag beim Prototyping).
    """
    import threading

    db_pfad = str(tmp_path / "threads.sqlite3")
    conn = open_database(db_pfad)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()

    fehler: list[Exception] = []

    def nutzen_in_anderem_thread():
        try:
            conn.execute("INSERT INTO t VALUES (?)", (1,))
            conn.commit()
        except Exception as e:  # noqa: BLE001 - Test sammelt
            fehler.append(e)

    arbeiter = [threading.Thread(target=nutzen_in_anderem_thread) for _ in range(3)]
    for a in arbeiter:
        a.start()
    for a in arbeiter:
        a.join()

    try:
        conn.close()  # Schließen im Haupt-Thread, genutzt in anderen
    except Exception as e:  # noqa: BLE001
        fehler.append(e)

    assert fehler == []
