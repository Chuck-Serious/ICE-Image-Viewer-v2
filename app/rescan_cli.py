"""Nächtlicher Sicherheits-Rescan als CLI-Einstiegspunkt (TB-14, ADR-0011).

Der Lauf gleicht den SQLite-Katalog endgültig mit dem Dateisystem ab
(added/updated/deleted_soft) – ergänzend zur Selbstheilung beim Bildserve,
die nur getroffene Bilder korrigiert. Er ruft ausschließlich die
BESTEHENDE Logik auf (scan_images + ingest aus app/media_scan bzw.
app/catalog, identisch zum /api/admin/rescan-Endpunkt) und dupliziert
nichts.

Betrieb (ADR-0011):

- Direkter Funktionspfad, KEIN HTTP – der CLI-Lauf läuft nachts neben
  dem Dauerstand-Server und braucht weder ADMIN-Token noch Login-Kontext.
- SKIP-Regel (bindend): Ist MEDIA_PATH kein Verzeichnis (LUKS unmontiert),
  wird der Rescan SAUBER ABGEKÜRZT – WARNING-Logzeile mit Keyword
  ``MEDINSTAMM_FEHLT`` (+ ``RESKIP``, journalctl-freundlich, Logger
  ``ice.resilienz`` wie die Serve-Resilienz), Exit-Code 0 (bewusst NICHT
  failed, damit der systemd-Timer keinen Fehlerstaub produziert) und NIE
  Soft-Deletes in diesem Fall (sonst stuft der Lauf den gesamten Bestand
  als gelöscht ab – siehe isdir-Guard-Konvention in routes_catalog).
- Env-Kompatibilität zum Dauerstand: MEDIA_PATH/DB_PATH kommen über
  ``load_config()`` aus der Umgebung, exakt wie beim Dauerstand-Service.

Aufruf::

    python -m app.rescan_cli                       # env-basiert
    python -m app.rescan_cli --media-path … --db-path …   # Override
"""

import argparse
import logging
import os
import sys

from app.catalog import ensure_schema, ingest
from app.config import load_config
from app.db import open_database
from app.media_scan import scan_images

#: Logger wie die Serve-Resilienz (journalctl --user -u … | grep MEDINSTAMM).
LOGGER = logging.getLogger("ice.resilienz")


class _DynamicStderrHandler(logging.StreamHandler):
    """StreamHandler, der sys.stderr LAZY bei jedem Emit auflöst.

    Notwendig, damit der (prozeseweit einmalige) Handler nicht den
    sys.stderr des ersten Aufrufs einfriert – pytest-Parameter wie
    capsys tauschen sys.stderr zwischen Tests aus.
    """

    def __init__(self) -> None:
        super().__init__()

    @property
    def stream(self):  # noqa: D401 – Logging-Protokoll
        return sys.stderr

    @stream.setter
    def stream(self, value) -> None:
        # Zuweisung aus StreamHandler.__init__ bewusst ignorieren.
        del value


#: Exit-Code "alles gut" – auch im SKIP-Fall (ADR-0011: bewusst NICHT
#: failed, damit der Timer keinen Fehlerstaub produziert).
EXIT_OK = 0


def naechtlicher_rescan(
    *,
    media_path: str,
    db_path: str,
    stat_melder=None,
) -> int:
    """Ein kompletter Rescan-Lauf. Rückgabe: Prozess-Exit-Code (immer 0).

    ``stat_melder`` (optional, Tests): wird bei erfolgreichem Ingest mit
    der Statistik-Dict ({added, updated, deleted_soft}) aufgerufen.
    """
    LOGGER.setLevel(logging.INFO)
    # Handler-Setup idempotent halten: unter systemd/journal reicht der
    # StreamHandler, damit 'journalctl --user -u ice-viewer-rescan' alles sieht.
    if not LOGGER.handlers:
        handler = _DynamicStderrHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)

    if not os.path.isdir(media_path):
        # SKIP-Regel (bindend, ADR-0011): sauber abkürzen, kein Crash, kein
        # Massenlauf, KEINE Soft-Deletes (Zeilen bleiben unangetastet).
        LOGGER.warning(
            "MEDINSTAMM_FEHLT RESKIP Nacht-Rescan abgekürzt:"
            " Medienpfad=%s ist kein Verzeichnis"
            " (LUKS unmontiert?) – keine DB-Mutation, exit=0",
            media_path,
        )
        return EXIT_OK

    conn = open_database(db_path)
    try:
        ensure_schema(conn)
        scan = scan_images(media_path)
        statistik = ingest(scan, conn, root=media_path)
        conn.commit()
        LOGGER.info(
            "RESCAN_STATISTIK Nacht-Rescan fertig:"
            " added=%d updated=%d deleted_soft=%d Medienpfad=%s",
            statistik["added"],
            statistik["updated"],
            statistik["deleted_soft"],
            media_path,
        )
        if stat_melder is not None:
            stat_melder(statistik)
    finally:
        conn.close()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """CLI-Einstieg: Env-Werte (load_config) mit optionalen Overrides."""
    parser = argparse.ArgumentParser(
        prog="app.rescan_cli",
        description=(
            "Nächtlicher Sicherheits-Rescan: SQLite-Katalog gegen"
            " den Dateistamm abgleichen (TB-14, ADR-0011)."
        ),
    )
    parser.add_argument(
        "--media-path", default=None,
        help="Override für ENV MEDIA_PATH (Bildstammverzeichnis)")
    parser.add_argument(
        "--db-path", default=None,
        help="Override für ENV DB_PATH (SQLite-Datei)")
    args = parser.parse_args(argv)

    settings = load_config()
    return naechtlicher_rescan(
        media_path=args.media_path or settings.media_path,
        db_path=args.db_path or settings.db_path,
    )


if __name__ == "__main__":
    sys.exit(main())
