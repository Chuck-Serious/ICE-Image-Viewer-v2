"""Unit-Tests exiftool-Wrapper (TB-7, ADR-0004).

Nahtstellen laut Ticket:
(1) get_orientation parst echte exiftool-Ausgabe (``-s``-Einzelzeilenformat);
    fehlt der Tag, kommt None zurueck.
(2) set_orientation validiert den Orientation-Wert VOR dem Subprocess
    (ungueltiger Wert → ValueError, exiftool wird nie gerufen).
(3) set_datetime_original schickt IMMER beide Tags (DateTimeOriginal UND
    CreateDate, ADR-0004) in EINEM Listenargument-Aufruf – exiftool-Format
    mit Doppelpunkten (YYYY:MM:dd HH:MM:SS).
(4) Non-zero-Exit → RuntimeError mit stderr-Auszug; Timeout (10 s) wird als
    subprocess.run-Argument durchgereicht.

Strategie: exiftool ist auf dieser Maschine installiert (Checked beim
Ticketstart: ``which exiftool``), daher echte Roundtrips auf Mini-JPEGs
(Pillow). Darueber hinaus deterministische Fake-subprocess-Laeufe, die die
Argumentliste abfangen – gemockt wird ausschliesslich die Subprozess-
Grenzstelle, niemals interne Logik. Ohne exiftool skippen die echten
Tests sauber mit Message (Skip-Pfad laut Ticket).
"""

import shutil
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest

from app import exif_ops
from tests.catalog_testutil import make_jpg

#: Maschinen-Check (einmal beim Modulimport, Ticketvorgabe).
EXIFTOOL_DA = shutil.which("exiftool") is not None

echtes_exiftool = pytest.mark.skipif(
    not EXIFTOOL_DA,
    reason="exiftool nicht installiert – echte Roundtrips geskippt (Skip-Pfad TB-7)",
)


def fake_subprocess(monkeypatch, *, stdout="", rc=0, stderr=""):
    """Ersetzt subprocess.run NUR innerhalb von app.exif_ops.

    Gebraucht wird die Liste aller (argv, kwargs)-Paare in Aufrufreihenfolge.
    """
    aufrufe: list = []

    def lauf(argv, **kwargs):
        aufrufe.append((list(argv), kwargs))
        return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)

    startseite = SimpleNamespace(run=lauf)
    monkeypatch.setattr(exif_ops, "subprocess", startseite)
    return aufrufe


# ------------------------------------------------------- (1) Parsing

def test_parse_orientation_liest_exiftool_s_einzelzeile():
    """Echte -s-Ausgabe ('Orientation   : Rotate 90 CW') wird zum nackten Wert."""
    ausg = "Orientation                     : Rotate 90 CW\n    1 image files read\n"
    assert exif_ops._parse_orientation_stdout(ausg) == "Rotate 90 CW"


def test_parse_orientation_alle_vier_legitimen_werte():
    """Die vier gueltigen exiftool-Orientation-Werte kommen unverziert heraus."""
    for wert in exif_ops.ORIENTATIONS:
        ausg = f"Orientation                     : {wert}\n"
        assert exif_ops._parse_orientation_stdout(ausg) == wert


def test_parse_orientation_ohne_treffer_liefert_none():
    """Leere Ausgabe (exiftool fand keinen Tag) → None, keine Exception."""
    assert exif_ops._parse_orientation_stdout("") is None
    assert exif_ops._parse_orientation_stdout("    0 image files read\n") is None


# ------------------------------------- (2) Validierung vor dem Subprocess

def test_set_orientation_validiert_wert_vor_subprocess(tmp_path, monkeypatch):
    """Unbekannter Orientation-Wert → ValueError, OHNE dass exiftool startet."""
    aufrufe = fake_subprocess(monkeypatch)
    bild = make_jpg(tmp_path)
    with pytest.raises(ValueError):
        exif_ops.set_orientation(bild, "Spin 37 CCW")
    assert aufrufe == []


# --------------------------------------------- Argumentliste/Timeout/Format

def test_set_orientation_ruft_exiftool_als_argumentliste(tmp_path, monkeypatch):
    """Gueltiger Wert → EIN Aufruf, Listenausgaben, -overwrite_original, Timeout 10 s."""
    aufrufe = fake_subprocess(monkeypatch)
    bild = make_jpg(tmp_path)

    exif_ops.set_orientation(bild, "Rotate 180")

    assert len(aufrufe) == 1
    argv, kwargs = aufrufe[0]
    assert isinstance(argv, list)  # Liste statt Shell-String (Ticketvorgabe)
    assert argv == [
        "exiftool",
        "-overwrite_original",
        "-Orientation=Rotate 180",
        str(bild),
    ]
    assert kwargs["timeout"] == exif_ops.EXIFTOOL_TIMEOUT_S == 10


