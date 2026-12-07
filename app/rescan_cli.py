"""Nächtlicher Sicherheits-Rescan als CLI-Einstiegspunkt (TB-14, ADR-0011).

Der Lauf gleicht den SQLite-Katalog endgültig mit dem Dateisystem ab
(added/updated/deleted_soft) – ergänzend zur Selbstheilung beim Bildserve,
die nur getroffene Bilder korrigiert. Die gesamt Mutations-/Skip-Logik
liegt im guarded_rescan-Kern (app.medienstamm, ADR-0012) — identisch zum
/api/admin/rescan-Endpunkt und zum Medien-Watcher; hier wird nur der
CLI-Mantel (Logging, Env, Exit-Code) darum gelegt.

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
import sys

from app.config import load_config
from app.medienstamm import Medienziele, guarded_rescan

#: Logger wie die Serve-Resilienz (journalctl --user -u … | grep MEDINSTAMM).
LOGGER = logging.getLogger("ice.resilienz")


#: Exit-Code "alles gut" – auch im SKIP-Fall (ADR-0011: bewusst NICHT
#: failed, damit der Timer keinen Fehlerstaub produziert).
EXIT_OK = 0


def naechtlicher_rescan(
    *,
    medienziele: Medienziele,
    stat_melder=None,
) -> int:
    """Ein kompletter Rescan-Lauf. Rückgabe: Prozess-Exit-Code (immer 0).

    Sämtliche Mutations-/Skip-/Statistik-Logik liegt im guarded_rescan-
    Kern (app.medienstamm, ADR-0012): fehlt der Medienstamm, liefert
    der Kern None samt RESKIP-Warnung (MEDINSTAMM_FEHLT … LUKS …) und
    MUTET NICHTS — dieser Wrapper münzt das nur auf den Exit-Code.
    ``stat_melder`` (optional, Tests): wird bei erfolgreichem Ingest
    mit der Statistik ({added, updated, deleted_soft}) aufgerufen.
    """
    LOGGER.setLevel(logging.INFO)
    # Normale Logging-Konfiguration (Remediation: der Dynamic-stderr-
    # Trick diente nur pytest-capsys): StreamHandler auf stderr reicht,
    # damit 'journalctl --user -u ice-viewer-rescan' alles sieht.
    if not LOGGER.handlers:
        handler = logging.StreamHandler()  # sys.stderr
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)

    statistik = guarded_rescan(medienziele, "cli")
    if statistik is None:
        # SKIP (bindend, ADR-0011): sauber abkürzen, Exit 0, keine
        # DB-Mutation – die Warnung kam bereits vom Kern.
        return EXIT_OK
    if stat_melder is not None:
        stat_melder(statistik)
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
        medienziele=Medienziele(
            media_path=args.media_path or settings.media_path,
            db_path=args.db_path or settings.db_path,
        ),
    )


if __name__ == "__main__":
    sys.exit(main())
