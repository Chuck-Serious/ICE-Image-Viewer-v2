"""Prestart-Check „Media-Verzeichnis enthält Daten“ (TB-1, ADR-0006/0008).

Der Container-Entrypoint ruft dieses Gate vor uvicorn auf: Ist das
eingebundene Bildstammverzeichnis leer oder nicht lesbar, startet der
Container gar nicht erst – so fallen mountierende Fehler sofort auf.
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def start_gate(media_path: str) -> bool:
    """True, wenn unter `media_path` mindestens eine Datei liegt.

    Rekursive Prüfung: Auch tief verschachtelte Album-Ordner zählen;
    ein vermeintliches Rootverzeichnis mit nur lauter leeren Albern
    gilt weiterhin als „nicht gefüllt“.
    """
    root = Path(media_path)
    if not root.is_dir():
        logger.warning("Start-Gate: Medienpfad %s ist kein Verzeichnis", media_path)
        return False
    return any(p.is_file() for p in root.rglob("*"))
