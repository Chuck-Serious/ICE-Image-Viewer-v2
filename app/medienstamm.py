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
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from app.catalog import ensure_schema, ingest
from app.db import open_database
from app.media_scan import scan_images

#: Resilienz-Logger wie in app/routes_catalog.py / app/medien_watcher.py
#: (journalctl-freundlich, Grossbuchstaben-Keywords MEDINSTAMM_FEHLT /
#: RESCAN_STATISTIK).
RESCAN_LOGGER = logging.getLogger("ice.resilienz")

_PROTOKOLL_HANDLER: logging.Handler | None = None


class _ResilienzStreamHandler(logging.StreamHandler):
    """StreamHandler mit Marke: eindeutige Identifikation unseres Handlers
    für die Idempotenzgarantie (fremde Handler, etwa pytest-Capture, dürfen
    daneben existieren, ohne unsere Idempotenz zu verfälschen)."""


def rueste_resilienz_protokoll_auf() -> None:
    """Haengt EINEN stderr-Handler an ice.resilienz (idempotent).

    Befund 2026-12-09: Unter dem Dauerstand (systemd-User-Unit, uvicorn)
    hatte der Logger keinen Handler — Pythons lastResort gaukelt zwar
    WARNING-Durchlass vor, INFO-Zeilen (RESCAN_STATISTIK) fielen aber
    still unter den Tisch und die Observability-Vertraege aus
    ADR-0011/0012 waren im Betrieb halbfunktionsfaehig. Der Handler
    schreibt auf stderr (landet dort wie uvicorns eigene Loggers in
    journald); ``propagate=False`` verhindert Doppelausspielungen, falls
    jemand (z. B. ein Test) an root logger dreht.
    """
    global _PROTOKOLL_HANDLER
    if _PROTOKOLL_HANDLER is None:
        import sys

        handler = _ResilienzStreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(levelname)s %(name)s %(message)s"))
        _PROTOKOLL_HANDLER = handler
    if _PROTOKOLL_HANDLER not in RESCAN_LOGGER.handlers:
        RESCAN_LOGGER.addHandler(_PROTOKOLL_HANDLER)
    RESCAN_LOGGER.setLevel(logging.INFO)
    RESCAN_LOGGER.propagate = False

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
        merke_scan_menge(gescannt)
        statistik = ingest(gescannt, conn, root=ziele.media_path)
        conn.commit()
        # Spec-6c/T7 S6b Schreiber A: JE Scanlauf journalisiert die
        # SUMMEN (added/updated/deleted_soft) — bewusst KEINE Pfadlisten
        # und KEINE Verschiebungs-Erkennung (User-Bescheid 10.12.);
        # ``herkunft`` trennt Nacht- von Handrescan im Text. SANFT: das
        # Journal ist ein Zuschauer — fehlt es in der isolierten
        # Test-/Minimal-DB, kippt der SCAN nicht mit (Stumm-Muster wie
        # NACHTLAUF_JOURNAL_STUMM), nur eine Warnung auf ice.resilienz.
        try:
            from app.journal import journalisiere

            journalisiere(
                conn, "rescan",
                f"Scan ({_KONTEXT_LABEL[herkunft]}): "
                f"{statistik['added']} neu, "
                f"{statistik['updated']} aktualisiert, "
                f"{statistik['deleted_soft']} als gelöscht markiert",
                details={
                    "herkunft": herkunft,
                    "added": statistik["added"],
                    "updated": statistik["updated"],
                    "deleted_soft": statistik["deleted_soft"],
                },
            )
            conn.commit()
        except Exception as journal_bruch:  # noqa: BLE001
            RESCAN_LOGGER.warning(
                "RESCAN_JOURNAL_STUMM Journal-Eintrag gescheitert: %s",
                journal_bruch,
            )
    finally:
        conn.close()

    RESCAN_LOGGER.info(
        "RESCAN_STATISTIK %s fertig: added=%d updated=%d deleted_soft=%d"
        " zwillinge_konvertiert=%d zwillinge_registriert=%d"
        " zwillinge_fehler=%d Medienpfad=%s",
        _KONTEXT_LABEL[herkunft],
        statistik["added"],
        statistik["updated"],
        statistik["deleted_soft"],
        # .get mit Neutralwert: die Zähler sind ein #40-Zuwachs; ältere
        # Stub-Statistiken (Tests) sprechen den alten Vertrag und zählen 0.
        statistik.get("zwillinge_konvertiert", 0),
        statistik.get("zwillinge_registriert", 0),
        statistik.get("zwillinge_fehler", 0),
        ziele.media_path,
    )
    _merke_statistik(statistik, herkunft)
    return statistik


