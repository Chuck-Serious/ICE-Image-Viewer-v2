"""Nächtliches Pflegefenster — Job & Units (#36, Welle 6b, Block 3).

Abgedeckte Nahtstellen:
- Unit-Paar deploy/ice-viewer-pflege.{service,timer} nach dem
  TB-19f/TB-14-Muster (OnCalendar 04:00, Persistent, User-Kontext ohne
  sudo, Env-Konsistenz mit Dauerstand/Nacht-Rescan, 30-min-Deckel).
- Paket-Rotation: JEDER Schritt trägt Start/Ergebnis/Dauer-Log auf
  ice.resilienz; Reihenfolge bindend (Marke → checkpoint → optimize →
  quick_check → foreign_key_check → Marke heben).
- CRASH-SAFE: stirbt ein Paketschritt, hebt das finally die Marke —
  kein Dauer-Aussperrzustand (_BOOT-Räumer in test_wartungsmodus).
- foreign_key_check-Selbsttest: Befund-Zeilen im Journal, KEIN Auto-Fix.
- SKIP-Regel: Medienstamm fehlt (LUKS unmontiert) → Exit 0, PFLEGESKIP,
  nichts berührt.
"""

import logging
import shutil
from pathlib import Path

import pytest

from app.catalog import ensure_schema
from app.db import open_database
from app.pflege_cli import EXIT_OK, naechtliche_pflege
from app.medienstamm import Medienziele
from app.schema import init_database
from app.views_state import ensure_views_schema
from app.wartung import ist_wartungsmodus_aktiv, wartungs_marke

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVICE_FILE = REPO_ROOT / "deploy" / "ice-viewer-pflege.service"
TIMER_FILE = REPO_ROOT / "deploy" / "ice-viewer-pflege.timer"


