"""Test-Hilfsfunktionen fuer Bildindex-Tests (TB-4, ADR-0004/0006).

Echte Temp-Verzeichnisse und echte kleine Bilddateien (JPEG-Magic-Bytes
reichen) – kein Mocking von Dateisystem oder SQLite.

TB-7b (#37): zusaetzlich ECHTE, DEKODIERBARE 1x1-Bilder als Base64 —
exiftool verweigert lesend/schreibend an Magic-Bytes-Stummeln
("Corrupted JPEG image"); fuer den Aufnahme-Ingest sind valide
kleinste JPEG/PNG noetig (JPEG traegt nach Setzen des Datums EXIF,
PNG bleibt der legitime NULL-Fall).
"""

import base64
import shutil
import subprocess
from pathlib import Path

#: Valide 1x1-JPEG (ohne EXIF) — exiftool beachtet sie voll.
JPEG_ECHT_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgK"
    "CgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/wAALCAABAAEBAREA/8QAFAAB"
    "AAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q=="
)

#: Valide 1x1-PNG (kein DateTimeOriginal) — der NULL-Fall.
PNG_ECHT_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABAQAAAAA3bvkkAAAAIGNIUk0AAHomAACAhAAA+gAA"
    "AIDoAAB1MAAA6mAAADqYAAAXcJy6UTwAAAACYktHRAAB3YoTpAAAAAd0SU1FB+oMCAwPM0od"
    "0xcAAAAldEVYdGRhdGU6Y3JlYXRlADIwMjYtMTItMDhUMTI6MTU6NTErMDA6MDAoztvjAAAA"
    "JXRFWHRkYXRlOm1vZGlmeQAyMDI2LTEyLTA4VDEyOjE1OjUxKzAwOjAwWZNjXwAAACh0RVh0"
    "ZGF0ZTp0aW1lc3RhbXAAMjAyNi0xMi0wOFQxMjoxNTo1MSswMDowMA6GQoAAAAAKSURBVAjX"
    "Y2gAAACCAIHdQ2r0AAAAAElFTkSuQmCC"
)


def exiftool_vorhanden() -> bool:
    """Ist exiftool installiert? (Skip-Gate fuer Ingest-Readout-Tests.)"""
    return shutil.which("exiftool") is not None


def make_jpeg_echt(directory: Path, filename: str = "foto.jpg") -> Path:
    """Legt eine echte (dekodierbare) Mini-JPEG-Datei an."""
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(JPEG_ECHT_B64))
    return path


def make_png_echt(directory: Path, filename: str = "grafik.png") -> Path:
    """Legt eine echte (dekodierbare) Mini-PNG-Datei ohne DateTimeOriginal an."""
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(PNG_ECHT_B64))
    return path


def setze_exif_datetime_original(path: Path, exif_wert: str) -> None:
    """Schreibt DateTimeOriginal per exiftool in die Datei (Test-Fixture).

    exif_notation: 'YYYY:MM:DD HH:MM:SS' (Hausnotation DATUMSFORMAT).
    """
    subprocess.run(
        [
            "exiftool", "-overwrite_original",
            f"-DateTimeOriginal={exif_wert}", str(path),
        ],
        check=True, capture_output=True, text=True,
    )

# JPEG-Header (SOI + APP0-Stueck) genuegt fuer Test-Dummies;
# der Index scannt nur Extension + Stat, keine Pixel.
JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"x" * 48


def make_jpg(directory: Path, filename: str = "bild.jpg") -> Path:
    """Legt eine kleine Dummy-JPEG-Datei an und gibt ihren Pfad zurueck."""
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(JPG_BYTES)
    return path


def make_png(directory: Path, filename: str = "bild.png") -> Path:
    """Legt eine kleine Dummy-PNG-Datei an (PNG-Magic-Bytes)."""
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 48)
    return path
