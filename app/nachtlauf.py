"""Nachtlauf-Bericht (Issue #41, Welle 6b) — persistente Übergabe vom
Nacht-Rescan-Prozess zum App-Panel.

Problemstellung (Issue-Text, Architecture-Fund): Der Nachtlauf läuft als
EIGENER Prozess (ice-viewer-rescan.service, 03:30, :mod:`app.rescan_cli`);
dessen Statistik (`_LETZTE_STATISTIK`, TB-19e) stirbt mit dem Prozess. Der
Panel-Bericht braucht eine persistente, CROSS-PROZESS-lesbare Übergabe —
OHNE DB-Schema-Wuchs.

Bindende Grilling-Entscheidung (Ticketkommentar #41):

- Eine JSON-Datei NEBEN der DB: ``<db-dir>/nachtlauf-bericht.json``
  (:func:`bericht_pfad` — konventionsstabil wie die Wartungs-Marke
  ``<db>.wartung``, app/wartung.py).
- ATOMAR geschrieben: temporäre Datei im selben Verzeichnis, dann
  ``os.replace`` — ein Panel-Lauf liest nie einen halbgeschriebenen
  Bericht, ein gecrashter Nachtlauf hinterlässt nie Müll statt JSON.
- KEINE Historientabelle: die Datei trägt immer den LETZTEN Lauf; das
  Panel zeigt 'letzten' (Issue-Entscheid gegen die Historien-Variante).

Fehlerprotokoll: die ice.resilienz-Fehlerpfade des Laufs (WARNING+) werden
über einen :class:`~logging.Handler` IM RUN-OBJEKT gesammelt — kein
Loggrabbing, der Handler sitzt an DER einen Mutationsstelle und reißt mit
ISO-Zeitstempeln den Kontext jeder Fehlerzeile mit (nicht nur Counts).

Robustheit (letzte Zeile zuerst gedacht): :func:`lese_bericht` liefert
``None`` für fehlende (nie gelaufen) UND kaputte (Abort zwischen tmp und
renamen, Platte voll) Dateien — der Betriebsbereich darf an keinem
Nachtlauf-Rückstand sterben.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

#: Dateiname des Berichts neben der DB (bindend, Ticketkommentar #41).
BERICHT_DATEINAME = "nachtlauf-bericht.json"

#: Statuswerte des Berichts (Issue-Wortlaut): 'ok' | 'mit_fehlern' |
#'abgebrochen' — 'abgebrochen' heißt, die Ingest-Phase crashte; SKIP
# (Stamm fehlt, ADR-0011) ist ein status 'ok'-Lauf mit ``skip: true``.
STATUS_OK = "ok"
STATUS_MIT_FEHLERN = "mit_fehlern"
STATUS_ABGEBROCHEN = "abgebrochen"

#: Logger-Name, an dem der Protokoll-Sammler hängt (Hauskanal
#: Resilienz — dieselbe Stele wie MEDINSTAMM_FEHLT / RESCAN_STATISTIK).
RESILIENZ_LOGGER_NAME = "ice.resilienz"


def bericht_pfad(db_pfad: str) -> Path:
    """Berichtsort: NEBEN der DB-Datei (<db-dir>/nachtlauf-bericht.json)."""
    return Path(db_pfad).parent / BERICHT_DATEINAME


def schreibe_bericht(db_pfad: str, bericht: dict) -> str:
    """Schreibt den Bericht ATOMAR (tmp+rename, Dateien im selben
    Verzeichnis — rename ist dort atomar) und liefert den Zielpfad.

    Das tmp-Suffix ist fest ``.json.tmp`` (globbar, ausräumbar); ein
    crashed Laufen hinterlässt höchstens eine tmp-Datei, NIE einen
    halbfertigen Zielpunkt. Bestehende Berichte werden kommentarlos
    überschrieben (Historientabelle abgelehnt, Ticketkommentar #41).
    """
    zielpfad = bericht_pfad(db_pfad)
    zielpfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = zielpfad.with_name(zielpfad.name + ".tmp")
    tmp.write_text(
        json.dumps(bericht, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, zielpfad)
    return str(zielpfad)


def lese_bericht(db_pfad: str) -> dict | None:
    """Liest den Bericht (dict) oder ``None`` — für fehlende Datei
    (nie gelaufen) und unparseables JSON gleichermaßen (Robustheits-
    Vertrag siehe Modulkopf)."""
    pfad = bericht_pfad(db_pfad)
    try:
        gelesen = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return gelesen if isinstance(gelesen, dict) else None


class FehlerProtokollSammler(logging.Handler):
    """Sammelt WARNING+-Records des Resilienz-Loggers im Run-Objekt.

    Ebene hart auf WARNING gesetzt: die REPORT-Politik zählt bewusst nur
    Fehlerpfade (WARNINGS/ERRORS des Ingest wie ZWILLING_KONVERT_FEHLT,
    MEDINSTAMM_FEHLT), KEINE INFO-Statistikzeilen (RESCAN_STATISTIK lebt
    ohnehin als Kernzahl im Bericht).
    """

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.zeilen: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        # created ist ein POSIX-Timestamp — ISO in UTC, MIT Zeitzone
        # (Berichts-Contract: dauer- und protokollpflichtige Zeiten sind
        # volle ISO-8601-Werte, journalctl-artige Lokalzeit reicht nicht).
        self.zeilen.append({
            "zeit": datetime.fromtimestamp(
                record.created, timezone.utc).isoformat(),
            "ebene": record.levelname,
            "text": record.getMessage(),
        })


class LaufProtokoll:
    """Contextmanager: hängt EINEN Sammler an ice.resilienz und räumt
    wieder ab (Handler-Idempotenz-Regel wie rueste_resilienz_protokoll_);
    der Sammler überlebt den Block als Attribut ``sammler``."""
    def __init__(self) -> None:
        self.sammler = FehlerProtokollSammler()
        self._logger = logging.getLogger(RESILIENZ_LOGGER_NAME)

    def __enter__(self) -> FehlerProtokollSammler:
        self._logger.addHandler(self.sammler)
        return self.sammler

    def __exit__(self, art, wert, spurbahn) -> bool:
        # Handler LÜCKENLOS abhängen (auch beim Crash — der Sammler ist
        # dann eben der Inhalt des 'abgebrochen'-Berichts):
        try:
            self._logger.removeHandler(self.sammler)
        finally:
            return False  # Ausnahmen unaufhaltsam weiterreichen
