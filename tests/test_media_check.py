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
