"""T6 — Jellyfin-Poller: Schema- und Lesekern-Nägel.

Testmuster (Hauskonvention): jede Probe nachweist EINEN Vertrag des Specs
(Wave-Spec 6c, T6-Abschnitt) — Poll-Position persistent + Boot-Initial
NOW-24h, SessionStarted-Filter, stiller Ausfalltakt, Einreihung je Treffer.
"""

import sqlite3
from pathlib import Path

import pytest

from app.schema import init_database


def test_jellyfin_poll_tabelle_lebt_und_ist_singleton(tmp_path):
    """SCHEMA-Nagel: init_database legt jellyfin_poll an (datenerhaltend,
    idempotent); die Singleton-Check-Bedingung wehrt eine Zweitzeile ab."""
    db_pfad = tmp_path / "viewer.sqlite3"
    conn = sqlite3.connect(db_pfad)
    init_database(conn)
    conn.commit()

    conn.execute(
        "INSERT INTO jellyfin_poll (id, min_date) VALUES (1, '2026-12-10T08:00:00+00:00')")
    conn.commit()

    # Idempotenter Zweitlauf darf niemals scheitern:
    init_database(conn)
    conn.commit()
    assert conn.execute(
        "SELECT min_date FROM jellyfin_poll WHERE id = 1").fetchone()[0] \
        == "2026-12-10T08:00:00+00:00", (
        "Der Zweitlauf berührt den Bestand nicht")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO jellyfin_poll (id, min_date) VALUES (1, 'x')")
    conn.close()


def test_jellyfin_poll_startet_leer(tmp_path):
    """BOOT-vacant-Nagel: frische DB → Tabelle existiert, enthielte KEINE
    Zeile (die NOW-24h-Erstinitialisierung schreibt der Poller selbst)."""
    db_pfad = tmp_path / "viewer.sqlite3"
    conn = sqlite3.connect(db_pfad)
    init_database(conn)
    conn.commit()
    assert conn.execute(
        "SELECT COUNT(*) FROM jellyfin_poll").fetchone()[0] == 0
    conn.close()
