"""Tests fuer den extrahierten Guarded-Rescan-Kern (Remediation 2026-12-07).

Bisher steckten isdir-Guard + scan_images+ingest+commit + Statistik-Log
dreifach duplicated: routes_catalog.rescan, rescan_cli.naechtlicher_rescan
und medien_watcher._rescan_einmal — und die MEDINSTAMM_FEHLT-Warnung
stand zusaetzlich doppelt in medien_watcher.py. Neu: EIN Kern
(`app.medienstamm.guarded_rescan`), den alle drei Aufrufer nutzen;
RESKIP (fehlender Stamm) -> Rueckgabe None + MEDINSTAMM_FEHLT-Logzeile,
kein DB-Mut (bindend, ADR-0012).

Direkte Kern-Tests hier (Verhaltens-Checks der drei Aufrufer leben in
deren Testmodulen: tests/test_nacht_rescan.py, tests/test_medien_watcher.py,
tests/test_catalog_api.py — bewusst KEINE Duplikate dieser Behauptungen).
"""

import logging
import sqlite3

import pytest

from app.catalog import ensure_schema
from app.medienstamm import MEDINSTAMM_HERKUENSTE, Medienziele, guarded_rescan
from app.db import open_database


@pytest.fixture()
def kleine_welt(tmp_path):
    """Mini-Medienstamm mit zwei 'Bildern' + leere DB."""
    stamm = tmp_path / "pictures"
    (stamm / "Sommer").mkdir(parents=True)
    (stamm / "Sommer" / "a.png").write_bytes(b"\x89PNG-alpha")
    (stamm / "Sommer" / "b.jpg").write_bytes(b"\xff\xd8-beta")
    return Medienziele(media_path=str(stamm),
                       db_path=str(tmp_path / "viewer.sqlite3"))


def test_medienziele_traegt_paar_statt_loser_argumente(kleine_welt):
    """Data-Clump-Korrektur: Medienziele ist ein NamedTuple (media_path,
    db_path) und wird an Kern, Watcher-Konstruktor und CLI-Args gereicht."""
    assert kleine_welt.media_path.endswith("pictures")
    assert kleine_welt.db_path.endswith("viewer.sqlite3")
    assert set(MEDINSTAMM_HERKUENSTE) == {"serve", "watcher", "cli"}


def test_guarded_rescan_ingestet_und_loggt_statistik(kleine_welt, caplog):
    """Gluecklicher Weg: scan_images+ingest+commit laeuft, Statistik kehrt
    zurueck und erscheint journalctl-freundlich als RESCAN_STATISTIK auf
    Logger ice.resilienz — Format (Keyword-Paare) unverändert."""
    with caplog.at_level(logging.INFO, logger="ice.resilienz"):
        statistik = guarded_rescan(kleine_welt, "watcher")
    assert statistik == {
        "added": 2, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }
    treffer = [r for r in caplog.records if "RESCAN_STATISTIK" in r.getMessage()]
    assert treffer, "RESCAN_STATISTIK-Logzeile fehlt"
    zeile = treffer[0].getMessage()
    assert "added=2" in zeile and "updated=0" in zeile
    assert "deleted_soft=0" in zeile
    assert "Medienpfad=" in zeile
    assert treffer[0].name == "ice.resilienz"

    # Bestand wirklich in der DB (committed, nicht bloss Transaction):
    conn = open_database(kleine_welt.db_path)
    try:
        pfade = {zeile[0] for zeile in conn.execute("SELECT path_rel FROM images")}
    finally:
        conn.close()
    assert pfade == {"Sommer/a.png", "Sommer/b.jpg"}


def test_guarded_rescan_idempotent_zweiter_lauf_leer(kleine_welt):
    """Zweiter Lauf desselben Stamms: Statistik faellt auf 0/0/0 (Ingest
    idempotent) — der Kern dupliziert die Ingest-Logik nicht."""
    erste = guarded_rescan(kleine_welt, "serve")
    zweite = guarded_rescan(kleine_welt, "serve")
    assert erste == {
        "added": 2, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }
    assert zweite == {
        "added": 0, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }


def test_guarded_rescan_skip_fehlender_stamm(kleine_welt, caplog):
    """RESKIP (bindend): fehlender Stamm -> Rueckgabe None, MEDINSTAMM_FEHLT-
    Warnzeile (mit herkunftsbezogenem Platzhalter), KEIN Datenbank-Mut."""
    # DB mit Bestand vorbelegen (aeusserer Bestand, Stammpfad weg):
    conn = open_database(kleine_welt.db_path)
    try:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO images (path_rel, album, mtime, deleted_at)"
            " VALUES ('Alt/x.png', 'Alt', 1.0, NULL)")
        conn.commit()
    finally:
        conn.close()

    zeile = Medienziele(media_path=kleine_welt.media_path + "-weg",
                        db_path=kleine_welt.db_path)
    with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
        resultat = guarded_rescan(zeile, "cli")

    assert resultat is None
    warn = [r for r in caplog.records if "MEDINSTAMM_FEHLT" in r.getMessage()]
    assert warn, "MEDINSTAMM_FEHLT-Warnung des Kerns fehlt"
    assert "RESKIP" in warn[0].getMessage()
    assert "LUKS" in warn[0].getMessage()

    # Kein Mut: der Alt-Bestand ist nicht weich geloescht worden.
    conn = open_database(kleine_welt.db_path)
    try:
        geloescht = conn.execute(
            "SELECT COUNT(*) FROM images WHERE deleted_at IS NOT NULL"
        ).fetchone()[0]
        zeilen = conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
    finally:
        conn.close()
    assert (zeilen, geloescht) == (1, 0)


def test_guarded_rescan_warnung_unterscheidet_herkunft(kleine_welt, caplog):
    """Die Warnung wird platzhaltergetrieben je herkunft formuliert — der
    alte Doppelfehlertext (serve/watcher/cli) entsteht an nur EINER Stelle."""
    zeile = Medienziele(media_path=str(kleine_welt.media_path) + "-fehlt",
                        db_path=kleine_welt.db_path)
    with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
        for herkunft in ("serve", "watcher", "cli"):
            assert guarded_rescan(zeile, herkunft) is None
    texte = [r.getMessage() for r in caplog.records
             if "MEDINSTAMM_FEHLT" in r.getMessage()]
    assert len(texte) == 3
    assert any("RESKIP" in t for t in texte)          # cli
    assert any("Nutzer=watcher" in t for t in texte)  # watcher
    assert any("Nutzer=serve" in t for t in texte)    # serve
