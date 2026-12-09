"""Unit-Tests Scan & Ingest: media_scan.scan_images + catalog.ingest (TB-4).

Abgedeckte Seams:
(1) scan_images findet/ignoriert korrekt (Extensions, Sortierung, POSIX-relpath)
(2) ingest idempotent (zweiter Aufruf veraendert nichts, keine Duplikatzeilen)
(3) Soft-Delete: verschwundene Datei bekommt deleted_at, physische Datei bleibt

Echte Temp-Dirs, echte Temp-SQLite; kein Mocking (ADR-0006, TB-1-Vorgabe).
"""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.catalog import ingest
from app.media_scan import album_of, scan_images
from tests.catalog_testutil import JPG_BYTES, make_jpg, make_png


@pytest.fixture()
def bilder_stamm():
    """Temporaerer Bildstamm mit typischem Inhalt; gibt das Stamm-Path-Objekt."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_jpg(root / "Urlaub2025")
        make_jpg(root / "Urlaub2025", "strand.png")
        make_png(root / "Familie")
        make_jpg(root)  # Datei direkt im Stamm (ohne Album)
        yield root


# ---------------------------------------------------------------- Seam 1: Scan


def test_scan_findet_bilder_rekursiv_posix_relpath_sortiert(bilder_stamm):
    """Rekursives Listing: relative Pfade, POSIX-Slashes, sortiert."""
    ergebnis = scan_images(str(bilder_stamm))
    assert ergebnis == [
        "Familie/bild.png",
        "Urlaub2025/bild.jpg",
        "Urlaub2025/strand.png",
        "bild.jpg",
    ]


def test_scan_ignoriert_fremde_extensions_und_case_insensitive_erkennt(bilder_stamm):
    """Nur Fotos laut SPEC 3.1: jpg/jpeg/png/gif/webp case-insensitive; Rest ignoriert."""
    root = bilder_stamm
    (root / "Misc").mkdir()
    (root / "Misc" / "video.mp4").write_bytes(b"0000")
    (root / "Misc" / "dok.pdf").write_bytes(b"%PDF")
    (root / "Misc" / "notiz.TXT").write_bytes(b"txt")
    # Case-Varianten gueltiger Extensions werden gefunden:
    make_jpg(root / "Misc", "grosses_K.JPG")
    make_jpg(root / "Misc", "jpeg_alt.JPEG")
    make_png(root / "Misc", "gif_imitat.GIF")
    make_png(root / "Misc", "webp_bild.WEBP")

    ergebnis = scan_images(str(root))
    misc = [p for p in ergebnis if p.startswith("Misc/")]
    assert misc == [
        "Misc/gif_imitat.GIF",
        "Misc/grosses_K.JPG",
        "Misc/jpeg_alt.JPEG",
        "Misc/webp_bild.WEBP",
    ]
    assert "Misc/video.mp4" not in ergebnis
    assert "Misc/dok.pdf" not in ergebnis
    assert "Misc/notiz.TXT" not in ergebnis


def test_scan_leerer_stamm_liefert_leere_liste():
    """Leerer (aber existierender) Stamm -> leere Liste, kein Fehler."""
    with tempfile.TemporaryDirectory() as tmp:
        assert scan_images(tmp) == []


# ------------------------------------------------------- Album-Ableitung


def test_album_ist_erste_pfad_komponente():
    """Top-Level-Verzeichnisname = Album (SPEC 3, Glossar 'Album')."""
    assert album_of("Urlaub2025/tag1/bild.jpg") == "Urlaub2025"


def test_album_root_datei_bekommt_pseudoalbum_hash_root():
    """Dateien direkt im Stamm: Pseudoalbum '#root' (entschieden, siehe media_scan-Docstring)."""
    assert album_of("bild.jpg") == "#root"


# ------------------------------------------- Seam 2+3: Ingest & Soft-Delete


def _alle_zeilen(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT path_rel, album, deleted_at FROM images ORDER BY path_rel"
    ).fetchall()


def test_ingest_legt_alle_gescannten_bilder_an(bilder_stamm):
    """Erster Ingest: jede Scan-Datei bekommt genau eine Zeile mit Album."""
    scan = scan_images(str(bilder_stamm))
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            statistik = ingest(scan, conn, root=str(bilder_stamm))
            conn.commit()
            zeilen = _alle_zeilen(conn)
            assert len(zeilen) == 4
            alben = {p: a for p, a, _ in zeilen}
            assert alben["bild.jpg"] == "#root"
            assert alben["Urlaub2025/bild.jpg"] == "Urlaub2025"
            assert statistik["added"] == 4
            assert statistik["updated"] == 0
            assert statistik["deleted_soft"] == 0
        finally:
            conn.close()


def test_ingest_ist_idempotent_keine_duplikate_keine_aenderung(bilder_stamm):
    """Zweiter identischer Ingest: keine Duplikatzeilen, Statistik alles 0."""
    scan = scan_images(str(bilder_stamm))
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan, conn, root=str(bilder_stamm))
            conn.commit()
            snapshot = _alle_zeilen(conn)

            statistik2 = ingest(scan, conn, root=str(bilder_stamm))
            conn.commit()

            assert statistik2 == {
                "added": 0, "updated": 0, "deleted_soft": 0,
                "zwillinge_konvertiert": 0,
                "zwillinge_registriert": 0,
                "zwillinge_fehler": 0,
            }
            assert _alle_zeilen(conn) == snapshot
        finally:
            conn.close()


def test_ingest_setzt_soft_delete_fuer_verschwundene_dateien(bilder_stamm):
    """Geloeschte Datei: deleted_at gesetzt, physische Datei unberuehrt (nur DB-Zustand geprueft)."""
    weg = bilder_stamm / "Urlaub2025" / "strand.png"
    scan = scan_images(str(bilder_stamm))
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan, conn, root=str(bilder_stamm))
            conn.commit()

            weg.unlink()  # Datei physisch loeschen (nur im Temp-Dir!)
            scan2 = scan_images(str(bilder_stamm))
            statistik = ingest(scan2, conn, root=str(bilder_stamm))
            conn.commit()

            assert statistik["deleted_soft"] == 1
            zeile = conn.execute(
                "SELECT deleted_at FROM images WHERE path_rel = ?",
                ("Urlaub2025/strand.png",),
            ).fetchone()
            assert zeile[0] is not None

            # Ubrige Bilder unveraendert aktiv:
            aktive = conn.execute(
                "SELECT path_rel FROM images WHERE deleted_at IS NULL ORDER BY path_rel"
            ).fetchall()
            assert aktive == [
                ("Familie/bild.png",),
                ("Urlaub2025/bild.jpg",),
                ("bild.jpg",),
            ]
        finally:
            conn.close()


def test_ingest_belebt_wieder_auftauchende_datei_erneut(bilder_stamm):
    """Wieder auftauchende Datei wird reaktiviert (deleted_at zurueckgesetzt)."""
    weg = bilder_stamm / "Urlaub2025" / "strand.png"
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()
            weg.unlink()
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()
            weg.write_bytes(JPG_BYTES)
            statistik = ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()

            assert statistik["deleted_soft"] == 0
            zeile = conn.execute(
                "SELECT deleted_at FROM images WHERE path_rel = ?",
                ("Urlaub2025/strand.png",),
            ).fetchone()
            assert zeile[0] is None
        finally:
            conn.close()


# --------------------------------------- Befund 2026-12-09: Dubletten im Scan


def test_ingest_vertraegt_dubletten_im_scanergebnis(bilder_stamm):
    """Dublette im SCAN-ERGEBNIS darf den Ingest nicht in die Luft jagen.

    Beobachtet 2026-12-09 (VPS-Neustart, Uebergangsfenster des
    LUKS-Remounts): der Scanner lieferte denselben Pfad zweimal und der
    zweite INSERT krachte auf UNIQUE(images.path_rel) ->
    sqlite3.IntegrityError -> 500 am Rescan-Endpunkt. Defensive
    Abwehr am EINEN Kern (ingest), weil alle Rescan-Herkuenfte
    (serve/watcher/cli) durch ihn laufen.
    """
    scan = scan_images(str(bilder_stamm))
    scan_mit_dublette = scan + ["Urlaub2025/bild.jpg"]

    conn = sqlite3.connect(":memory:")
    try:
        statistik = ingest(scan_mit_dublette, conn, root=str(bilder_stamm))

        # Je Pfad GENAU EINE Zeile; die Dublette wird nicht doppelt gezählt:
        assert statistik["added"] == len(scan)
        zeilen = conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        assert zeilen == len(scan)
    finally:
        conn.close()
