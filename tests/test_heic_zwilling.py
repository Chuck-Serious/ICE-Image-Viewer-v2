"""Issue #40 (Welle 6b, Block 3): HEIC-JPG-Zwilling-Pipeline im Nachtlauf.

Bindende Grilling-Entscheidung (09.12., Ticketkommentar): kuenftige
iPhone-Imports konvertiert der Nachtlauf SELBST — pillow-heif im
Python-Prozess (KEIN heif-convert-Subprozess), Zwilling MIT DEMSELBEN
Basisnamen NEBEN dem Original (IMG_0001.heic -> IMG_0001.jpg). EXIF des
HEIC (DateTimeOriginal) wandert in den Zwilling, damit der Datums-Sync
(#41) dort weiterarbeiten kann. Bestands-Paare werden NUR registriert
(has_jpg_zwilling=1, keine Neukonvertierung — die JPG-Datei bleibt
bytegleich). Fehler werden gezaehlt und reissen den Lauf nicht ab.

Fixture-Strategie wie TB-7b (#37): ECHTE, dekodierbare Mini-HEIC per
pillow-heif gespeichert, Datum per exiftool geschrieben (echter
Readout-Kreis, kein Mocking gem. ADR-0006).
"""

import logging
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.catalog import ensure_schema, ingest
from app.exif_ops import get_datetime_original
from app.media_scan import scan_images
from tests.catalog_testutil import (
    exiftool_vorhanden,
    make_png_echt,
    setze_exif_datetime_original,
)

pytestmark = pytest.mark.skipif(
    not exiftool_vorhanden(), reason="exiftool nicht installiert"
)

EXIF_WERT = "2021:07:04 12:33:01"
ISO_ERWARTET = "2021-07-04T12:33:01"


def _make_heic_echt(
    ordner: Path,
    name: str = "IMG_0001.heic",
    exif_wert: str | None = None,
) -> Path:
    """Echte, konvertierbare Mini-HEIC per pillow-heif erzeugen (#40).

    pillow-heif SPEICHERN kann (bindendes Werkzeug laut Entscheidung);
    das Datum wird — wie im #37-Kreis — nachtraeglich per exiftool
    gesetzt, damit der Readout-Kreis echt bleibt.
    """
    from pillow_heif import register_heif_opener

    register_heif_opener()
    from PIL import Image

    pfad = ordner / name
    pfad.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (180, 40, 40)).save(pfad, format="HEIF")
    if exif_wert is not None:
        setze_exif_datetime_original(pfad, exif_wert)
    return pfad


@pytest.fixture()
def heic_stamm():
    """Stamm mit EINEM nackten HEIC (iPhone-Import-Analogie, mit EXIF)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_heic_echt(root / "Urlaub", "IMG_0001.heic", EXIF_WERT)
        yield root


def _verbindung(tmp: str) -> sqlite3.Connection:
    return sqlite3.connect(str(Path(tmp) / "test.sqlite3"))


# ---------------------------------------------------------------- Migration


def test_migration_ruestet_has_jpg_zwilling_bestehende_db_nach(tmp_path):
    """ALTER-Block im #37-Muster: alte DB ohne has_jpg_zwilling wird
    datenerhaltend nachgeruestet (DEFAULT 0), Bestand unversehrt,
    idempotent (zweiter Lauf erzeugt keine Duplikatspalte)."""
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
                aufgenommen  TEXT,
                scanned_at  TEXT,
                deleted_at  TEXT
            );
            INSERT INTO images (path_rel, album, aufgenommen)
                VALUES ('alt/alt.jpg', 'alt', '2020-01-02T03:04:05');
            """
        )
        conn.commit()

        ensure_schema(conn)
        conn.commit()
        spalten = {z[1] for z in conn.execute("PRAGMA table_info(images)")}
        assert "has_jpg_zwilling" in spalten
        # Bestand unversehrt, alter Wert konserviert, Flag neutral 0:
        zeile = conn.execute(
            "SELECT path_rel, aufgenommen, has_jpg_zwilling FROM images"
        ).fetchone()
        assert zeile == ("alt/alt.jpg", "2020-01-02T03:04:05", 0)

        ensure_schema(conn)  # zweiter Lauf: idempotent
        conn.commit()
        namen = [
            z[1] for z in conn.execute("PRAGMA table_info(images)")
            if z[1] == "has_jpg_zwilling"
        ]
        assert namen == ["has_jpg_zwilling"]
    finally:
        conn.close()


