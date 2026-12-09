"""Tests für den nächtlichen Sicherheits-Rescan (TB-14, ADR-0011).

Abgedeckte Akzeptanzkriterien des Tickets:
- SKIP-Regel: MEDIA_PATH kein Verzeichnis → kein DB-Mut, Exit 0,
  journalctl-freundliche Logzeile (MEDINSTAMM_FEHLT/RESKIP, ice.resilienz).
- Erfolgreicher Kleinscan gegen temporäres Fixture-Medienverzeichnis
  (_REUSE_ der Scanner-Logik scan_images/ingest, idempotenter Zweitalauf).
- Unit-Datei-Assertions: Timer-Zeit 03:30/Persistent, service oneshot,
  Env-Konsistenz zur Dauerstand-Unit (MEDIA_PATH/DB_PATH/%h-ice-viewer-dev).
"""

import logging
import os
import sqlite3
from pathlib import Path

import pytest

from app.catalog import ensure_schema
from app.medienstamm import Medienziele
from app.rescan_cli import naechtlicher_rescan
from app.db import open_database

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVICE_FILE = REPO_ROOT / "deploy" / "ice-viewer-rescan.service"
TIMER_FILE = REPO_ROOT / "deploy" / "ice-viewer-rescan.timer"


@pytest.fixture()
def bilde_fixture(tmp_path):
    """Fake-Medienverzeichnis mit ein paar 'Bildern' (nur Extension zählt)."""
    mediapath = tmp_path / "media" / "Urlaub"
    mediapath.mkdir(parents=True)
    for name in ("a.png", "b.jpg", "c.jpeg"):
        (mediapath / name).write_bytes(b"\x89PNG\r\n" + name.encode())
    return tmp_path / "media", mediapath, mediapath.parent.parent / "viewer.sqlite3"


@pytest.fixture()
def muster_db(tmp_path):
    """Vorbestückte DB mit einem AKTIVEN Bild (für SKIP = kein Mut prüfbar)."""
    db_path = tmp_path / "viewer.sqlite3"
    conn = open_database(str(db_path))
    ensure_schema(conn)
    conn.execute(
        "INSERT INTO images (path_rel, album, mtime, deleted_at)"
        " VALUES ('Urlaub/a.png', 'Urlaub', 123.0, NULL)")
    conn.commit()
    vorher = list(conn.execute("SELECT path_rel, deleted_at FROM images"))
    conn.close()
    return db_path, vorher


def test_skip_medienstamm_fehlt_kein_mut_exit0(caplog, muster_db):
    """SKIP-Regel: fehlender Stammpfad → Exit 0, Logzeile, KEIN Soft-Delete."""
    db_path, vorher = muster_db
    fehlender_stamm = str(Path(db_path).parent / "der_media_weg_fehlt")

    with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
        exit_code = naechtlicher_rescan(
            medienziele=Medienziele(media_path=fehlender_stamm,
                                    db_path=str(db_path)))

    assert exit_code == 0
    treffer = [r for r in caplog.records
               if "MEDINSTAMM_FEHLT" in r.getMessage()
               and "RESKIP" in r.getMessage()]
    assert treffer, "Erwartete MEDINSTAMM_FEHLT/RESKIP-Logzeile"
    assert "LUKS" in treffer[0].getMessage()

    # Keine DB-Mutation: das aktive Bild ist NICHT weichgelöscht worden.
    conn = open_database(str(db_path))
    nachher = list(conn.execute("SELECT path_rel, deleted_at FROM images"))
    conn.close()
    assert nachher == vorher
    assert nachher[0][1] is None


def test_skip_erzeugt_keine_neue_row(muster_db):
    db_path, _ = muster_db
    naechtlicher_rescan(
        medienziele=Medienziele(media_path="/nirgendwo/nicht_da",
                                db_path=str(db_path)))
    conn = open_database(str(db_path))
    zeilen = list(conn.execute("SELECT COUNT(*) FROM images"))[0][0]
    geloescht = list(conn.execute("SELECT COUNT(*) FROM images WHERE deleted_at IS NOT NULL"))[0][0]
    conn.close()
    assert zeilen == 1 and geloescht == 0


def test_kleinscan_ingestet_statistik_und_idempotent(bilde_fixture, capsys):
    """Kleinscan gegen Temp-Fixture: Statistik stimmt, Zweitlauf = 0/0/0."""
    media_root, _, db_path = bilde_fixture

    stats_runs: list[dict] = []
    exit1 = naechtlicher_rescan(
        medienziele=Medienziele(media_path=str(media_root),
                                db_path=str(db_path)),
        stat_melder=stats_runs.append)
    assert exit1 == 0
    assert stats_runs == [{
        "added": 3, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }]

    conn = open_database(str(db_path))
    vorhanden = {row[0] for row in conn.execute("SELECT path_rel FROM images")}
    conn.close()
    assert vorhanden == {"Urlaub/a.png", "Urlaub/b.jpg", "Urlaub/c.jpeg"}

    # Idempotenter Zweitlauf (auch robust ggü. Doppel-Abgleich mit Watcher).
    exit2 = naechtlicher_rescan(
        medienziele=Medienziele(media_path=str(media_root),
                                db_path=str(db_path)),
        stat_melder=stats_runs.append)
    assert exit2 == 0
    assert stats_runs[-1] == {
        "added": 0, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }


def test_statistik_im_log_rescan(caplog, bilde_fixture):
    """Statistik erscheint journalctl-freundlich als RESCAN_STATISTIK;
    geprueft ueber caplog (Remediation: kein Dynamic-stderr-Handler mehr,
    klassisches caplog-Muster statt capsys-Trickery)."""
    media_root, _, db_path = bilde_fixture
    with caplog.at_level(logging.INFO, logger="ice.resilienz"):
        naechtlicher_rescan(
            medienziele=Medienziele(media_path=str(media_root),
                                    db_path=str(db_path)))
    texte = [r.getMessage() for r in caplog.records
             if "RESCAN_STATISTIK" in r.getMessage()]
    assert texte, "RESCAN_STATISTIK-Logzeile fehlt"
    zeile = texte[0]
    assert "added=3" in zeile and "updated=0" in zeile and "deleted_soft=0" in zeile


def test_unit_service_oneshot_envfile():
    text = SERVICE_FILE.read_text(encoding="utf-8")
    assert "Type=oneshot" in text
    assert "python -m app.rescan_cli" in text
    assert "Environment=MEDIA_PATH=/mnt/Daten/Pictures" in text
    assert "Environment=DB_PATH=%h/ice-viewer-dev/viewer.sqlite3" in text
    # Env-Management analog Dauerstand (ENV=...-Zeilen, ADR-0011):
    # EnvironmentFile wird bewusst NICHT gesetzt, solange der Dauerstand
    # selbst keine nutzt.
    assert "EnvironmentFile" not in text


def test_unit_timer_zeit_persistent():
    text = TIMER_FILE.read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 03:30:00" in text
    assert "Persistent=true" in text
    assert "Unit=ice-viewer-rescan.service" in text
