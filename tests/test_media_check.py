"""Start-Gate-Tests: Prestart-Check „Media-Verzeichnis enthält Daten“ (ADR-0008)."""

import tempfile
from pathlib import Path

from app.media_check import start_gate


def test_gefuellt_verzeichnis_gibt_true():
    """Verzeichnis mit mind. einer Bilddatei lässt den Start zu."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "album1").mkdir()
        (Path(tmp) / "album1" / "bild.jpg").write_bytes(b"\xff\xd8 jpeg-demo")
        assert start_gate(tmp) is True


def test_leeres_verzeichnis_gibt_false():
    """Leeres Verzeichnis blockiert den Start (Mount-Reihenfolgenproblematik!)."""
    with tempfile.TemporaryDirectory() as tmp:
        assert start_gate(tmp) is False


def test_fehlendes_verzeichnis_gibt_false():
    """Nicht vorhandener Pfad blockiert den Start."""
    assert start_gate("/nicht/vorhanden/pfad") is False
