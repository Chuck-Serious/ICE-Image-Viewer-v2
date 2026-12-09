"""Nächtliches Pflegefenster als CLI-Einstiegspunkt (#36, Welle 6b, Block 3).

Der Lauf unterhält die SQLite-Datei im STILLGELEGTEN Zustand: er setzt
zunächst die Wartungsmodus-Marke (Voll-503-Gatter in der App reagiert
prozessübergreifend auf die Datei, app/wartung.py), fährt das Paket in
fester Reihenfolge und hebt die Marke im ``finally`` wieder auf —
crash-safe, ein Abbruch hinterlässt NIE eine hängengebliebene Sperre
(und der App-BOOT-Räumer räumt selbst das auf).

Paketreihenfolge (bindend, Welle-6b-Spec Block 3):

1. Wartungsmodus AKTIVIEREN (Marke anlegen)
2. PRAGMA wal_checkpoint(TRUNCATE) — WAL-Trimming
3. PRAGMA optimize  (statt nacktem ANALYZE; Teil 2 von #35)
4. PRAGMA quick_check
5. PRAGMA foreign_key_check — Funde gehen als Zeilen ins Journal,
   bewusst KEIN Auto-Fix nachts
6. Wartungsmodus AUFHEBEN (finally-geankeret)

JEDER Schritt loggt Start/Ergebnis/Dauer auf ``ice.resilienz`` (dank
Befund-B läuft dieselbe Rekke in journald wie uvicorn).

SKIP-Regel (bindend, Kontext identisch zum Rescan-Paar ADR-0011/0012):
Ist MEDIA_PATH kein Verzeichnis (LUKS unmontiert), wird der Lauf SAUBER
ABGEKÜRZT — WARNING mit ``MEDINSTAMM_FEHLT`` + ``PFLEGESKIP``, Exit-Code
0, und GAR NICHTS berührt (weder Marke noch PRAGMAs).

Betrieb: systemd-User-Unit ``ice-viewer-pflege.timer`` (OnCalendar 04:00,
Persistent, Deckel 30 min über TimeoutStartSec); Aktivierung läuft
ÜBERS PANEL (Betriebsbereich-Tripel), nie von Hand.

Aufruf::

    python -m app.pflege_cli                       # env-basiert
    python -m app.pflege_cli --media-path … --db-path …   # Override
"""

import argparse
import logging
import os
import sys
import time

from app.config import load_config
from app.db import open_database
from app.medienstamm import Medienziele
from app.wartung import (
    hebe_wartungsmodus_aus,
    setze_wartungsmodus,
    wartungs_marke,
)

#: Logger wie die Serve-Resilienz (journalctl --user -u … | grep PFLEGE).
LOGGER = logging.getLogger("ice.resilienz")


#: Exit-Code "alles gut" – auch im SKIP-Fall (ADR-0011-Muster: bewusst
#: NICHT failed, damit der Timer keinen Fehlerstaub produziert).
EXIT_OK = 0

#: Exit-Code für einen FEHLGESCHLAGENEN Pflege-Lauf (Paket-Schritt
#: gestorben; die Marke wurde im finally dennoch aufgehoben).
EXIT_FEHLER = 1

#: Journal-Deckel für FK-/Quick-Check-Befunde (kein Log-Sturm bei
#: korrumpierten Großbeständen; die ZÄHLUNG bleibt ehrlich komplett).
BEFUND_LOG_DECKEL = 20


def _protokoll_boot() -> None:
    """Journalfreundliche Logging-Grundausstattung (Muster rescan_cli).

    StreamHandler auf stderr reicht — der User-Unit-Kontext von systemd
    lenkt stderr ins Journal.
    """
    LOGGER.setLevel(logging.INFO)
    if not LOGGER.handlers:
        handler = logging.StreamHandler()  # sys.stderr
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)


def _schritt(name: str, funktion):
    """Ein Paketschritt mit Start/Ergebnis/Dauer-Log auf ice.resilienz.

    Fehler werden geloggt (PFLEGE_FEHLER) und WEITERGEREICHT — der
    endlich-geankerte Abbruch des Wartungsmodus passiert in
    :func:`pflegepaket`, nicht hier.
    """
    start = time.perf_counter()
    LOGGER.info("PFLEGE_START schritt=%s", name)
    try:
        ergebnis = funktion()
    except Exception as fehler:  # noqa: BLE001 — Containment per Contract
        dauer_ms = int((time.perf_counter() - start) * 1000)
        LOGGER.error(
            "PFLEGE_FEHLER schritt=%s dauer_ms=%d fehler=%s: %s",
            name, dauer_ms, type(fehler).__name__, fehler,
        )
        raise
    dauer_ms = int((time.perf_counter() - start) * 1000)
    LOGGER.info(
        "PFLEGE_ENDE schritt=%s dauer_ms=%d ergebnis=%s",
        name, dauer_ms, _ergebnis_kompakt(ergebnis),
    )
    return ergebnis


