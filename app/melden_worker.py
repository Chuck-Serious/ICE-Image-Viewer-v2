"""T3 — Melden-Worker: Versand, Retry, Verwerfen (Spec-6c/T3).

Daemon-Thread im Serverprozess (Q2: Worker IM Viewer-Prozess, Muster
MedienWatcher: Start/Stop im Lifespan-Hook, Graceful Degrade — der Beat
crasht niemals den Prozess). Je Beat werden die FÄLLIGEN Outbox-Zeilen
('wartend', fälliger oder offener nächster Versuch) behandelt:

- Empfänger werden BEIM VERSAND aufgelöst (ids → signal_nummer; NULL/
  leere Nummern und gelöschte User fallen still heraus, Doppelnummern
  gehen einmal raus).
- EIN Sender-Ruf je Zeile; Missfolg = ganze Zeile misslungen
  (Retry-Takt RETRY_MAX=3, RETRY_SEKUNDEN=60, Q5 benannte Konstanten);
  beim misslungenen dritten Versuch 'verworfen' + Journalzeile.
- Leerer auflösbarer Kreis → Zeile geht ohne Sender-Ruf auf 'versandt'
  (reine Auditzeile verbraucht, keine Zombie-Zeile).
- Defekte Zeile (kaputtes JSON, nicht renderbarer Text) → 'verworfen',
  OHNE den Beat/die Charge zu blockieren; versuche bleibt unangetastet,
  wenn kein Sendeversuch stattfand.
- Unbekanntes Ereignis (kein Textkatalog-Eintrag) → 'verworfen'.

Sende-Naht ``MeldeSender`` ist injizierbar; der Echt-Sender spricht
JSON-RPC (method 'send') mit dem signal-cli-Daemon (Q10: bestehender
Daemon wird wiederverwendet, KEINE zweite Signal-Instanz). Journal auf
Logger ``ice.melden`` mit stderr-Handler nach dem medienstamm-Muster
(damit INFO-Marken im journald ankommen, nicht am lastResort sterben).

Bewusste Degradationen (bindend, Spec-6c Review-Nachtrag 10.12. II):
(1) AT-LEAST-ONCE — stirbt der Prozess zwischen Senderfolg und
Abschluss-UPDATE, geht die Zeile beim Neustart EIN zweites Mal raus
(Doppel-Signal möglich, beim Outbox-Muster alternativlos und
akzeptiert). (2) RETENTION — versandte/verworfene Zeilen bleiben
liegen; bei sichtbarem Wachstum holt ein Boot-Cleanup nach.
"""

import json
import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable, Final

from app.db import open_database
from app.einstellungen import (
    JELLYFIN_API_KEY as EINSTELLUNG_JELLYFIN_API_KEY,
    JELLYFIN_URL as EINSTELLUNG_JELLYFIN_URL,
    lesen,
)
from app.jellyfin_poll import (
    JELLYFIN_POLL_SEKUNDEN,
    JellyfinKonfig,
    erzeuge_http_transport,
    poll_einmal,
)
from app.melden import jetzt_iso, melde_text

MELDEN_LOGGER = logging.getLogger("ice.melden")

#: Höchstzahl der Versuche je Zeile (Q5): der misslungene dritte Versuch
#: wirft die Zeile aus der Queue ('verworfen') samt Journalzeile.
MELDEN_RETRY_MAX: Final[int] = 3

#: Abstand zwischen den Versuchen in Sekunden (Q5, benannte Konstante).
MELDEN_RETRY_SEKUNDEN: Final[int] = 60

#: Beat des Worker-Threads: Poll-Frequenz der Outbox. Kurz genug für
#: Sofortversand-Qualität (Q4), lang genug, um die DB nicht zu treten.
VERSAND_TAKT_SEKUNDEN: Final[int] = 10

#: Maximale Zeilenzahl je Beat (Deckel gegen Long-Runner im Beat-Takt).
MELDEN_CHARGE: Final[int] = 10

