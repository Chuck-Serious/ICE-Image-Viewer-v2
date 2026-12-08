"""Live-Erkennung neuer/geaenderter Medien via inotify (Ticket #13, ADR-0010).

Der Medien-Watcher beobachtet den Bildstamm (MEDIA_PATH) mit watchdog
(inotify-Backend unter Linux) und stoesst nach einer Quiet-Periode
(Debounce) einen inkrementellen Abgleich des SQLite-Katalogs an.

Zentrale Designprinzipien (ADR-0010, ergaenzt um ADR-0012):

- **Katalog als einzige Wahrheit:** Der Watcher fuehrt KEINE eigene
  Dateisystem-Buchhaltung. Jede Ereignisbatch loest denselben
  idempotenten Ingest-Pfad aus, den auch der manuelle Rescan nutzt —
  konkret den guarded_rescan-Kern aus ``app.medienstamm`` (der alleinige
  Mutationspfad, ADR-0012). Zuwaechs- und Abgaenge (auch Umbenennungen)
  erscheinen einheitlich als added/updated/deleted_soft.
- **Skip-Regel (bindend, im Kern gebuendelt):** Ist MEDIA_PATH selbst
  KEIN Verzeichnis (LUKS nicht entschlüsselt/gemountet), findet KEIN
  Rescan statt — insbesondere kein Massen-Soft-Delete des Gesamtbestands
  (der KV-Ingest stuft alles fehlende weich geloescht). Es wird nur
  eine journalctl-freundliche WARNING ``MEDINSTAMM_FEHLT`` auf
  ``ice.resilienz`` geschrieben (durch den Kern, Platzhalter herkunft).
- **Event-basierte Recovery (ADR-0012):** Fehlt der Medienstamm beim
  Start, beobachtet ein ZWEITER watchdog-Observer das ELTERNVERZEICHNIS
  von MEDIA_PATH. Fuehrt dort ein Ereignis — bewiesen NUR durch
  ``os.path.isdir(MEDIA_PATH)``, unabhaengig vom Ereignistyp — dazu,
  dass der Stamm wieder existiert, geht der Watcher in ``aktiv`` ueber,
  registriert den Stamm-Observer und faehrt sofort einen Nachhol-Scan
  (gleicher Pfad wie der Start-Abgleich) aus. KEIN Polling, keine
  sleep-Schleife. Existiert auch das Elternverzeichnis nicht, bleibt
  der Degrade mit Warnlog stehen — Recovery erst beim naechsten
  Lifespan-Neustart (bewusst, siehe ADR-0012).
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

from app.medienstamm import Medienziele, guarded_rescan
from app.media_scan import _IMAGE_EXTENSIONS

#: Resilienz-Warnungen stammen aus dem guarded_rescan-Kern
#: (app/medienstamm.py, Logger ice.resilienz); hier nur noch der
#: Lebenszyklus-Logger des Watchers (Start/Stop/Degrade/Recovery).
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
#: Rescan pro Datei. Default 3,0 s bewusst ABWEICHEND vom Issue-Wunsch
#: '~1-2 s' (weniger Scans bei Schubsverkehr; Config ohne Env, ADR-0012).
#: Verstellbar ausschliesslich via Konstruktorparameter (Tests).
DEBOUNCE_SEKUNDEN_DEFAULT = 3.0

#: Watcher-Zustaende fuer /healthz (Issues #13 AC "Watcher-Status").
STATUS_AKTIV = "aktiv"
STATUS_DEGRADIERT = "degradiert-watchdog-fehlt"
STATUS_MEDIENSTAMM_FEHLT = "medienstamm-fehlt"
STATUS_GESTOPPT = "gestoppt"


class _EreignisSammler(FileSystemEventHandler):
    """Sammelt bilddateirelevante FS-Ereignisse und ruft einen Callback.

    Es werden nur create/modify/delete/move-ZIELE mit zugelassener
    Foto-Extension (case-insensitive, gleiche Menge wie der Scanner)
    weitergereicht; Verzeichnis-Ereignisse ignoriert der Sammler
    selbst. Umbenennungen werden ueber den Zielpfad erkannt (der
    anschliessende idempotente Voll-ingest behandelt sie korrekt als
    Abgang am alten + Zugang am neuen Pfad).

    TB-7b-Lection (#37): Watchdog-Masken enthalten je nach Version
    auch IN_OPEN/IN_CLOSE ('opened'/'closed_no_write') — sobald
    der Ingest die Bilddateien SELBST liest (exiftool-Readout des
    Aufnahmedatums), erzeugt jeder Scan seine eigenen Folge-Ereignisse
    und der Watcher schaukelt sich zum Endlos-Rescan auf. Darum
    WEISLISTE der Ereignistypen: nur inhaltsrelevante Typen
    triggern.
    """

    #: Inhaltsrelevante Ereignistypen (watchdog event_type-Werte);
    #: Lesespuren ('opened'/'closed_no_write' u.a.) bleiben aussen vor.
    INHALTSRELEVANTE_EVENTTYPEN = frozenset(
        {"created", "modified", "deleted", "moved"}
    )

    def __init__(self, bei_ereignis) -> None:
        super().__init__()
        self._bei_ereignis = bei_ereignis

    def on_any_event(self, event: "FileSystemEvent") -> None:
        if event.is_directory:
            return
        if getattr(event, "event_type", None) not in (
            self.INHALTSRELEVANTE_EVENTTYPEN
        ):
            return
        pfad = getattr(event, "dest_path", None) or event.src_path
        if os.path.splitext(str(pfad))[1].lower() not in _IMAGE_EXTENSIONS:
            return
        self._bei_ereignis()


class _ElternStammWaechter(FileSystemEventHandler):
    """Beobachtet das ELTERNVERZEICHNIS des Medienstamms (ADR-0012).

    Feuert bei JEDEM Ereignis dort einen Callback; die Entscheidung
    'Ist der Medienstamm wieder da?' trifft ausschliesslich
    ``os.path.isdir(MEDIA_PATH)`` — kein Vertrauen in Ereignistypen
    (Created/Moved/sonstwas), denn Mounts koennen als beliebige
    create/move/raw-Ereignisse eintrudeln. Verzeichnis-Ereignisse sind
    hier BEWUSST NICHT gefiltert: genau sie zeigen das Erscheinen
    des Stammverzeichnisses an.
    """

    def __init__(self, bei_moeglicher_rueckkehr) -> None:
        super().__init__()
        self._bei_moeglicher_rueckkehr = bei_moeglicher_rueckkehr

    def on_any_event(self, event: "FileSystemEvent") -> None:
        self._bei_moeglicher_rueckkehr()


class MedienWatcher:
    """Beobachtet den Bildstamm und ingesct Ereignisbatches debounced.

    Auslegung fuer Tests: ``debounce_sekunden`` ist ein direkter
    Konstruktorparameter (Zeitraffer-Tests setzen ihn klein); es gibt
    KEINEN Env-Override mehr (Remediation 2026-12-07, ADR-0012).
    ``rescan_funktion`` ist injizierbar, um im Unit-Test die Scann-
    Seite zu stubben (die produktive Implementierung ist
    ``_rescan_einmal``).
    """

    def __init__(
        self,
        medienziele: Medienziele,
        debounce_sekunden: float = DEBOUNCE_SEKUNDEN_DEFAULT,
        rescan_funktion=None,
    ) -> None:
        self.ziele = medienziele
        self.debounce_sekunden = float(debounce_sekunden)
        self._rescan_funktion = (
            rescan_funktion if rescan_funktion is not None else self._rescan_einmal
        )

        self.status: str = STATUS_GESTOPPT
        self._observer = None
        self._eltern_observer = None
        self._arbeiter: threading.Thread | None = None
        self._gestartet = False
        self._stopp = threading.Event()
        self._aufgewacht = threading.Event()
        self._sperre = threading.Lock()
        self._letztes_ereignis: float | None = None
        self._wiederkehr_behandelt = False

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
        self._wiederkehr_behandelt = False

        # Skip-Regel (bindend): Medienstamm-Pruefung VOR allem anderen —
        # weder Watcher noch irgendein Scan laufen gegen einen fehlenden
        # Stamm, folglich kann dabei auch nichts als deleted_soft
        # eingestuft werden. Stattdessen: event-basierte Recovery
        # (ADR-0012) — Eltern-Observer aufbauen, um das Wiederauftauchen
        # des Stamms zu bemerken (kein Polling!).
        if not os.path.isdir(self.ziele.media_path):
            self.status = STATUS_MEDIENSTAMM_FEHLT
            # EINE Situations-Warnung des Start-Falls (der RESCAN-Fall
            # warnt im Kern, app.medienstamm) — kein doppelter Block
            # mehr im Watcher-Modul (Remediation 2026-12-07, ADR-0012):
            logging.getLogger("ice.resilienz").warning(
                "MEDINSTAMM_FEHLT Nutzer=watcher Album='-' Medienpfad=%s"
                " (Watcher-Skip, kein Scan, kein Soft-Delete)",
                self.ziele.media_path,
            )
            LOGGER.info(
                "WATCHER_WARTET_AUF_STAMM Medienpfad=%s (Recovery via"
                " Eltern-Observer, kein Polling — ADR-0012)",
                self.ziele.media_path,
            )
            self._installiere_eltern_observer()
            return

        if not WATCHDOG_VERFUEGBAR:
            self.status = STATUS_DEGRADIERT
            LOGGER.warning(
                "WATCHER_DEGRADIERT Grund=watchdog-fehlt Medienpfad=%s"
                " (manueller/naechtlicher Rescan bleibt aktiv)",
                self.ziele.media_path,
            )
            return

        self._aktivieren()

    def _aktivieren(self) -> None:
        """Montiert Stamm-Observer + Worker und setzt den Start-/Nachhol-
        Abgleich auf. GEMEINSAMER Pfad von start() UND Recovery — nur
        rufen, wenn der Medienstamm bewusst als Verzeichnis existiert.
        """
        try:
            self._observer = Observer()
            self._observer.schedule(
                _EreignisSammler(self._markiere_ereignis),
                self.ziele.media_path,
                recursive=True,
            )
            self._observer.start()
        except Exception:
            self.status = STATUS_DEGRADIERT
            LOGGER.exception(
                "WATCHER_DEGRADIERT Grund=start-fehlgeschlagen Medienpfad=%s",
                self.ziele.media_path,
            )
            return

        # Neustartsicherheit (Issue #13) UND Recovery-Nachhol-Scan
        # (ADR-0012): verpasste Aenderungen durch einmaligen Voll-Abgleich
        # nachziehen — synthetisches Ereignis; der Worker behandelt es wie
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
            self.ziele.media_path,
            self.debounce_sekunden,
        )

    def stop(self) -> None:
        """Faehrt Observer + Eltern-Observer + Worker sauber herunter."""
        self._beende_eltern_observer()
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
        LOGGER.info("WATCHER_GESTOPPT Medienpfad=%s", self.ziele.media_path)

    # ------------------------------------------------------------------
    # Event-basierte Recovery (ADR-0012)
    # ------------------------------------------------------------------

    def _installiere_eltern_observer(self) -> None:
        """Belegt das ELTERNVERZEICHNIS des Medienstamms mit einem zweiten
        Watch. Kante (ADR-0012, bewusst dokumentiert): Existiert auch das
        Elternverzeichnis nicht, bleibt der Degrade mit Warnlog — Recovery
        erst beim naechsten Lifespan-Neustart.
        """
        if not WATCHDOG_VERFUEGBAR:
            LOGGER.warning(
                "WATCHER_RECOVERY_BLOCKIERT Grund=watchdog-fehlt"
                " Medienpfad=%s (Eltern-Observer unmoeglich; Recovery"
                " erst beim naechsten Lifespan-Neustart, ADR-0012)",
                self.ziele.media_path,
            )
            return
        eltern = os.path.dirname(self.ziele.media_path.rstrip("/"))
        if not eltern or not os.path.isdir(eltern):
            LOGGER.warning(
                "WATCHER_RECOVERY_BLOCKIERT Grund=eltern-fehlt"
                " Elternpfad=%s Medienpfad=%s (Eltern-Observer unmoeglich;"
                " Recovery erst beim naechsten Lifespan-Neustart, ADR-0012)",
                eltern or "-",
                self.ziele.media_path,
            )
            return
        try:
            self._eltern_observer = Observer()
            self._eltern_observer.schedule(
                _ElternStammWaechter(self._pruefe_medienstamm_rueckkehr),
                eltern,
                recursive=False,
            )
            self._eltern_observer.start()
        except Exception:
            self._eltern_observer = None
            LOGGER.exception(
                "WATCHER_RECOVERY_BLOCKIERT Grund=eltern-observer-fehlgeschlagen"
                " Elternpfad=%s (Recovery erst beim naechsten"
                " Lifespan-Neustart, ADR-0012)",
                eltern,
            )

    def _pruefe_medienstamm_rueckkehr(self) -> None:
        """Callback des Eltern-Observers: KONDITIONAL, nicht blind.

        Greift nur, wenn der Medienstamm zuvor fehlte (Status
        'medienstamm-fehlt'); der Rueckkehr-Beweis ist AUSCHLIESSLICH
        ``os.path.isdir(MEDIA_PATH)`` — egal, ob Created/Moved/etc.
        das Ereignis war. Danach: einmalig (!) Stamm-Observer wieder
        registrieren + Nachhol-Abgleich und den Eltern-Observer abbauen.
        """
        if self.status != STATUS_MEDIENSTAMM_FEHLT:
            return  # aktiv/degradiert/gestoppt: kein Blind-Rescan
        if not os.path.isdir(self.ziele.media_path):
            return  # Ereignis beweist nichts — Beweis ist isdir
        with self._sperre:
            if self._wiederkehr_behandelt:
                return
            self._wiederkehr_behandelt = True
        LOGGER.info(
            "WATCHER_RECOVERY Medienpfad=%s wieder verfuegbar —"
            " Stamm-Observer (re-)registriert, Nachhol-Abgleich folgt"
            " (ADR-0012)",
            self.ziele.media_path,
        )
        self._beende_eltern_observer()
        self._aktivieren()

    def _beende_eltern_observer(self) -> None:
        """Baut den Eltern-Observer ab (nach Recovery/beim Stop)."""
        if self._eltern_observer is None:
            return
        try:
            self._eltern_observer.stop()
            self._eltern_observer.join(timeout=5)
        except Exception:
            LOGGER.debug("WATCHER_STOP Eltern-Observer bereits weg")
        self._eltern_observer = None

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
                    "WATCHER_RESCAN_FEHLGESCHLAGEN Medienpfad=%s",
                    self.ziele.media_path,
                )

    # ------------------------------------------------------------------
    # Produktiver Rescan (allein via guarded_rescan-Kern, ADR-0012)
    # ------------------------------------------------------------------

    def _rescan_einmal(self) -> dict[str, int]:
        """Fuehrt einen Vollscan + idempotenten Ingest aus — komplett
        ueber den Kern (isdir-Guard bindend, Statistik-Log
        RESCAN_STATISTIK auf ice.resilienz, Warnung MEDINSTAMM_FEHLT
        Platzhalter-getrieben).

        Skip (Rueckgabe {}): gegen einen fehlenden Medienstamm (LUKS
        unmountet) wird weder gescannt noch etwas als deleted_soft
        eingestuft (Mount-vorher-Regel, cf. 988625b); zusaetzlich kehrt
        der Watcher in den Degrade mit wartendem Eltern-Observer zurueck.
        """
        statistik = guarded_rescan(self.ziele, "watcher")
        if statistik is None:
            self.status = STATUS_MEDIENSTAMM_FEHLT
            return {}
        return statistik
