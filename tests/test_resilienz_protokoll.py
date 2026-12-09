"""Befund 2026-12-09: ice.resilienz erreichte journald nie (Punkt-Fix).

Der Dauerstand (systemd-User-Unit) liest nur stderr — aber der Logger
``ice.resilienz`` (RESCAN_STATISTIK, MEDINSTAMM_FEHLT,
DATEI_FEHLT_SOFTDELETE) hatte keinen Handler: INFO-Zeilen fielen unter
Pythons lastResort (Level WARNING) still weg, die Observability-Verträge
aus ADR-0011/0012 waren damit im Betrieb halbfunktionsfähig.

Fix: ``rueste_resilienz_protokoll_auf()`` hängt in der Lifespan EINEN
stderr-Handler an (idempotent, propagate=False), sodass jede Zeile mit
uvicorn's stdout/stderr in journald landet.
"""

import io
import logging
from pathlib import Path
from typing import cast

from app.medienstamm import (
    RESCAN_LOGGER,
    _ResilienzStreamHandler,
    rueste_resilienz_protokoll_auf,
)


def test_resilienz_logger_traegt_eigenen_handler_mit_info_stufe():
    """Nach dem Anrichten: Handler vorhanden, Level liet INFO durch."""
    rueste_resilienz_protokoll_auf()

    assert RESCAN_LOGGER.handlers, "kein Handler -> journald bleibt blind"
    assert RESCAN_LOGGER.level <= logging.INFO


def test_anrichten_ist_idempotent_kein_doppelter_handler():
    """Wiederholtes Anrichten (z. B. mehrere Lifespans in Tests) darf den
    Record nicht doppelt ausspielen — bezogen auf UNSEREN Handler;
    fremde Capture-Handler (pytest etc.) daneben sind uninteressant."""
    rueste_resilienz_protokoll_auf()
    stand = len([h for h in RESCAN_LOGGER.handlers
                 if isinstance(h, _ResilienzStreamHandler)])
    rueste_resilienz_protokoll_auf()
    eigener_handler = [h for h in RESCAN_LOGGER.handlers
                       if isinstance(h, _ResilienzStreamHandler)]

    assert len(eigener_handler) == stand == 1


def test_rescan_statistik_zeiile_erreicht_den_stream():
    """Behavioral Proof: eine RESCAN_STATISTIK-Zeile auf INFO kommt an
    (Handler-Stream temporaer gegen einen Puffer getauscht)."""
    rueste_resilienz_protokoll_auf()
    handler = cast(logging.StreamHandler, RESCAN_LOGGER.handlers[0])

    urspruenglich = handler.stream
    puffer = io.StringIO()
    handler.stream = puffer
    try:
        RESCAN_LOGGER.info(
            "RESCAN_STATISTIK Serve fertig: added=1 updated=0"
            " deleted_soft=0 Medienpfad=/probe"
        )
        handler.flush()
    finally:
        handler.stream = urspruenglich

    ausgabe = puffer.getvalue()
    assert "RESCAN_STATISTIK" in ausgabe
    assert "ice.resilienz" in ausgabe


def test_main_lifespan_riecht_protokoll_hoch():
    """Seam: die Lifespan in app/main.py ruft das Anrichten VOR dem
    Watcher-Start — sonst bleibt der Live-Betrieb weiter stumm."""
    main_quelle = Path(__file__).resolve().parents[1] / "app" / "main.py"
    text = main_quelle.read_text(encoding="utf-8")

    assert "rueste_resilienz_protokoll_auf" in text
    # Reihenfolge: Anrichten vor medien_watcher.start()
    assert text.index("rueste_resilienz_protokoll_auf") < text.index(
        "medien_watcher.start()"
    )
