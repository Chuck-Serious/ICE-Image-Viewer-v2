"""Live-Erkennung neuer/geaenderter Medien via inotify (Ticket #13, ADR-0010).

Der Medien-Watcher beobachtet den Bildstamm (MEDIA_PATH) mit watchdog
(inotify-Backend unter Linux) und stoesst nach einer Quiet-Periode
(Debounce) einen inkrementellen Abgleich des SQLite-Katalogs an.

Zentrale Designprinzipien (ADR-0010):

- **Katalog als einzige Wahrheit:** Der Watcher fuehrt KEINE eigene
  Dateisystem-Buchhaltung. Jede Ereignisbatch loest denselben
  idempotenten Ingest-Pfad aus, den auch der manuelle Rescan nutzt
  (``app.media_scan.scan_images`` + ``app.catalog.ingest``) — Zuwaechs-
  und Abgaenge (auch Umbenennungen) erscheinen einheitlich als
  added/updated/deleted_soft. Die Scanner-/Ingest-Logik wird hier
  bewusst NICHT dupliziert.
- **Skip-Regel (bindend, gleicher Guard wie Serve/Gate):** Ist
  MEDIA_PATH selbst KEIN Verzeichnis (LUKS nicht entschlüsselt/
  gemountet), findet KEIN Rescan statt — insbesondere kein
  Massen-Soft-Delete der Gesamtbestands (der KV-Ingest stuft alles
  fehlende weich geloescht). Es wird nur eine journalctl-freundliche
  WARNING im Stil der Resilienz-Logs geschrieben (``MEDINSTAMM_FEHLT``,
  Logger ``ice.resilienz``).
- **Graceful Degrade:** Fehlende watchdog-Bibliothek oder Ausfaelle
  beim Start kuendigen den Watcher nur mit WARN-Log an ("degradiert"),
  crashen aber niemals den App-Start (Lifespan-Hook in app/main.py).
  Ohne Watcher gilt weiterhin der manuelle Rescan plus geplanter
  Nacht-Rescan.
- **Neustartsicherheit (Issue #13 AC):** Beim Start wird - sofern der
  Medienstamm da ist - einmal ein Vollscan-Abgleich durchgefuehrt;
  damit werden waehrend der Ausfallzeit verpasste Aenderungen
  nachgetragen (ohne Zusatz-Logik, denn der Ingest ist idempotent).
"""

import logging
import os
import threading
import time

from app.catalog import ensure_schema, ingest
from app.db import open_database
from app.media_scan import _IMAGE_EXTENSIONS, scan_images

#: Resilienz-Logger wie in app/routes_catalog.py (journalctl-freundlich,
#: Grossbuchstaben-Keywords MEDINSTAMM_FEHLT / WATCHER_RESCAN).
RESILIENZ_LOGGER = logging.getLogger("ice.resilienz")

#: Eigener Lebenszyklus-Logger des Watchers (Start/Stop/Degrade).
LOGGER = logging.getLogger("ice.watcher")

#: watchdog optional halten: Fehlt die Bibliothek, degradiert der
#: Watcher (Warnlog + Status), statt den App-Start zu crashen.
try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer

    WATCHDOG_VERFUEGBAR = True
except ImportError:  # pragma: no cover - offensichtlich nicht abgedeckt
    FileSystemEvent = None  # type: ignore[assignment]
    FileSystemEventHandler = object  # type: ignore[assignment,misc]

    WATCHDOG_VERFUEGBAR = False

#: Quiet-Periode (Debounce) in Sekunden: Schubsweise eintrudelnde
#: Dateien sollen EINEN gemeinsamen Rescan ausloesen, nicht einen
#: Rescan pro Datei. Konstante ist bewusst benannt und im Test via
#: Konstruktorparameter ansprechbar (kleiner Stub-Wert).
DEBOUNCE_SEKUNDEN_DEFAULT = 3.0

#: Env-Override fuer den Default (ohne Aenderung an app/config.py im
#: Ticketbudget #13); leeres/env-loses Setting faellt auf den Default
#: zurueck.
ENV_DEBOUNCE_SEKUNDEN = "WATCHER_DEBOUNCE_SEKUNDEN"

#: Watcher-Zustaende fuer /healthz (Issues #13 AC "Watcher-Status").
STATUS_AKTIV = "aktiv"
STATUS_DEGRADIERT = "degradiert-watchdog-fehlt"
STATUS_MEDIENSTAMM_FEHLT = "medienstamm-fehlt"
STATUS_GESTOPPT = "gestoppt"


def debounce_default_aus_umgebung() -> float:
    """Debounce-Sekunden aus Env lesen; ungueltig -> benannter Default."""
    roh = os.environ.get(ENV_DEBOUNCE_SEKUNDEN, "")
    try:
        wert = float(roh)
    except ValueError:
        return DEBOUNCE_SEKUNDEN_DEFAULT
    if wert <= 0:
        return DEBOUNCE_SEKUNDEN_DEFAULT
    return wert


