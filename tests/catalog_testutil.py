"""Test-Hilfsfunktionen fuer Bildindex-Tests (TB-4, ADR-0004/0006).

Echte Temp-Verzeichnisse und echte kleine Bilddateien (JPEG-Magic-Bytes
reichen) – kein Mocking von Dateisystem oder SQLite.
"""

from pathlib import Path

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