def test_scan_findet_heic_case_insensitive(heic_stamm):
    """Scanner erkennt .heic/.heif unabhängig von Groß-/Kleinschreibung —
    ohne das landet ein HEIC-Import nie im Ingest (Pipeline-Voraussetzung)."""
    _make_heic_echt(heic_stamm / "Sonst", "UPPER.HEIC")
    _make_heic_echt(heic_stamm / "Sonst", "mini.heif")
    gescannt = scan_images(str(heic_stamm))
    assert "Urlaub/IMG_0001.heic" in gescannt
    assert "Sonst/UPPER.HEIC" in gescannt
    assert "Sonst/mini.heif" in gescannt


# ------------------------------------------- (i) Konvertierung im Nachtlauf


def test_heic_allein_wird_konvertiert_flag_zaehler(heic_stamm):
    """(i) HEIC ohne Zwilling: pillow-heif-Konvertierung neben dem
    Original, EXIF (DateTimeOriginal) im JPG-Zwilling, Flag gesetzt,
    Zähler zwillinge_konvertiert; registriert bleibt 0."""
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = _verbindung(db_tmp)
        try:
            statistik = ingest(
                scan_images(str(heic_stamm)), conn, root=str(heic_stamm)
            )
            conn.commit()

            assert statistik["added"] == 1
            assert statistik["zwillinge_konvertiert"] == 1
            assert statistik["zwillinge_registriert"] == 0
            assert statistik["zwillinge_fehler"] == 0

            flag = conn.execute(
                "SELECT has_jpg_zwilling FROM images WHERE path_rel = ?",
                ("Urlaub/IMG_0001.heic",),
            ).fetchone()[0]
            assert flag == 1

            zwilling = heic_stamm / "Urlaub" / "IMG_0001.jpg"
            assert zwilling.is_file(), "Zwilling fehlt neben dem Original"
            # Echter Transfer des Aufnahmedatums (#41-Koppel):
            assert get_datetime_original(str(zwilling)) == ISO_ERWARTET
        finally:
            conn.close()


def test_heic_ohne_datum_wird_trotzdem_konvertiert(heic_stamm):
    """Eltern-HEIC ohne lesbaren Datumswert (Ticket-Point b): Konvertierung
    und Flag laufen NORMAL durch — keine Endlosschleife, kein Jahr-Fehler;
    der Zwilling trägt dann schlicht kein DateTimeOriginal."""
    with tempfile.TemporaryDirectory() as neu:
        stamm = Path(neu) / "media"
        _make_heic_echt(stamm / "Urlaub", "IMG_0009.heic")  # ohne EXIF
        conn = _verbindung(neu)
        try:
            statistik = ingest(
                scan_images(str(stamm)), conn, root=str(stamm)
            )
            conn.commit()
            assert statistik["zwillinge_konvertiert"] == 1
            assert statistik["zwillinge_fehler"] == 0
            zwilling = stamm / "Urlaub" / "IMG_0009.jpg"
            assert zwilling.is_file()
            assert get_datetime_original(str(zwilling)) is None
            flag = conn.execute(
                "SELECT has_jpg_zwilling FROM images WHERE path_rel = ?",
                ("Urlaub/IMG_0009.heic",),
            ).fetchone()[0]
            assert flag == 1
        finally:
            conn.close()


# ------------------------------------ (ii) Bestands-Paare NUR registrieren