# ──────────────────────────────────────────────────────────────────────────
# Statistik-Cache (TB-19e, Issue #23): die letzte RESCAN_STATISTIK als
# App-naher Prozess-Cache — bewusst HIER im Kern statt Log-Parse, denn
# guarded_rescan ist DER alleinige Mutationspfad aller drei Herkünfte
# (serve/watcher/cli, ADR-0012); CLI/Watcher laufen außerhalb der App, ein
# Cache an der Mutationsstelle erfasst alle Läufe einheitlich. Mutex-
# geschützt (Watcher-Thread vs. Serve-Request) und als Snapshot (Kopie +
# Herkunft + Zeitpunkt) gehalten, damit die Rückgabe von guarded_rescan
# ihr reines {added, updated, deleted_soft}-Contract behält.
# ──────────────────────────────────────────────────────────────────────────

_STATISTIK_SPERRE = threading.Lock()
_LETZTE_STATISTIK: dict | None = None


# ──────────────────────────────────────────────────────────────────────────
# Scan-Mengen-Cache (#41): wie viele Pfade der Lauf GESCANN'T hat (Len der
# Scan-Ergebnismenge vor dem Ingest) — der Bericht braucht sie als
# 'gescannt_gesamt', die Statistik selbst führt added/updated/deleted_soft
# nur. Mutex wie beim Statistik-Cache (Watcher-Thread vs. CLI-Prozess ist
# ohnehin getrennt, serve/win-Watchermanager teilen den Prozess).
# Der CLI-Nachtlauf vergisst den Stand vor JEDEM eigenen Lauf (naechtlicher
# rescan), damit ein Scan-Crash nicht den Vorlauf-Wert berichtet.
# ──────────────────────────────────────────────────────────────────────────

_SCAN_MENGE_SPERRE = threading.Lock()
_LETZTE_SCAN_MENGE: int | None = None


def merke_scan_menge(gescannt: list[str]) -> None:
    """Cacht die Scan-Ergebnismenge des GERADE laufenden Rescans."""
    global _LETZTE_SCAN_MENGE
    with _SCAN_MENGE_SPERRE:
        _LETZTE_SCAN_MENGE = len(gescannt)


def vergiss_scan_menge() -> None:
    """Setzt den Scan-Mengen-Cache auf 'unbekannt' (None) zurück."""
    global _LETZTE_SCAN_MENGE
    with _SCAN_MENGE_SPERRE:
        _LETZTE_SCAN_MENGE = None


def letzte_scan_menge() -> int | None:
    """Gescannter Pfad-Umfang des letzten Laufs oder None (noch keiner/
    Scan crashte vor der Mengenbestimmung)."""
    with _SCAN_MENGE_SPERRE:
        return _LETZTE_SCAN_MENGE


def _merke_statistik(statistik: dict[str, int], herkunft: str) -> None:
    """Snapshots die RESCAN_STATISTIK in den Prozess-Cache (siehe oben)."""
    global _LETZTE_STATISTIK
    snapshot = {
        "added": statistik["added"],
        "updated": statistik["updated"],
        "deleted_soft": statistik["deleted_soft"],
        # #40: Zwillings-Zaehler für den Nachtbericht (#41) im Cache mit:
        # .get+Neutralwert, damit ältere 3er-Stub-Shapes unverändert cachen.
        "zwillinge_konvertiert": statistik.get("zwillinge_konvertiert", 0),
        "zwillinge_registriert": statistik.get("zwillinge_registriert", 0),
        "zwillinge_fehler": statistik.get("zwillinge_fehler", 0),
        "herkunft": herkunft,
        "zeitpunkt": datetime.now(timezone.utc).isoformat(),
    }
    with _STATISTIK_SPERRE:
        _LETZTE_STATISTIK = snapshot


def letzte_rescan_statistik() -> dict | None:
    """Letzte gecachte RESCAN_STATISTIK (added/updated/deleted_soft +
    herkunft/zeitpunkt) oder None, wenn noch kein Lauf erfolgte."""
    with _STATISTIK_SPERRE:
        if _LETZTE_STATISTIK is None:
            return None
        return dict(_LETZTE_STATISTIK)


def medien_root(media_path: str) -> Path | None:
    """Stamm-Resolution (TB-19g, Issue #25): DER Zugangspunkt zum
    MEDIA_PATH für Verbraucher, die Dateien ABSEITS des Katalogs lesen
    oder schreiben wollen (Logo-Pool). Liefert den Pfad nur, wenn der
    Medienstamm ein echtes Verzeichnis ist, sonst ``None`` — dieselbe
    isdir-Bindung wie ``guarded_rescan``, damit Konsumenten sauber auf
    MEDINSTAMM_FEHLT (503) reagieren können, ohne selbst zu verketten.
    """
    pfad = Path(media_path)
    return pfad if pfad.is_dir() else None
