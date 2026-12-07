"""Guarded-Rescan-Kern: DIE eine Mutationsstelle fuer Scan+Ingest
(Remediation 2026-12-07, ADR-0012).

Bisher waren isdir-Guard + ``scan_images``+``ingest``+commit +
Statistik-Log dreifach dupliziert (``routes_catalog.rescan`` /
``rescan_cli.naechtlicher_rescan`` / ``medien_watcher._rescan_einmal``),
und die MEDINSTAMM_FEHLT-Warnung stand zusaetzlich zweimal im
medien_watcher-Modul. Dieser Kern fasst das an GENAU EINER Stelle
zusammen; alle drei Aufrufer reichen ihre Identitaet ueber ``herkunft``
herein (Platzhalter-getriebener Warn-/Statistik-Text statt Dreifachkopie):

- ``"serve"``   → /api/admin/rescan-Endpunkt (routes_catalog)
- ``"watcher"`` → Medien-Watcher (medien_watcher._rescan_einmal)
- ``"cli"``     → naechtlicher Rescan (rescan_cli, TB-14/ADR-0011)

Bindende Skip-Regel (unveraendert, cf. 988625b / ADR-0010 / ADR-0011):
Ist der Medienstamm kein Verzeichnis (LUKS unmontiert), findet KEIN
Rescan statt — rueckgabe None, eine journalctl-freundliche
MEDINSTAMM_FEHLT-WARNING, insbesondere KEIN Massen-Soft-Delete des
Gesamtbestands (der KV-Ingest stuft sonst alles fehlende weich
geloescht). Die isdir-Pruefung laeuft VOR jeder Aktion.
"""

import logging
import os
from typing import NamedTuple

from app.catalog import ensure_schema, ingest
from app.db import open_database
from app.media_scan import scan_images

#: Resilienz-Logger wie in app/routes_catalog.py / app/medien_watcher.py
#: (journalctl-freundlich, Grossbuchstaben-Keywords MEDINSTAMM_FEHLT /
#: RESCAN_STATISTIK).
RESCAN_LOGGER = logging.getLogger("ice.resilienz")

#: Gueltige Herkunfts-Identitaeten des Kerns (fuer Contract-Checks).
MEDINSTAMM_HERKUENSTE = frozenset({"serve", "watcher", "cli"})


class Medienziele(NamedTuple):
    """Wo der Rescan wirkt: Medienstamm + Katalog-DB als EIN Wert.

    Loest den Data Clump '(media_path, db_path)' auf: Watcher-Konstruktor,
    CLI-Argumente und dieser Kern reichen das PAAR als benannten Typ
    (feldadressierbar, immutable, konstruierbar aus Settings/CLI-Args).
    """

    media_path: str
    db_path: str


def _medienstamm_fehlt_warnung(herkunft: str, media_path: str) -> None:
    """MEDINSTAMM_FEHLT-WARNING je Herkunft (ein Format, eine Stelle).

    Texte bewusst 1:1 wie bisher (Konsumeur greppen darauf):
    - serve:   Nutzer=serve … (Rescan-Skip, kein Scan, kein Soft-Delete)
    - watcher: Nutzer=watcher … (Rescan-Skip, kein Scan, kein Soft-Delete)
    - cli:     … RESKIP … mit LUKS-Hinweis, exit=0 (ADR-0011)
    """
    if herkunft == "cli":
        RESCAN_LOGGER.warning(
            "MEDINSTAMM_FEHLT RESKIP Nacht-Rescan abgekürzt:"
            " Medienpfad=%s ist kein Verzeichnis"
            " (LUKS unmontiert?) – keine DB-Mutation, exit=0",
            media_path,
        )
    else:
        RESCAN_LOGGER.warning(
            "MEDINSTAMM_FEHLT Nutzer=%s Album='-' Medienpfad=%s"
            " (Rescan-Skip, kein Scan, kein Soft-Delete)",
            herkunft,
            media_path,
        )


#: Kontextlabel der Statistik-Zeile je Herkunft (RESCAN_STATISTIK-Format
#: mit Keyword-Paaren bleibt unverändert, journalctl-greppbar).
_KONTEXT_LABEL = {
    "serve": "Serve-Rescan",
    "watcher": "Watcher-Rescan",
    "cli": "Nacht-Rescan",
}


def guarded_rescan(ziele: Medienziele, herkunft: str) -> dict[str, int] | None:
    """Bindender isdir-Guard + BESTEHENDER Scan/Ingest-Fluss + Commit +
    RESCAN_STATISTIK-Log — der alleinige Mutationspfad (ADR-0012).

    - Fehlt der Medienstamm: Warnung MEDINSTAMM_FEHLT (mit ``herkunft``-
      Platzhalter) und Rueckgabe ``None`` — kein Scan, kein Soft-Delete,
      keine Transaktion (Nie Soft-Deletes bei fehlendem Stamm, bindend).
    - Sonst: ``scan_images`` + idempotentes ``ingest`` + commit (die
      BESTEHENDE Logik, hier NICHT dupliziert) und die Statistik als
      INFO-Zeile ``RESCAN_STATISTIK <Kontext> fertig: added=… updated=…
      deleted_soft=… Medienpfad=…`` auf Logger ``ice.resilienz``.
    """
    if herkunft not in MEDINSTAMM_HERKUENSTE:
        raise ValueError(f"Unbekannter herkunft-Wert: {herkunft!r}")

    if not os.path.isdir(ziele.media_path):
        _medienstamm_fehlt_warnung(herkunft, ziele.media_path)
        return None

    conn = open_database(ziele.db_path)
    try:
        ensure_schema(conn)
        gescannt = scan_images(ziele.media_path)
        statistik = ingest(gescannt, conn, root=ziele.media_path)
        conn.commit()
    finally:
        conn.close()

    RESCAN_LOGGER.info(
        "RESCAN_STATISTIK %s fertig: added=%d updated=%d deleted_soft=%d"
        " Medienpfad=%s",
        _KONTEXT_LABEL[herkunft],
        statistik["added"],
        statistik["updated"],
        statistik["deleted_soft"],
        ziele.media_path,
    )
    return statistik