def test_bestand_paar_wird_nur_registriert_jpg_bytegleich():
    """(ii) HEIC+JPG-Zwilling bereits vorhanden (case-insensitive, .jpg und
    .jpeg): nur Flag-Registrierung — KEINE Konvertierung, JPG bytegleich,
    Zähler zwillinge_registriert."""
    with tempfile.TemporaryDirectory() as tmp:
        stamm = Path(tmp) / "media"
        _make_heic_echt(stamm / "Urlaub", "IMG_0002.heic", EXIF_WERT)
        paar_jpg = stamm / "Urlaub" / "IMG_0002.JPG"
        paar_jpg.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"x" * 48
        )
        _make_heic_echt(stamm / "Scans", "alt_0003.heif")
        paar_jpeg = stamm / "Scans" / "ALT_0003.JPEG"
        paar_jpeg.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"y" * 48
        )
        bytes_vorher = {
            str(p): p.read_bytes()
            for p in (paar_jpg, paar_jpeg)
        }

        conn = _verbindung(tmp)
        try:
            statistik = ingest(scan_images(str(stamm)), conn, root=str(stamm))
            conn.commit()

            assert statistik["zwillinge_registriert"] == 2
            assert statistik["zwillinge_konvertiert"] == 0
            assert statistik["zwillinge_fehler"] == 0

            flags = dict(conn.execute(
                "SELECT path_rel, has_jpg_zwilling FROM images"
            ))
            assert flags["Urlaub/IMG_0002.heic"] == 1
            assert flags["Scans/alt_0003.heif"] == 1
        finally:
            conn.close()

        # Bytegleich: Registrieren tastet die Bestands-JPGs NICHT an.
        for pfad, inhalt in bytes_vorher.items():
            assert Path(pfad).read_bytes() == inhalt


# ---------------------------------------- (iii) Fehler tolerieren Lauf


def test_korruptes_heic_zaehlt_fehler_lauf_geht_weiter():
    """(iii) Kaputtes HEIC: zwillinge_fehler++,KEIN Abbruch — der Rest
    des Scans wird normal ingestet, kein Schrott-Zwilling bleibt liegen."""
    with tempfile.TemporaryDirectory() as tmp:
        stamm = Path(tmp) / "media"
        kaputt = stamm / "Urlaub" / "kaputt.heic"
        kaputt.parent.mkdir(parents=True)
        kaputt.write_bytes(b"garbage-not-an-image-at-all")
        make_png_echt(stamm / "Urlaub", "gesund.png")

        conn = _verbindung(tmp)
        try:
            statistik = ingest(scan_images(str(stamm)), conn, root=str(stamm))
            conn.commit()

            assert statistik["zwillinge_fehler"] == 1
            # Der Rest des Laufs blieb unangetastet:
            assert statistik["added"] == 2
            assert statistik["zwillinge_konvertiert"] == 0
            zeilen = dict(conn.execute(
                "SELECT path_rel, has_jpg_zwilling FROM images"
            ))
            assert zeilen["Urlaub/gesund.png"] == 0
            assert zeilen["Urlaub/kaputt.heic"] == 0
        finally:
            conn.close()
        assert not (stamm / "Urlaub" / "kaputt.jpg").exists()


# ------------------------------------------------------------- Idempotenz