#: Der bestehende signal-cli-Daemon (Hermes-Infrastruktur, Q10) —
#: JSON-RPC-Endpunkt als benannte Konstante, KEIN Env-Creep.
SIGNAL_RPC_URL: Final[str] = "http://127.0.0.1:8099/api/v1/rpc"

#: Timeout je Daemon-Ruf; Missfolg läuft über den normalen Retry-Takt.
SIGNAL_RPC_TIMEOUT_SEKUNDEN: Final[int] = 10


class _MeldenStreamHandler(logging.StreamHandler):
    """StreamHandler mit Marke für die Idempotenzgarantie des
    Aufrüstens (fremde Handler dürfen daneben existieren)."""


_MELDEN_HANDLER: logging.Handler | None = None


def rueste_melden_protokoll_auf() -> None:
    """Hängt EINEN stderr-Handler an ice.melden (idempotent, Muster
    medienstamm.rueste_resilienz_protokoll_auf — ohne ihn fielen die
    INFO-Marken unter dem Dauerstand still unter den Tisch)."""
    global _MELDEN_HANDLER
    if _MELDEN_HANDLER is None:
        handler = _MeldenStreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(levelname)s %(name)s %(message)s"))
        _MELDEN_HANDLER = handler
    if _MELDEN_HANDLER not in MELDEN_LOGGER.handlers:
        MELDEN_LOGGER.addHandler(_MELDEN_HANDLER)
    MELDEN_LOGGER.setLevel(logging.INFO)
    MELDEN_LOGGER.propagate = False


#: Sende-Naht: löst den faktischen Versand aus (Raises = Missfolg).
MeldeSender = Callable[[list[str], str], None]