def _ergebnis_kompakt(ergebnis) -> str:
    """Schrittergebnisse journalstabil auf einen Blick kürzen."""
    if ergebnis is None:
        return "-"
    if isinstance(ergebnis, tuple):
        return "(" + ", ".join(str(w) for w in ergebnis) + ")"
    if isinstance(ergebnis, list):
        return f"liste[{len(ergebnis)}]"
    return str(ergebnis)


def pflegepaket(conn, db_pfad: str) -> dict:
    """Das Pflegepaket auf einer offenen Connection (Spec-Reihenfolge).

    Läuft NUR im Wartungsmodus-Envelope: Marke setzen → PRAGMAs →
    Marke heben (finally, crash-safe). Rückgabe: Ergebnisse je Schritt
    (checkpoint/optimize/quick_check/fk_befunde) für Panel/Tests.
    """
    ergebnisse: dict = {}

    def _checkpoint():
        zeile = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        # (busy, log, checkpointed) — Trim-Ziel: checkpointed == log-Größe
        return tuple(zeile) if zeile is not None else None

    def _quick_check():
        return [zeile[0] for zeile in conn.execute("PRAGMA quick_check")]

    def _fk_check():
        return [tuple(zeile) for zeile in conn.execute(
            "PRAGMA foreign_key_check")]

    try:
        _schritt("wartungsmodus_aktivieren",
                 lambda: setze_wartungsmodus(db_pfad))
        ergebnisse["checkpoint"] = _schritt(
            "wal_checkpoint_truncate", _checkpoint)
        _schritt("optimize", lambda: conn.execute("PRAGMA optimize"))
        ergebnisse["quick_check"] = _schritt("quick_check", _quick_check)

        fk_befunde = _schritt("foreign_key_check", _fk_check)
        ergebnisse["fk_befunde"] = fk_befunde
        for befund in fk_befunde[:BEFUND_LOG_DECKEL]:
            tabelle, rowid, elternteil, fk_id = befund
            LOGGER.warning(
                "PFLEGE_FK_BEFUND tabelle=%s rowid=%s elternteil=%s"
                " fk_id=%s (kein Auto-Fix nachts)",
                tabelle, rowid, elternteil, fk_id,
            )
        if len(fk_befunde) > BEFUND_LOG_DECKEL:
            LOGGER.warning(
                "PFLEGE_FK_BEFUND gekuerzt=true gesamt=%d log=%d",
                len(fk_befunde), BEFUND_LOG_DECKEL,
            )
    finally:
        # CRASH-SAFE (bindend): die Marke geht IMMER wieder weg — auch
        # wenn ein PRAGMA-Schritt stirbt oder der Lauf gekappt wird.
        _schritt("wartungsmodus_aufheben",
                 lambda: hebe_wartungsmodus_aus(db_pfad, protokolliere_rest=True))
    return ergebnisse


def naechtliche_pflege(*, medienziele: Medienziele) -> int:
    """Ein kompletter Pflege-Lauf. Rückgabe: Prozess-Exit-Code.

    - SKIP (bindend): fehlt der Medienstamm → Exit 0 mit
      MEDINSTAMM_FEHLT + PFLEGESKIP, ohne jede Berührung von Marke/DB.
    - sonst: pflegepaket im Wartungsmodus-Envelope (oben).
    """
    _protokoll_boot()

    if not os.path.isdir(medienziele.media_path):
        LOGGER.warning(
            "MEDINSTAMM_FEHLT herkunft=Pflege Medienpfad=%s PFLEGESKIP"
            " — kein Pflegepaket ohne gemounteten Bildstamm",
            medienziele.media_path,
        )
        return EXIT_OK

    db_pfad = medienziele.db_path
    LOGGER.info("PFLEGE_LAUFT medienpfad=%s db=%s marke=%s",
                medienziele.media_path, db_pfad, wartungs_marke(db_pfad))
    lauf_start = time.perf_counter()

    conn = open_database(db_pfad)
    try:
        try:
            pflegepaket(conn, db_pfad)
        except Exception:
            return EXIT_FEHLER
    finally:
        conn.close()

    LOGGER.info("PFLEGE_FERTIG gesamt_dauer_ms=%d",
                int((time.perf_counter() - lauf_start) * 1000))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """CLI-Einstieg: Env-Werte (load_config) mit optionalen Overrides."""
    parser = argparse.ArgumentParser(
        prog="app.pflege_cli",
        description=(
            "Nächtliches Pflegefenster: SQLite-Pflegepaket im"
            " Voll-503-Wartungsmodus (#36, Welle 6b)."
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
    return naechtliche_pflege(
        medienziele=Medienziele(
            media_path=args.media_path or settings.media_path,
            db_path=args.db_path or settings.db_path,
        ),
    )


if __name__ == "__main__":
    sys.exit(main())