def test_idempotenz_zweiter_durchlauf_zaehler_auf_null(heic_stamm):
    """Zweiter Scan-Durchlauf (nun MIT Zwilling auf der Platte): 0
    konvertiert, 0 registriert, 0 Fehler — der Zwilling wandert nur als
    regulärer Katalogzutritt hinzu (added=1), danach complete Ruhe."""
    with tempfile.TemporaryDirectory() as db_tmp:
        conn = _verbindung(db_tmp)
        try:
            ingest(scan_images(str(heic_stamm)), conn, root=str(heic_stamm))
            conn.commit()

            statistik2 = ingest(
                scan_images(str(heic_stamm)), conn, root=str(heic_stamm)
            )
            conn.commit()
            assert statistik2["zwillinge_konvertiert"] == 0
            assert statistik2["zwillinge_registriert"] == 0
            assert statistik2["zwillinge_fehler"] == 0
            assert statistik2["added"] == 1  # der frische JPG-Zwilling

            statistik3 = ingest(
                scan_images(str(heic_stamm)), conn, root=str(heic_stamm)
            )
            conn.commit()
            assert statistik3 == {
                "added": 0, "updated": 0, "deleted_soft": 0,
                "zwillinge_konvertiert": 0,
                "zwillinge_registriert": 0,
                "zwillinge_fehler": 0,
            }
        finally:
            conn.close()


# ------------------------------- Review-Fix: Gate-Asymmetrie/Datums-Rueckfall


