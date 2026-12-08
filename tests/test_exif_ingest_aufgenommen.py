"""TB-7b (#37): EXIF-Readout des Aufnahmedatums via Ingest.

Binder Entschied des Tickets (bevorzugte Variante): der Bilder-INDEX
liest DateTimeOriginal je Datei EINMAL beim Ingest via exiftool und
speichert es als Spalte ``aufgenommen`` (TEXT, ISO-8601) in ``images``;
der Katalog-API-Antwortsatz fuehrt das Feld mit. KEINE exiftool-
Processe im Streifenladeverkehr.

Fixture-Strategie: echte 1x1-JPEG/PNG (Base64, dekodierbar — exiftool
verweigert an Magic-Bytes-Stuempeln), Datum per exiftool gesetzt
(ECHTER Readout-Kreis, kein Mocking gem. ADR-0006-Konvention);
PNG ohne EXIF ist der legitime NULL-Fall.
"""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.catalog import ensure_schema, ingest
from app.exif_ops import get_datetime_original
from app.media_scan import scan_images
from tests.catalog_testutil import (
    exiftool_vorhanden,
    make_jpeg_echt,
    make_png_echt,
    setze_exif_datetime_original,
)

pytestmark = pytest.mark.skipif(
    not exiftool_vorhanden(), reason="exiftool nicht installiert"
)

EXIF_WERT = "2021:07:04 12:33:01"
ISO_ERWARTET = "2021-07-04T12:33:01"