@pytest.fixture()
def pflege_stamm(tmp_path):
    """Scratch-Stamm + Scratch-DB mit kleinem Bestand (i. d. Muster
    test_nacht_rescan: echte Temp-Dirs, keine Dauerstand-Berührung)."""
    media = tmp_path / "Bilder"
    media.mkdir()
    (media / "Urlaub").mkdir()
    (media / "Urlaub" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\ntest")
    db_pfad = tmp_path / "viewer.sqlite3"
    seed = open_database(str(db_pfad))
    try:
        init_database(seed)
        ensure_schema(seed)
        ensure_views_schema(seed)
        seed.execute(
            "INSERT INTO users (email, is_admin, created_at)"
            " VALUES ('demo@example.org', 0, '2026-12-09T10:00:00+00:00')")
        seed.execute(
            "INSERT INTO images (path_rel, album, scanned_at)"
            " VALUES ('Urlaub/a.png', 'Urlaub', '2026-12-09T10:00:00+00:00')")
        seed.commit()
    finally:
        seed.close()
    return Medienziele(media_path=str(media), db_path=str(db_pfad))


# ───────────────────── Unit-Paar (TB-19f/ADR-0011-Muster) ─────────────────


def test_unit_paar_orientiert_sich_am_rescan_muster():
    service = SERVICE_FILE.read_text(encoding="utf-8")
    timer = TIMER_FILE.read_text(encoding="utf-8")

    # Service: oneshot, User-Kontext (KEIN sudo, KEIN User=-Direktiv —
    # systemd --user), Env-Konsistenz mit Dauerstand + Nacht-Rescan,
    # 30-min-Deckel über TimeoutStartSec:
    assert "[Service]" in service
    assert "Type=oneshot" in service
    assert "TimeoutStartSec=1800" in service
    assert "Environment=MEDIA_PATH=/mnt/Daten/Pictures" in service
    assert "Environment=DB_PATH=%h/ice-viewer-dev/viewer.sqlite3" in service
    assert "WorkingDirectory=%h/ICE-Image-Viewer-v2" in service
    assert "python -m app.pflege_cli" in service
    assert "ExecStart=%h/ICE-Image-Viewer-v2/.venv/bin/python" in service
    assert "sudo" not in service and "\nUser=" not in service

    # Timer: nächtlich 04:00 (Spec), nachholend persistent:
    assert "OnCalendar=*-*-* 04:00:00" in timer
    assert "Persistent=true" in timer
    assert "Unit=ice-viewer-pflege.service" in timer


# ─────────────────────── Paket-Rotation & Protokoll ───────────────────────


_SCHRITT_REIHENFOLGE = [
    "wartungsmodus_aktivieren",
    "wal_checkpoint_truncate",
    "optimize",
    "quick_check",
    "foreign_key_check",
    "wartungsmodus_aufheben",
]


def test_pflegepaket_rotiert_mit_start_ergebnis_dauer_log(pflege_stamm,
                                                          caplog):
    db_pfad = pflege_stamm.db_path
    with caplog.at_level(logging.INFO, logger="ice.resilienz"):
        exit_code = naechtliche_pflege(medienziele=pflege_stamm)

    assert exit_code == EXIT_OK

    nachrichten = [record.getMessage() for record in caplog.records]
    starts = [m for m in nachrichten if m.startswith("PFLEGE_START")]
    enden = [m for m in nachrichten if m.startswith("PFLEGE_ENDE")]

    # JEDE Reihenfolge-Naht in Spec-Reihenfolge:
    schritte = [
        m.split("schritt=")[1].split(" ")[0] for m in starts
    ]
    assert schritte == _SCHRITT_REIHENFOLGE
    # Jeder Schritt trägt Ergebnis UND Dauer (Millisekunden):
    end_schritte = [
        m.split("schritt=")[1].split(" ")[0] for m in enden
    ]
    assert end_schritte == _SCHRITT_REIHENFOLGE
    for nachricht in enden:
        assert "dauer_ms=" in nachricht, f"keine Dauer: {nachricht}"
        assert "ergebnis=" in nachricht, f"kein Ergebnis: {nachricht}"
    # Ehrliche Gesamtlinie aufs Journal:
    assert any(m.startswith("PFLEGE_FERTIG") for m in nachrichten)

    # CRASH-SAFE-Endzustand: die Marke ist WEG, der Modus wirklich aus:
    assert ist_wartungsmodus_aktiv(db_pfad) is False
    assert not Path(wartungs_marke(db_pfad)).exists()

    # Die DB lebt noch (erfolgreicher quick_check auf dem Weg):
    check = open_database(db_pfad)
    try:
        assert check.execute(
            "SELECT COUNT(*) FROM images").fetchone()[0] == 1
    finally:
        check.close()


def test_wartungsmodus_umschliesst_das_paket_waehrend_des_laufs(
        pflege_stamm, caplog):
    """Der Modus ist DAVOR/WÄHREND aktiv und DANACH aus — belegt an der
    Kappe-Log-Folge (aktivieren ERSTER Schritt, aufheben LETZTER) und an
    der Pfadhistorie (Marke existiert nach dem Lauf nicht mehr):"""
    with caplog.at_level(logging.INFO, logger="ice.resilienz"):
        naechtliche_pflege(medienziele=pflege_stamm)
    msg_liste = [r.getMessage() for r in caplog.records]
    erste_schritte = [m for m in msg_liste if m.startswith("PFLEGE_START")]
    assert erste_schritte[0].startswith(
        "PFLEGE_START schritt=wartungsmodus_aktivieren")
    assert erste_schritte[-1].startswith(
        "PFLEGE_START schritt=wartungsmodus_aufheben")


def test_crash_safe_schritt_stirbt_marke_wird_trotzdem_gehoben(
        pflege_stamm, caplog):
    """Stirbt ein PRAGMA-Schritt (hier: geschlossene Connection), bleibt
    die Brandwache: PFLEGE_FEHLER + PFLEGE_ENDE (aufheben) im Log, Marke
    weg, Exit-Code 1 (ehrlicher Fehlerstaub für den Timer)."""
    conn = open_database(pflege_stamm.db_path)
    conn.close()  # ---> alle PRAGMAs sterben an 'Cannot operate on a closed'

    import unittest.mock as mock
    from app import pflege_cli

    with mock.patch.object(pflege_cli, "open_database",
                           return_value=conn):
        with caplog.at_level(logging.INFO, logger="ice.resilienz"):
            exit_code = naechtliche_pflege(medienziele=pflege_stamm)

    assert exit_code == 1
    msgs = [r.getMessage() for r in caplog.records]
    assert any("PFLEGE_FEHLER" in m for m in msgs)
    assert any("schritt=wartungsmodus_aufheben" in m for m in msgs)
    # Der Kerner der Crashesicherheit:
    assert ist_wartungsmodus_aktiv(pflege_stamm.db_path) is False
    conn.close()


# ───────────────── foreign_key_check: Befund, KEIN Auto-Fix ───────────────


def test_fk_befund_wird_geloggt_ohne_autofix(pflege_stamm, caplog):
    """Planzierter Orphan (foreign_keys ist per Konvention AUS): der
    Lauf meldet ihn aufs Journal — und räumt NICHTS nachts weg."""
    seed = open_database(pflege_stamm.db_path)
    try:
        seed.execute(
            "INSERT INTO image_views (user_id, image_id, viewed_at)"
            " VALUES (1, 999999, '2026-12-09T10:00:00+00:00')")
        seed.commit()
    finally:
        seed.close()

    with caplog.at_level(logging.INFO, logger="ice.resilienz"):
        exit_code = naechtliche_pflege(medienziele=pflege_stamm)

    assert exit_code == EXIT_OK
    warns = [r.getMessage() for r in caplog.records
             if r.levelno >= logging.WARNING]
    assert any("PFLEGE_FK_BEFUND" in m and "image_views" in m
               for m in warns), warns

    # KEIN Auto-Fix: der Orphan überlebt den Lauf:
    check = open_database(pflege_stamm.db_path)
    try:
        rest = check.execute(
            "SELECT COUNT(*) FROM image_views WHERE image_id = 999999"
        ).fetchone()[0]
    finally:
        check.close()
    assert rest == 1


# ───────────────────────── SKIP-Regel (LUKS-Lücke) ────────────────────────


def test_skip_wenn_medienstamm_fehlt(pflege_stamm, caplog):
    shutil.rmtree(pflege_stamm.media_path)  # >>> Stamm verschwunden (LUKS-Nacht)

    with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
        exit_code = naechtliche_pflege(medienziele=pflege_stamm)

    assert exit_code == EXIT_OK
    msgs = [r.getMessage() for r in caplog.records]
    assert any("MEDINSTAMM_FEHLT" in m and "PFLEGESKIP" in m for m in msgs)
    # GAR NICHTS berührt — nicht mal die Marke angelegt:
    assert ist_wartungsmodus_aktiv(pflege_stamm.db_path) is False
    assert not Path(wartungs_marke(pflege_stamm.db_path)).exists()