def test_konvertierung_laeuft_auch_ohne_exiftool_binary(
    heic_stamm, caplog, monkeypatch
):
    """(Review-Fix A.1) Ohne exiftool-Binary wird TROTZDEM konvertiert
    (pillow-heif ist der Konvertierer) — bewusst OHNE EXIF-Transfer,
    zwillinge_fehler bleibt 0, Degradations-Warnung auf ice.resilienz.
    Bisher lief der fehlende Binary-Fang als Konvertier-Fehler durch
    (FileNotFoundError unter except Exception) — die Pipeline war nachts
    stillgelegt, obwohl pillow-heif ohne Binary konvertieren kann."""
    original_which = shutil.which

    def _ohne_exiftool(name, *args, **kwargs):
        if name == "exiftool":
            return None
        return original_which(name, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", _ohne_exiftool)

    resilienz = logging.getLogger("ice.resilienz")
    alter_propagate = resilienz.propagate
    resilienz.propagate = True  # Defense gegen fremdes propagate=False
    try:
        with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
            with tempfile.TemporaryDirectory() as db_tmp:
                conn = _verbindung(db_tmp)
                try:
                    statistik = ingest(
                        scan_images(str(heic_stamm)),
                        conn,
                        root=str(heic_stamm),
                    )
                    conn.commit()
                finally:
                    conn.close()
    finally:
        resilienz.propagate = alter_propagate
    monkeypatch.undo()  # Roundtrip-Assertion mit echtem exiftool

    assert statistik["zwillinge_konvertiert"] == 1
    assert statistik["zwillinge_fehler"] == 0
    zwilling = heic_stamm / "Urlaub" / "IMG_0001.jpg"
    assert zwilling.is_file(), "Zwilling fehlt trotz pillow-heif"
    # Bewusste Degradation: der Zwilling traegt KEIN DateTimeOriginal
    # (der Transfer haette ohne Binary sowieso scheitern muessen):
    assert get_datetime_original(str(zwilling)) is None
    assert any(
        "ZWILLING_OHNE_EXIFTOOL" in rekord.getMessage()
        for rekord in caplog.records
    ), "Degradations-Warnung ZWILLING_OHNE_EXIFTOOL fehlt"


def test_datum_rueckfall_auf_bestandsspalte_bei_leseschock(monkeypatch):
    """(Review-Fix A.2) EXIF-Lesung scheitert (RuntimeError -> None),
    die DB-Zeile traegt aber ein Bestands-Aufnahmedatum (#37-Backfill):
    die Uebernahme faellt auf jenen DB-WERT zurueck, BEVOR der Flag
    gesetzt wird — verifiziert per exiftool-Roundtrip am Zwilling.
    Bisher blieb der Zwilling dauerhaft datumlos bei gesetztem Flag."""
    import app.catalog as katalog

    def _leseschock(pfad):
        raise RuntimeError("exiftool fehlgeschlagen (rc=1): simuliert")

    monkeypatch.setattr(katalog, "get_datetime_original", _leseschock)

    with tempfile.TemporaryDirectory() as neu:
        stamm = Path(neu) / "media"
        _make_heic_echt(stamm / "Urlaub", "IMG_0004.heic", EXIF_WERT)
        conn = _verbindung(neu)
        try:
            # Bestandszeile MIT Aufnahmedatum seeden (#37-Backfill-
            # Analogie): die frische Lesung wird (gemockt) scheitern,
            # also kann nur dieser Wert den Zwilling erreicht haben.
            katalog.ensure_schema(conn)
            conn.execute(
                "INSERT INTO images (path_rel, album, aufgenommen)"
                " VALUES (?, ?, ?)",
                ("Urlaub/IMG_0004.heic", "Urlaub", ISO_ERWARTET),
            )
            conn.commit()

            statistik = ingest(
                scan_images(str(stamm)), conn, root=str(stamm)
            )
            conn.commit()

            assert statistik["zwillinge_konvertiert"] == 1
            assert statistik["zwillinge_fehler"] == 0
            zwilling = stamm / "Urlaub" / "IMG_0004.jpg"
            assert zwilling.is_file()
            # exiftool-Roundtrip: das EXIF des Zwillings traegt den
            # DB-WERT (die frische Lesung lief per Mock None):
            assert get_datetime_original(str(zwilling)) == ISO_ERWARTET
            flag = conn.execute(
                "SELECT has_jpg_zwilling FROM images WHERE path_rel = ?",
                ("Urlaub/IMG_0004.heic",),
            ).fetchone()[0]
            assert flag == 1
        finally:
            conn.close()


# ------------------------------------------------ Rescan-Statistik-Druckleitung


def test_rescan_statistik_reicht_zwilling_zaehler_durch(heic_stamm, tmp_path):
    """Zähler kw sauber durchgereicht: RESCAN_STATISTIK-Logzeile und der
    App-nahe Cache (Nachtbericht-Konsum #41) führen zwillinge_*.

    Log-Nagel im test_resilienz_protokoll-Muster (Stream-Swap am
    EIGENEN Handler statt caplog): der Aufnutzer setzt propagate=False
    global — andere Tests dürfen die Erfassung nicht kippen."""
    from app.medienstamm import (
        Medienziele,
        RESCAN_LOGGER,
        letzte_rescan_statistik,
        rueste_resilienz_protokoll_auf,
    )
    from app.rescan_cli import naechtlicher_rescan

    rueste_resilienz_protokoll_auf()
    from app.medienstamm import _ResilienzStreamHandler

    handler = next(
        h for h in RESCAN_LOGGER.handlers
        if isinstance(h, _ResilienzStreamHandler)
    )

    import io

    puffer = io.StringIO()
    urspruenglich_stream = handler.stream
    handler.stream = puffer
    try:
        db_path = tmp_path / "viewer.sqlite3"
        gesehene_statistiken: list[dict] = []
        exit_code = naechtlicher_rescan(
            medienziele=Medienziele(
                media_path=str(heic_stamm), db_path=str(db_path)
            ),
            stat_melder=gesehene_statistiken.append,
        )
    finally:
        handler.stream = urspruenglich_stream

    assert exit_code == 0
    assert gesehene_statistiken == [{
        "added": 1, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 1,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }]

    snapshot = letzte_rescan_statistik()
    assert snapshot is not None
    assert snapshot["zwillinge_konvertiert"] == 1
    assert snapshot["zwillinge_registriert"] == 0
    assert snapshot["zwillinge_fehler"] == 0

    zeilen = [
        zeile for zeile in puffer.getvalue().splitlines()
        if "RESCAN_STATISTIK" in zeile
    ]
    assert zeilen, "RESCAN_STATISTIK-Logzeile fehlt"
    zeile = zeilen[0]
    assert "zwillinge_konvertiert=1" in zeile
    assert "zwillinge_registriert=0" in zeile
    assert "zwillinge_fehler=0" in zeile