def signal_rpc_sender(
    nummern: list[str],
    text: str,
    *,
    url: str = SIGNAL_RPC_URL,
    konto: str | None = None,
) -> None:
    """Echt-Sender: JSON-RPC 'send' gegen den signal-cli-Daemon.

    Account aus der Umgebung (SIGNAL_ACCOUNT, Q10); fehlt/leer er,
    misslingt der Ruf vertragsgemäß (Retry-/Verwerfen-Pfad übernimmt).
    Eine Error-Hülle des Daemons zählt ebenso als Missfolg."""
    if konto is None:
        konto = os.environ.get("SIGNAL_ACCOUNT", "")
    konto = konto.strip()
    if not konto:
        raise RuntimeError("MELDEN_SIGNAL_MISSERFOLG kein SIGNAL_ACCOUNT")

    nutzlast = {
        "jsonrpc": "2.0",
        "id": "ice-viewer-melden",
        "method": "send",
        "params": {
            "account": konto,
            "recipients": list(nummern),
            "message": text,
        },
    }
    anfrage = urllib.request.Request(
        url,
        data=json.dumps(nutzlast).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(
                anfrage, timeout=SIGNAL_RPC_TIMEOUT_SEKUNDEN) as antwort:
            umschlag = json.loads(antwort.read().decode())
    except (urllib.error.URLError, OSError, ValueError) as fehler:
        raise RuntimeError(
            f"MELDEN_SIGNAL_MISSERFOLG Daemon nicht erreichbar: {fehler}"
        ) from fehler
    if "error" in umschlag:
        raise RuntimeError(
            f"MELDEN_SIGNAL_MISSERFOLG Daemon-Antwort: {umschlag['error']}")
    if "result" not in umschlag:
        # Hüllenbruch: 200 ohne 'error' ist noch kein Beleg für Versand
        # (Proxy-Artefakte, zerschnittene Körper) — Journal bleibt Wahrheit.
        raise RuntimeError(
            "MELDEN_SIGNAL_MISSERFOLG keine JSON-RPC-Resultathülle")


def _nummern_der_empfaenger(conn, ids: list[int]) -> list[str]:
    """Ids → belastbare Nummern BEIM Versand (Spec T3-Ausführungsverträge):
    EIN Sammel-SELECT je Zeile; gelöschte User und NULL/Trim-leere
    Nummern fallen still heraus, Doppelnummern in Ankunftsreihenfolge
    genau einmal."""
    if not ids:
        return []
    eindeutig = sorted(set(ids))
    platze = ",".join("?" for _ in eindeutig)
    nummer_pro_id = {
        zeile[0]: zeile[1]
        for zeile in conn.execute(
            f"SELECT id, signal_nummer FROM users WHERE id IN ({platze})",
            eindeutig)
    }
    nummern: list[str] = []
    gesehen: set[str] = set()
    for id_ in ids:
        nummer = (nummer_pro_id.get(id_) or "").strip()
        if not nummer or nummer in gesehen:
            continue
        gesehen.add(nummer)
        nummern.append(nummer)
    return nummern


def _lokal_uhrzeit(erstellt_at: str) -> str:
    """Lokale Ereignisuhrzeit (HH:MM) aus dem UTC-ISO-Zeitstempel."""
    return datetime.fromisoformat(erstellt_at).astimezone().strftime("%H:%M")


def _schliesse_ab(conn, outbox_id: int, moment: str, zustand: str,
                  versuche: int) -> None:
    """Endzustand schreiben mit Wartezimmer-Guard (nur eine noch-'wartend'
    Zeile schließt): ein Abschluss-Endpunkt statt vier nahezu wortgleicher
    UPDATE-Blöcke (Review 10.12. — Drift-Schutz)."""
    spalte = "versandt_at" if zustand == "versandt" else "verworfen_at"
    cursorende = conn.execute(
        "UPDATE melden_outbox SET zustand = ?,"
        f" {spalte} = ?, versuche = ?"
        " WHERE id = ? AND zustand = 'wartend'",
        (zustand, moment, versuche, outbox_id))
    # Spec-6c/T7 S6b Schreiber B: der GEWONNENE Übergang journalisiert
    # (Guard-Verlust — 0 Zeilen — schreibt nichts, sonst käme Echo);
    # verworfen trägt den Versuchszähler als Anhang (Missbrauch sichtbar,
    # ohne den Fließtext aufzublähen).
    if cursorende.rowcount == 1:
        from app.journal import journalisiere

        journalisiere(
            conn, "outbox",
            f"Meldung #{outbox_id} {zustand}",
            details={"versuche": versuche} if zustand == "verworfen"
            else None,
            moment=moment,
        )
    conn.commit()


def verschicke_faellige(
    conn,
    sender: MeldeSender,
    *,
    jetzt: str | None = None,
) -> tuple[int, int]:
    """Behandelt ALLE fälligen Outbox-Zeilen; Rückgabe (versandt,
    verworfen) je Durchlauf. Der Sender ist die injizierte Naht
    (Suite läuft ohne echtes Signal); ``jetzt`` lässt Tests den Takt
    stellen (dasselbe isoformat wie jetzt_iso())."""
    moment = jetzt or jetzt_iso()
    zeilen = conn.execute(
        "SELECT id, ereignis, parameter, empfaenger, versuche, erstellt_at"
        " FROM melden_outbox"
        " WHERE zustand = 'wartend'"
        " AND (naechster_versuch_at IS NULL OR naechster_versuch_at <= ?)"
        " ORDER BY id LIMIT ?",
        (moment, MELDEN_CHARGE),
    ).fetchall()

    versandt = verworfen = 0
    for (id_, ereignis, parameter_json, empfaenger_json,
         versuche, erstellt_at) in zeilen:

        # 1) Parameter-JSON, Empfänger-JSON und Text — zusammen im
        #    Fangkorb: eine GIFT-Zeile (kaputtes JSON, unbekanntes
        #    Ereignis, fehlender Pflicht-Platzhalter) landet im
        #    Verwerfen-Pfad und STALLT weder Beat noch Charge
        #    (Q5-Geist: keine Endlos-Queue, auch nicht am Kopf der
        #    LIMIT-Selection). Kein Sendeversuch = kein versuche-Zuwachs.
        try:
            parameter = json.loads(parameter_json)
            empfaenger_ids = json.loads(empfaenger_json)
            if not isinstance(empfaenger_ids, list):
                raise TypeError("empfaenger kein JSON-Array")
            text = melde_text(
                ereignis, parameter, _lokal_uhrzeit(erstellt_at))
        except (ValueError, TypeError, KeyError):
            _schliesse_ab(conn, id_, moment, "verworfen", versuche)
            MELDEN_LOGGER.warning(
                "MELDEN_VERWORFEN id=%d ereignis=%s versuche=%d"
                " grund=text_mangelhaft", id_, ereignis, versuche)
            verworfen += 1
            continue

        # 2) Empfänger beim Versand auflösen; Auditzeilen mit leerem
        #    Kreis werden konsumiert, nicht pendeln gelassen (ebenfalls
        #    ohne Sendeversuch, daher ohne versuche-Zuwachs).
        nummern = _nummern_der_empfaenger(conn, empfaenger_ids)
        if not nummern:
            _schliesse_ab(conn, id_, moment, "versandt", versuche)
            MELDEN_LOGGER.info(
                "MELDEN_OHNE_EMPFAENGER id=%d ereignis=%s", id_, ereignis)
            versandt += 1
            continue

        # 3) Versand; Erfolg schließt, Missfolg tickt den Retry-Takt.
        try:
            sender(nummern, text)
        except Exception as fehler:
            neue_versuche = versuche + 1
            if neue_versuche >= MELDEN_RETRY_MAX:
                _schliesse_ab(conn, id_, moment, "verworfen", neue_versuche)
                MELDEN_LOGGER.warning(
                    "MELDEN_VERWORFEN id=%d ereignis=%s versuche=%d"
                    " grund=sender (%.200s)", id_, ereignis,
                    neue_versuche, fehler)
                verworfen += 1
            else:
                naechster = (datetime.fromisoformat(moment)
                             + timedelta(seconds=MELDEN_RETRY_SEKUNDEN)
                             ).isoformat()
                conn.execute(
                    "UPDATE melden_outbox SET versuche = ?,"
                    " naechster_versuch_at = ?"
                    " WHERE id = ? AND zustand = 'wartend'",
                    (neue_versuche, naechster, id_))
                conn.commit()
        else:
            _schliesse_ab(conn, id_, moment, "versandt", versuche + 1)
            MELDEN_LOGGER.info(
                "MELDEN_VERSANDT id=%d ereignis=%s empfaenger=%d",
                id_, ereignis, len(nummern))
            versandt += 1

    return versandt, verworfen


class MeldenWorker:
    """Daemon-Thread über der Outbox (Muster MedienWatcher): startet/
    stoppt sauber im Lifespan-Hook, degradiert graceful — ein Beat-
    Problem wird je Zustandswechsel EINMAL gewarnt, niemals zum Crash.
    Seit T6 führt derselbe Beat den Jellyfin-ActivityLog-Poll im
    eigenen 30-s-Takt (JELLYFIN_POLL_SEKUNDEN) — ein Thread, eine
    Datenbanköffnung je Beat."""

    def __init__(
        self,
        db_path: str,
        sender: MeldeSender | None = None,
        takt_sekunden: int = VERSAND_TAKT_SEKUNDEN,
        *,
        jellyfin_lies_konfig: Callable[[], "JellyfinKonfig"] | None = None,
        jellyfin_transport_fabrik: Callable[[str], Callable[[str], list[dict]]] | None = None,
    ) -> None:
        self._db_path = db_path
        self._sender: MeldeSender = sender or signal_rpc_sender
        self._takt = takt_sekunden
        self._stopp = threading.Event()
        self._arbeiter: threading.Thread | None = None
        self._beat_warnung_offen = False
        #: T6: Konfigleserin (Default SEIT T7/S2: Settings-Tabelle
        #: EINSTELLUNGEN in der DB — keine ENV-Lesung mehr).
        self._lies_jellyfin_konfig = (
            jellyfin_lies_konfig or self._default_jellyfin_konfig)
        #: T6: Transportfabrik (injektierbar für Tests).
        self._jellyfin_transport_fabrik = (
            jellyfin_transport_fabrik or erzeuge_http_transport)
        #: Monotoner Zeitstempel des letzten Jellyfin-Polls (taktbewacht).
        self._jellyfin_zuletzt = 0.0

    def _default_jellyfin_konfig(self) -> "JellyfinKonfig":
        """Konfigleserin-Default (T7/S2): liest jellyfin_url/api_key
        aus der Settings-Tabelle EINSTELLUNGEN — DIE DB ist die EINZIGE
        Quelle, KEIN ENV-Fallback (User-Entscheid 10.12.; die ENV-Zeilen
        des Drop-ins sind entfernt). Eigener Anschluss je Lesung
        (Naht-Vertrag: der Beat-Thread teilt KEINE Verbindung); leer
        gelesen wird getrimmt (Whitespace-Zufuhren wischen), fehlende
        Schlüssel zählen als Leerstring (Disabled-Vertrag)."""
        conn = open_database(self._db_path)
        try:
            return JellyfinKonfig(
                (lesen(conn, EINSTELLUNG_JELLYFIN_URL) or "").strip(),
                (lesen(conn, EINSTELLUNG_JELLYFIN_API_KEY) or "").strip(),
            )
        finally:
            conn.close()

    def _beat(self, conn) -> None:
        """Ein Beat: Outbox versenden + Jellyfin-Poll im 30-s-Takt."""
        verschicke_faellige(conn, self._sender)

        jetzt_uhr = time.monotonic()
        if jetzt_uhr - self._jellyfin_zuletzt >= JELLYFIN_POLL_SEKUNDEN:
            self._jellyfin_zuletzt = jetzt_uhr
            konfig = self._lies_jellyfin_konfig()
            if konfig.base_url and konfig.api_key:
                transport = self._jellyfin_transport_fabrik(konfig.api_key)
                poll_einmal(conn, konfig.base_url, konfig.api_key, transport)
                conn.commit()

    def start(self) -> None:
        if self._arbeiter is not None and self._arbeiter.is_alive():
            return
        self._stopp.clear()
        if not os.environ.get("SIGNAL_ACCOUNT", "").strip():
            MELDEN_LOGGER.warning(
                "MELDEN_KONTO_FEHLT Umgebungsvariable SIGNAL_ACCOUNT"
                " fehlt/leer — Sendungen misslingen, bis sie gesetzt"
                " ist (Retry-/Verwerfen-Pfad bleibt davon unberührt)")
        self._arbeiter = threading.Thread(
            target=self._arbeitet, name="melden-worker", daemon=True)
        self._arbeiter.start()

    def stop(self) -> None:
        self._stopp.set()
        if self._arbeiter is not None:
            self._arbeiter.join(timeout=max(self._takt * 3, 5))
            self._arbeiter = None

    def laeuft(self) -> bool:
        return (self._arbeiter is not None
                and self._arbeiter.is_alive())

    def _arbeitet(self) -> None:
        while not self._stopp.wait(self._takt):
            try:
                conn = open_database(self._db_path)
                try:
                    self._beat(conn)
                finally:
                    conn.close()
                self._beat_warnung_offen = False
            except Exception as fehler:
                if not self._beat_warnung_offen:
                    MELDEN_LOGGER.warning(
                        "MELDEN_BEAT_FEHLER degradiert: %.200s", fehler)
                    self._beat_warnung_offen = True