def test_set_datetime_original_schickt_beide_tags_in_einem_aufruf(tmp_path, monkeypatch):
    """DateTimeOriginal UND CreateDate wandern gemeinsam, mit Doppelpunkt-Datum."""
    aufrufe = fake_subprocess(monkeypatch)
    bild = make_jpg(tmp_path)
    moment = datetime(2024, 3, 5, 12, 34, 56)

    exif_ops.set_datetime_original(bild, moment)

    assert len(aufrufe) == 1
    argv, kwargs = aufrufe[0]
    assert isinstance(argv, list)
    # Beide Tags, konsistent derselbe Wert, exiftool-Kolonnotation (ADR-0004):
    assert "-DateTimeOriginal=2024:03:05 12:34:56" in argv
    assert "-CreateDate=2024:03:05 12:34:56" in argv
    assert "-overwrite_original" in argv
    assert argv[-1] == str(bild)
    assert kwargs["timeout"] == 10


# ----------------------------------------------- Fehlerbehandlung (rc != 0)

def test_nicht_null_exit_wirft_runtimeerror_mit_stderr_auszug(tmp_path, monkeypatch):
    """Non-zero-Exit → RuntimeError; die stderr-Nachricht ist im Text lesbar."""
    fake_subprocess(monkeypatch, rc=1, stderr="Error: Corrupted JPEG image - x.jpg")
    bild = make_jpg(tmp_path)

    with pytest.raises(RuntimeError, match="Corrupted JPEG image"):
        exif_ops.set_orientation(bild, "Rotate 90 CW")


@echtes_exiftool
def test_echt_kaputte_datei_liefert_runtimeerror_mit_stderr(tmp_path):
    """Auch live: Korruptes JPEG-Dummy → rc 1 → RuntimeError mit 'Corrupted'."""
    bild = tmp_path / "kaputt.jpg"
    bild.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"x" * 48)
    with pytest.raises(RuntimeError, match="[Cc]orrupted"):
        exif_ops.set_orientation(bild, "Rotate 90 CW")


# ------------------------------------------- echte Roundtrips (Skip-Pfad)

@echtes_exiftool
def test_echter_roundtrip_orientation(tmp_path):
    """Setzen + Lesen gegen ein echtes Mini-JPEG (Pillow): 270 CW kommt zurueck."""
    pytest.importorskip("PIL", reason="Pillow fehlt – Live-Mini-JPEG nicht erzeugbar")
    bild = tmp_path / "mini.jpg"
    from PIL import Image

    Image.new("RGB", (8, 8), (10, 200, 30)).save(bild)

    exif_ops.set_orientation(bild, "Rotate 270 CW")
    assert exif_ops.get_orientation(bild) == "Rotate 270 CW"


@echtes_exiftool
def test_echtes_bild_ohne_orientation_liefert_none(tmp_path):
    """Frisches Pillow-JPEG hat keinen Orientation-Tag → None."""
    pytest.importorskip("PIL", reason="Pillow fehlt – Live-Mini-JPEG nicht erzeugbar")
    from PIL import Image

    bild = tmp_path / "nackt.jpg"
    Image.new("RGB", (4, 4), (0, 0, 0)).save(bild)
    assert exif_ops.get_orientation(bild) is None


@echtes_exiftool
def test_echter_roundtrip_beide_datumstags(tmp_path):
    """Live: Beide Tags stehen danach identisch in der Datei (ADR-0004)."""
    pytest.importorskip("PIL", reason="Pillow fehlt – Live-Mini-JPEG nicht erzeugbar")
    from PIL import Image

    bild = tmp_path / "datiert.jpg"
    Image.new("RGB", (6, 6), (255, 255, 0)).save(bild)
    exif_ops.set_datetime_original(bild, datetime(2021, 12, 24, 18, 0, 1))

    tags = {}
    # Grenzstellen-Readout direkt via subprocess.run: der frühere Aufruf
    # exif_ops._run (...) stürzte mit dem TB-23d-Merge (Wrapper-Umbau) auf
    # AttributeError — der Test liest das Datum ECHT aus der Datei, die
    # Argumentlisten-Grenzstelle ist oben bereits abgedeckt.
    roundtrip = subprocess.run(
        ["exiftool", "-s", "-DateTimeOriginal", "-CreateDate", str(bild)],
        capture_output=True, text=True, timeout=20,
    )
    for zeile in roundtrip.stdout.splitlines():
        schluessel, _, wert = zeile.partition(":")
        tags[schluessel.strip()] = wert.strip()
    assert tags["DateTimeOriginal"] == "2021:12:24 18:00:01"
    assert tags["CreateDate"] == "2021:12:24 18:00:01"


@echtes_exiftool
def test_get_orientation_parsen_live_am_convenience_aufruf(tmp_path):
    """get_orientation-Gesamtweg: Aufruf, Parsen, Rueckgabe (Naht 1 live)."""
    pytest.importorskip("PIL", reason="Pillow fehlt – Live-Mini-JPEG nicht erzeugbar")
    from PIL import Image

    bild = tmp_path / "live.jpg"
    Image.new("RGB", (5, 5), (1, 2, 3)).save(bild)
    exif_ops.set_orientation(bild, "Rotate 90 CW")
    assert exif_ops.get_orientation(bild) == "Rotate 90 CW"