class _EreignisSammler(FileSystemEventHandler):
    """Sammelt bilddateirelevante FS-Ereignisse und ruft einen Callback.

    Es werden nur create/modify/delete/move-ZIELE mit zugelassener
    Foto-Extension (case-insensitive, gleiche Menge wie der Scanner)
    weitergereicht; Verzeichnis-Ereignisse ignoriert der Sammler
    selbst. Umbenennungen werden ueber den Zielpfad erkannt (der
    anschliessende idempotente Voll-ingest behandelt sie korrekt als
    Abgang am alten + Zugang am neuen Pfad).
    """

    def __init__(self, bei_ereignis) -> None:
        super().__init__()
        self._bei_ereignis = bei_ereignis

    def on_any_event(self, event: "FileSystemEvent") -> None:
        if event.is_directory:
            return
        pfad = getattr(event, "dest_path", None) or event.src_path
        if os.path.splitext(str(pfad))[1].lower() not in _IMAGE_EXTENSIONS:
            return
        self._bei_ereignis()


class MedienWatcher:
    """Beobachtet den Bildstamm und ingesct Ereignisbatches debounced.

    Auslegung fuer Tests: ``debounce_sekunden`` ist ein direkter
    Konstruktorparameter (Zeitraffer-Tests setzen ihn klein); None
    liest ENV_DEBOUNCE_SEKUNDEN bzw. den benannten Default.
    ``rescan_funktion`` ist injizierbar, um im Unit-Test die Scann-
    Seite zu stubben (die produktive Implementierung ist
    ``_rescan_einmal``).
    """

    def __init__(
        self,
        media_path: str,
        db_path: str,
        debounce_sekunden: float | None = None,
        rescan_funktion=None,
    ) -> None:
        self.media_path = media_path
        self.db_path = db_path
        self.debounce_sekunden = (
            debounce_default_aus_umgebung()
            if debounce_sekunden is None
            else float(debounce_sekunden)
        )
        self._rescan_funktion = (
            rescan_funktion if rescan_funktion is not None else self._rescan_einmal
        )

        self.status: str = STATUS_GESTOPPT
        self.scanzaehler: int = 0
        self.zuletzt_statistik: dict[str, int] | None = None
        self._observer = None
        self._arbeiter: threading.Thread | None = None
        self._gestartet = False
        self._stopp = threading.Event()
        self._aufgewacht = threading.Event()
        self._sperre = threading.Lock()
        self._letztes_ereignis: float | None = None

    # ------------------------------------------------------------------
    # Lebenszyklus
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Startet Observer + Debounce-Worker; CRASHT NIEMALS.

        Jeder Misserfolg (Medienstamm fehlt, watchdog fehlt, Observer-
        Konstruktion/Start scheitert) endet in einem gestuften Status
        plus Warnlog — der App-Start (Lifespan) haengt nicht davon ab.
        """
        if self._gestartet:
            return
        self._stopp.clear()
        self._aufgewacht.clear()

        # Skip-Regel (bindend): Medienstamm-Pruefung VOR allem anderen —
        # weder Watcher noch irgendein Scan laufen gegen einen fehlenden
        # Stamm, folglich kann dabei auch nichts als deleted_soft
        # eingestuft werden.
        if not os.path.isdir(self.media_path):
            self.status = STATUS_MEDIENSTAMM_FEHLT
            RESILIENZ_LOGGER.warning(
                "MEDINSTAMM_FEHLT Nutzer=watcher Album='-' Medienpfad=%s"
                " (Watcher-Skip, kein Scan, kein Soft-Delete)",
                self.media_path,
            )
            return

        if not WATCHDOG_VERFUEGBAR:
            self.status = STATUS_DEGRADIERT
            LOGGER.warning(
                "WATCHER_DEGRADIERT Grund=watchdog-fehlt Medienpfad=%s"
                " (manueller/naechtlicher Rescan bleibt aktiv)",
                self.media_path,
            )
            return

        try:
            self._observer = Observer()
            self._observer.schedule(
                _EreignisSammler(self._markiere_ereignis),
                self.media_path,
                recursive=True,
            )
            self._observer.start()
        except Exception:
            self.status = STATUS_DEGRADIERT
            LOGGER.exception(
                "WATCHER_DEGRADIERT Grund=start-fehlgeschlagen Medienpfad=%s",
                self.media_path,
            )
            return

        # Neustartsicherheit (Issue #13): verpasste Aenderungen beim
        # Start durch einmaligen Voll-Abgleich nachziehen — einfach ein
        # syntetisches Ereignis setzen; der Worker behandelt es wie
        # jedes andere (und der Ingest ist idempotent).
        self._markiere_ereignis()

        self._arbeiter = threading.Thread(
            target=self._arbeiter_schleife,
            name="medien-watcher",
            daemon=True,
        )
        self._arbeiter.start()
        self._gestartet = True
        self.status = STATUS_AKTIV
        LOGGER.info(
            "WATCHER_AKTIV Medienpfad=%s Debounce=%.2fs",
            self.media_path,
            self.debounce_sekunden,
        )

    def stop(self) -> None:
        """Faehrt Observer + Worker sauber herunter (kein Thread-Leak)."""
        if not self._gestartet:
            # Auch nach degrade/skip moegliche Rest-Observer entsorgen.
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=5)
                except Exception:
                    LOGGER.debug("WATCHER_STOP Restobserver bereits weg")
                self._observer = None
            return
        self._stopp.set()
        self._aufgewacht.set()
        if self._arbeiter is not None:
            self._arbeiter.join(timeout=5)
            self._arbeiter = None
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=5)
            except Exception:
                LOGGER.debug("WATCHER_STOP Observer-Problem beim Herunterfahren")
            self._observer = None
        self._gestartet = False
        self.status = STATUS_GESTOPPT
        LOGGER.info("WATCHER_GESTOPPT Medienpfad=%s", self.media_path)

    # ------------------------------------------------------------------
    # Ereignis- & Worker-Mechanik (Debounce/Batching)
    # ------------------------------------------------------------------

    def _markiere_ereignis(self) -> None:
        """Registriert ein (entdubbeltes) Ereignis fuer den naechsten Batch."""
        with self._sperre:
            self._letztes_ereignis = time.monotonic()
        self._aufgewacht.set()

    def _arbeiter_schleife(self) -> None:
        """Wartet auf die Quiet-Periode und stoesst dann EINEN Rescan an.

        Kein rescan pro Datei: solange Ereignisse nachtruempeln, wird
        die Quiet-Periode immer wieder verlaengert; erst wenn sie
        abgelaufen ist, feuert genau ein Rescan (Batching).
        """
        while not self._stopp.is_set():
            if not self._aufgewacht.wait(timeout=0.2):
                continue
            with self._sperre:
                letzte = self._letztes_ereignis
            if letzte is None:
                self._aufgewacht.clear()
                continue
            vergangen = time.monotonic() - letzte
            if vergangen < self.debounce_sekunden:
                # Quiet-Periode laeuft noch (weitere Ereignisse
                # veraendern self._letztes_ereignis und werden im
                # naechsten Schleifendurchlauf beruecksichtigt).
                self._stopp.wait(self.debounce_sekunden - vergangen)
                continue
            with self._sperre:
                self._letztes_ereignis = None
            self._aufgewacht.clear()
            try:
                self._rescan_funktion()
            except Exception:
                # Ein gescheiterter Rescan darf den Worker nicht
                # beenden — naechstes Ereignis versucht erneut.
                LOGGER.exception(
                    "WATCHER_RESCAN_FEHLGESCHLAGEN Medienpfad=%s", self.media_path
                )

    # ------------------------------------------------------------------
    # Produktiver Rescan (nutzt die BESTEHENDE Scanner-/Ingest-Logik)
    # ------------------------------------------------------------------

    def _rescan_einmal(self) -> dict[str, int]:
        """Fuehrt einen Vollscan + idempotenten Ingest aus.

        Skip-Regel (bindend): Die isdir-Pruefung laeuft VOR jeder
        Aktion — gegen einen fehlenden Medienstamm (LUKS unmountet)
        wird weder gescannt noch etwas als deleted_soft eingestuft;
        der Scan wäre sonst ein "scheinbar leerer" Durchlauf, der den
        ganzen Bestand weich loescht (Mount-vorher-Regel, cf. 988625b).
        """
        if not os.path.isdir(self.media_path):
            self.status = STATUS_MEDIENSTAMM_FEHLT
            RESILIENZ_LOGGER.warning(
                "MEDINSTAMM_FEHLT Nutzer=watcher Album='-' Medienpfad=%s"
                " (Rescan-Skip, kein Scan, kein Soft-Delete)",
                self.media_path,
            )
            return {}
        conn = open_database(self.db_path)
        try:
            ensure_schema(conn)
            gescannt = scan_images(self.media_path)
            statistik = ingest(gescannt, conn, root=self.media_path)
            conn.commit()
        finally:
            conn.close()
        self.scanzaehler += 1
        self.zuletzt_statistik = statistik
        RESILIENZ_LOGGER.info(
            "WATCHER_RESCAN Medienpfad=%s added=%d updated=%d deleted_soft=%d",
            self.media_path,
            statistik["added"],
            statistik["updated"],
            statistik["deleted_soft"],
        )
        return statistik
