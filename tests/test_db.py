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
