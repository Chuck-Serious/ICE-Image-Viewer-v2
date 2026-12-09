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
from datetime import datetime, timezone

from app.config import load_config
from app.datum_sync import synchronisiere_aufnahmedaten
from app.db import open_database
from app.medienstamm import (
    Medienziele,
    guarded_rescan,
    letzte_scan_menge,
    vergiss_scan_menge,
)
from app.nachtlauf import (
    STATUS_ABGEBROCHEN,
    STATUS_MIT_FEHLERN,
    STATUS_OK,
    LaufProtokoll,
    schreibe_bericht,
)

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

    #41 (Welle 6b): Der Lauf schreibt am ENDE — im Erfolgs-, SKIP- UND
    Crashfall (try/except/finally-Garnitur) — den Nachtlauf-Bericht
    ATOMAR neben die DB (<db-dir>/nachtlauf-bericht.json,
    :mod:`app.nachtlauf`); der Panel-Endpoint /api/admin/betrieb/status
    liest die Datei cross-prozess. Bei Crash wandert die Ingest-Ausnahme
    UNVERÄNDERT weiter (nach dem Berichtsschreiben im finally).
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

    start = datetime.now(timezone.utc)
    protokoll = LaufProtokoll()
    scan_fehler = 0
    statistik: dict | None = None
    sync_ergebnis: dict = {}

    try:
        # Medienstamm-Zähler erst VERGISSEN: ein Scan-Crash darf nicht den
        # gescannt_gesamt-Wert des VORherigen Laufs im Bericht führen.
        vergiss_scan_menge()
        with protokoll:
            statistik = guarded_rescan(medienziele, "cli")
            if statistik is not None and stat_melder is not None:
                stat_melder(statistik)
        # #41 Teil B: Datums-Sync-Phase (DB→Datei) NACH dem Ingest —
        # dessen frische EXIF-Lesung hat DB.aufgenommen je aktuellen
        # Stand (der mtime-Bump des UI-Edits öffnet das Lesegate); die
        # DB ist Owner, der Dateischrieb ACKt nur gegen den DB-Wert.
        # Fehler der PHASE (nicht je Datei — die zählt synchronisiere_
        # aufnahmedaten selbst) sollen den Lauf nicht 'abgebrochen'
        # machen: Warnung + leerer Sync-Stand → status 'mit_fehlern'.
        if statistik is not None:
            try:
                conn = open_database(medienziele.db_path)
                try:
                    sync_ergebnis = synchronisiere_aufnahmedaten(
                        conn, medienziele.media_path)
                    conn.commit()
                finally:
                    conn.close()
            except Exception as sync_bruch:  # noqa: BLE001 — Phasen-
                # Fehler containment, Hauskanal als Bericht-Protokollpfad.
                LOGGER.warning(
                    "DATUM_SYNC_FEHLSCHLAG Phase gescheitert: %s: %s"
                    " (Flags bleiben OFFEN; Wiederholung im naechsten"
                    " Nachtlauf)",
                    type(sync_bruch).__name__,
                    sync_bruch,
                )
    except Exception as abbruch:
        # Bericht-Pflicht GILT AUCH beim Crash (try/finally-Absicht #41):
        # status 'abgebrochen', Fehlerzeile mit Kontext, Ausnahme unten
        # unverändert weiterreichen (Exit-Vertrag ADR-0011 bleibt).
        scan_fehler = 1
        protokoll.sammler.zeilen.append({
            "zeit": datetime.now(timezone.utc).isoformat(),
            "ebene": "ERROR",
            "text": (
                "NACHTLAUF_ABGEBROCHEN Scan/Ingest-Phase gescheitert:"
                f" {type(abbruch).__name__}: {abbruch}"
            ),
        })
        raise
    finally:
        ende = datetime.now(timezone.utc)
        sicher_statistik = statistik or {}
        fehler_gruppen = {
            "scan": scan_fehler,
            # Zähler 'da, sauber zusammengeführt': conversion ist der
            # #40-Zwilling-Zähler, datum_schreib der #41-Sync-Zähler.
            "conversion": int(sicher_statistik.get("zwillinge_fehler", 0)),
            "datum_schreib": int(sync_ergebnis.get("datum_fehler", 0)),
        }
        skip = statistik is None and scan_fehler == 0
        gesamt_fehler = sum(fehler_gruppen.values())
        # SKIP (Stamm fehlt) ist ein LEGITIMER Ausgang (ADR-0011: bewusst
        # exit=0, damit der Timer keinen Fehlerstaub produziert) — die
        # Erklärungswarning steht im Protokoll, krakeelt aber nicht jede
        # Nacht als 'mit_fehlern' ins Panel.
        status = (
            STATUS_ABGEBROCHEN if scan_fehler
            else (STATUS_OK if skip
                  else (STATUS_MIT_FEHLERN
                        if gesamt_fehler or protokoll.sammler.zeilen
                        else STATUS_OK))
        )
        try:
            schreibe_bericht(medienziele.db_path, {
                "started_at": start.isoformat(),
                "finished_at": ende.isoformat(),
                "dauer_sekunden": round((ende - start).total_seconds(), 3),
                "status": status,
                "skip": skip,
                # SKIP → ehrlich None (nichts gescannt); Crashed mit
                # bereits beendetem Scan → der diesmalige Zählerstand.
                "gescannt_gesamt":
                    letzte_scan_menge() if not skip else None,
                "added":
                    sicher_statistik.get("added") if not skip else None,
                "fehler": fehler_gruppen,
                "zwillinge_konvertiert":
                    int(sicher_statistik.get("zwillinge_konvertiert", 0)),
                "zwillinge_registriert":
                    int(sicher_statistik.get("zwillinge_registriert", 0)),
                "zwillinge_fehler":
                    int(sicher_statistik.get("zwillinge_fehler", 0)),
                "datume_geschrieben":
                    int(sync_ergebnis.get("datume_geschrieben", 0)),
                "datum_nicht_schreibbar":
                    int(sync_ergebnis.get("datum_nicht_schreibbar", 0)),
                "fehlerprotokoll": protokoll.sammler.zeilen,
            })
        except OSError as bericht_weg:
            # Der Bericht DARF nicht stummer werden, aber ein platten-
            # kranker Lauf braucht trotzdem den Exit-Vertrag:
            LOGGER.error(
                "NACHTLAUF_BERICHT_UNMOEGLICH Schreiben gescheitert: %s",
                bericht_weg,
            )

    # Ende des finally — ACHTUNG Vertrag: hier steht KEIN return mehr
    # innerhalb des Blocks (ein return im finally würde die im Crash-
    # Pfad weitergereichte Ausnahme unverzeihlich schlucken); die
    # Ausnahme verlässt die Funktion HIER natürlich. Beide lebenden
    # Ausgänge (skip/success) münden im Exit-Vertrag 0 (ADR-0011).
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