@pytest.fixture()
def bilder_stamm():
    """Stamm mit EXIF-JPEG (Urlaub) und EXIF-loser PNG (Scans) + Rot-JPEG."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        jpg = make_jpeg_echt(root / "Urlaub")
        setze_exif_datetime_original(jpg, EXIF_WERT)
        make_png_echt(root / "Urlaub", "scan.png")
        make_jpeg_echt(root)  # ohne EXIF im Stamm
        yield root


def _aufnahme_map(conn: sqlite3.Connection) -> dict[str, str | None]:
    return {
        zeile[0]: zeile[1]
        for zeile in conn.execute("SELECT path_rel, aufgenommen FROM images")
    }


# ------------------------------------------------------------- exif_ops Read


def test_get_datetime_original_liefert_iso(tmp_path):
    """Readout: exiftool-Notation 'YYYY:MM:DD hh:mm:ss' -> ISO-8601."""
    jpg = make_jpeg_echt(tmp_path)
    setze_exif_datetime_original(jpg, EXIF_WERT)
    assert get_datetime_original(str(jpg)) == ISO_ERWARTET


def test_get_datetime_original_ohne_tag_liefert_none(tmp_path):
    """JPEG ohne DateTimeOriginal -> None (kein leiser Ersatzwert)."""
    jpg = make_jpeg_echt(tmp_path)
    assert get_datetime_original(str(jpg)) is None


# ------------------------------------------------------------ Ingest-Verdrängung


def test_ingest_traegt_aufgenommen_ein_jpeg_wert_png_null(bilder_stamm):
    """AC 1: JPEG mit EXIF -> ISO-Wert; PNG ohne EXIF -> NULL (legitim)."""
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()
            aufnahme = _aufnahme_map(conn)
            assert aufnahme["Urlaub/foto.jpg"] == ISO_ERWARTET
            # PNG ohne EXIF bleibt NULL; JPEG ohne EXIF ebenfalls NULL:
            assert aufnahme["Urlaub/scan.png"] is None
            assert aufnahme["foto.jpg"] is None
        finally:
            conn.close()


def test_ingest_fillt_null_beim_zweiten_injest_nacht_rescan(bilder_stamm):
    """Nacht-Rescan: Altbestand ohne Wert (NULL) wird beim erneuten Ingest
    aufgefuellt — der idempotente Ingest reicht fuer den Aufbau nach."""
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()
            conn.execute("UPDATE images SET aufgenommen = NULL")
            conn.commit()

            statistik2 = ingest(
                scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm)
            )
            conn.commit()

            # Struktur unveraendert (idempotent), Werte trotzdem gefuellt:
            assert statistik2["added"] == 0
            aufnahme = _aufnahme_map(conn)
            assert aufnahme["Urlaub/foto.jpg"] == ISO_ERWARTET
            assert aufnahme["Urlaub/scan.png"] is None  # kein Datum, bleibt NULL
        finally:
            conn.close()


def test_ingest_aktualisiert_aufgenommen_nach_mutierter_datei(bilder_stamm):
    """Geaenderte Datei (mtime anders, EXIF mutiert): Update liest neu."""
    jpg = bilder_stamm / "Urlaub" / "foto.jpg"
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = sqlite3.connect(str(Path(db_tmp) / "test.sqlite3"))
        try:
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()

            setze_exif_datetime_original(jpg, "2019:03:30 08:15:00")
            ingest(scan_images(str(bilder_stamm)), conn, root=str(bilder_stamm))
            conn.commit()

            aufnahme = _aufnahme_map(conn)
            assert aufnahme["Urlaub/foto.jpg"] == "2019-03-30T08:15:00"
        finally:
            conn.close()


# --------------------------------------------------------------- Migration


def test_migration_ruestet_aufgenommen_bestehende_db_nach(tmp_path):
    """ALTER-Block: alte DB ohne aufgenommen-Spalte wird datenerhaltend
    nachgeruestet; idempotent (zweiter Lauf, keine Duplikatspalte)."""
    db = tmp_path / "alt.sqlite3"
    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(
            """
            CREATE TABLE images (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                path_rel    TEXT UNIQUE NOT NULL,
                album       TEXT NOT NULL,
                mtime       REAL,
                taken_at    TEXT,
                scanned_at  TEXT,
                deleted_at  TEXT
            );
            INSERT INTO images (path_rel, album) VALUES ('alt/bild.jpg', 'alt');
            """
        )
        conn.commit()

        ensure_schema(conn)
        conn.commit()
        spalten = {zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")}
        assert "aufgenommen" in spalten
        # Bestand unversehrt:
        assert conn.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 1

        ensure_schema(conn)  # zweiter Lauf: idempotent
        conn.commit()
        namen = [
            zeile[1]
            for zeile in conn.execute("PRAGMA table_info(images)")
            if zeile[1] == "aufgenommen"
        ]
        assert namen == ["aufgenommen"]
    finally:
        conn.close()


# --------------------------------------------------------------- Katalog-API


def test_katalog_items_fuehren_aufgenommen(bilder_stamm, monkeypatch):
    """Katalog-API-Antwortsatz erweitert sich um ``aufgenommen``."""
    with tempfile.TemporaryDirectory() as alles:
        db = Path(alles) / "viewer.sqlite3"
        monkeypatch.setenv("MEDIA_PATH", str(bilder_stamm))
        monkeypatch.setenv("DB_PATH", str(db))
        from fastapi.testclient import TestClient

        from app.main import create_app

        client = TestClient(create_app())
        resp = client.post("/api/admin/rescan")
        assert resp.status_code == 200

        liste = client.get("/api/albums/Urlaub/images").json()
        items = {i["path_rel"]: i for i in liste["items"]}
        assert items["Urlaub/foto.jpg"]["aufgenommen"] == ISO_ERWARTET
        assert items["Urlaub/scan.png"]["aufgenommen"] is None

        quer = client.get("/api/images/all").json()
        quer_items = {i["path_rel"]: i for i in quer["items"]}
        assert quer_items["Urlaub/foto.jpg"]["aufgenommen"] == ISO_ERWARTET


# --------------------------------------------------- Watcher-SelfTrigger


def test_watchersammler_filtert_leseereignisse_weg():
    """TB-7b-Regression: opened/closed_no_write (Lesespuren des eigenen
    exiftool-Readouts) loesen KEINEN Scan aus — sonst Endlos-Rescan."""
    import types

    from app.medien_watcher import _EreignisSammler

    gefeuert = []
    sammler = _EreignisSammler(lambda: gefeuert.append(True))

    def _event(typ, pfad):
        return types.SimpleNamespace(
            event_type=typ, is_directory=False, src_path=pfad, dest_path=""
        )

    bild = "/media/Urlaub/foto.jpg"

    # Lesespuren des eigenen Readouts bleiben STUMM:
    sammler.on_any_event(_event("opened", bild))
    sammler.on_any_event(_event("closed_no_write", bild))
    assert gefeuert == []

    # Inhaltsrelevante Typen triggern weiter (Nullung mit alter Welt):
    sammler.on_any_event(_event("created", bild))
    sammler.on_any_event(_event("modified", bild))
    sammler.on_any_event(_event("deleted", bild))
    sammler.on_any_event(_event("moved", bild))
    assert len(gefeuert) == 4

    # Verzeichnis-/Fremd-Extension-Sieb bleibt unberuehrt:
    sammler.on_any_event(
        types.SimpleNamespace(
            event_type="created", is_directory=True, src_path=bild, dest_path=""
        )
    )
    sammler.on_any_event(
        types.SimpleNamespace(
            event_type="created", is_directory=False,
            src_path="/media/x/notiz.pdf", dest_path="",
        )
    )
    assert len(gefeuert) == 4


# --------------------------------------------------------------- FE-Anzeige


def test_viewer_js_ersetzt_platzhalter_durch_aufgenommen_minus_fall():
    """AC 2 (Quellebene): kein Platzhaltertext mehr; Wert mit '-' bei NULL."""
    quelle = Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/viewer.js"
    ).read_text(encoding="utf-8")

    # alter Platzhalter ist WEG (behavioural: Text nie mehr gerendert):
    assert "folgt mit der Lese-API" not in quelle

    # Anzeige liest das Index-Feld und kennt den Minus-Fall:
    assert "item.aufgenommen" in quelle
    anker = quelle.index('"md-datum"].textContent')
    snipplett = quelle[anker:]
    assert ': "-"' in snipplett[:300]
