"""Jellyfin-Poller (Spec-6c/T6): ActivityLog-Lese gegen die versionierte
REST-API — KEIN Plugin im Jellyfin-Container, KEINE DB-Lesung dort, KEIN
Log-Parsing (Q6). Der Poller LIEBT keinen Kontakt: außerhalb seiner
Jobzeit (Treffer einreihen, Position fortschieben) ist er stumm; ein
fallender Transport wirft kontrolliert hoch (Worker-Beat warnt-once) und
berührt weder Outbox noch Position.

Verträge:
- Poll-Takt JELLYFIN_POLL_SEKUNDEN (30 s, Q6-Entscheid), Erstinitial
  NOW-24h statt 1970 (kein Melde-Lawine nach First-Deploy, Spec).
- Filter: Items mit Type == 'SessionStarted' sind Anlässe.
- Je Treffer reise_ein(EREIGNIS_JELLYFIN, {'benutzer': Name}) — das
  Ereignis rendert als englischer Einzeiler im Textkatalog (melden.py).
- Position: STRIKT > Filter auf PARSETER Datumsbasis ('Z'-Suffix und
  Mikrosekunden normalizeiren), danach Vorrücken auf MAX(DATE) — die
  inclusive-minDate-Boundary der API bleibt damit gefangen (kein
  endloses Refetch desselben Events).
- URL/Key live aushandelbar: ohne beides bleibt der Poller still
  (Deploy ohne Jellyfin ist Normalfall, T7 liefert Panel-Felder nach).
"""

import json
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Callable, Final, NamedTuple

from app.melden import EREIGNIS_JELLYFIN, reise_ein

#: Poll-Intervall (Q6: 30 Sekunden, Modulkonstanten-Kopf nach Q5-Muster).
JELLYFIN_POLL_SEKUNDEN: Final[int] = 30

#: Erstinitial der Poll-Position bei BOOT-leerer Tabelle (Spec T6).
POLL_INITIAL_ZURUECK_HOURS: Final[int] = 24

#: Ereignisname im Outbox-Katalog (Alias auf den melden-Katalog —
#: REVIEW 10.12.: Zweitliteral vermeiden).
EREIGNISNAME: Final[str] = EREIGNIS_JELLYFIN


class JellyfinKonfig(NamedTuple):
    """REVIEW 10.12. (Smell 'Data Clump' VOR T7): URL + Key reisen als
    EIN Objekt — die T7-Umzugsstelle (Environment → DB-Lesung) wird
    damit eine reine Ersetzung dieser Naht, keine Aufrufketten-Baustelle.
    Gleitet wie ein Tuple (Tests vergleichen ``(url, key)`` unverändert)."""
    base_url: str
    api_key: str

_SESSION_STARTED: Final[str] = "SessionStarted"


def standard_position() -> str:
    """Erstinitial NOW-24h als ISO-Zeitstempel (UTC)."""
    moment = datetime.now(timezone.utc)
    return (moment - timedelta(hours=POLL_INITIAL_ZURUECK_HOURS)).isoformat()


def lese_position(conn) -> str | None:
    """Persistierte Poll-Position (None = BOOT-vacant, noch nie gepollt).

    REVIEW 10.12. (Insider-Trading-Vereinheitlichung): positionszugriff
    ÜBERALL — die Suite erzeugt Verbindungen ohne Row-Factory."""
    zeile = conn.execute(
        "SELECT min_date FROM jellyfin_poll WHERE id = 1").fetchone()
    return None if zeile is None else zeile[0]


def _schreibe_position(conn, stand: str) -> None:
    """Singleton-UPSERT (id = 1, CHECK-Garantie der Tabelle)."""
    conn.execute(
        "INSERT INTO jellyfin_poll (id, min_date) VALUES (1, ?)"
        " ON CONFLICT(id) DO UPDATE SET min_date = excluded.min_date",
        (stand,))


def _parse_datum(roh: str) -> datetime:
    """Jellyfin-Datumsformate normieren ('Z'-Suffix → +00:00, sonst
    fromisoformat-treu) — Vergleiche geschehen ausschließlich auf
    PARSETER Basis, nie lexikalisch."""
    return datetime.fromisoformat((roh or "").replace("Z", "+00:00"))


def baue_abfrage_url(base_url: str, min_date: str) -> str:
    """Versionierte Entries-Abfrage (Q6): Pfad + hasStartDate + minDate
    URL-kodiert — benutzernahe Sonderzeichen dürfen nicht zerfallen."""
    query = urllib.parse.urlencode({
        "minDate": min_date,
        "hasStartDate": "true",
    })
    return (base_url.rstrip("/")
            + "/System/ActivityLog/Entries?" + query)


def _treffer_sort(paar):
    """Sortierschlüssel der Treffer (chronologisch; stabil bei Gleichstand)."""
    return paar[0]


def poll_einmal(
    conn,
    base_url: str,
    api_key: str,
    transport: Callable[[str], list[dict]],
    verzeichnis_lader: Callable[[str], list[dict]] | None = None,
) -> int:
    """EIN Poll-Durchlauf: fragen, filtern, einreihen, fortsetzen.

    Rückgabe: Zahl der neu eingereihten Anlässe. Ohne base_url ODER
    api_key → 0 ohne Transportkontakt (still degradiert). Beim
    Transportfehl schlägt die Ausnahme hier durch (Aufrufer warnt ein-
    malig); Outbox und Position bleiben unangetastet.

    Live-Befund 10.12.: Jellyfins ActivityLog trägt beim SessionStarted
    KEIN Username-Feld — nur UserId und einen LOKALEN Satz im Name
    („ICE ist online von Firefox"). Mit ``verzeichnis_lader`` wird der
    Nutzername je UserId über /Users aufgelöst (ein Abruf je Poll,
    nur wenn gebraucht); unaufgelöste UserId → roher Name.
    """
    base_url = (base_url or "").strip()
    api_key = (api_key or "").strip()
    if not base_url or not api_key:
        return 0

    stand_roh = lese_position(conn)
    stand = (_parse_datum(stand_roh) if stand_roh
             else _parse_datum(standard_position()))

    url = baue_abfrage_url(base_url, stand.isoformat())
    items = transport(url) or []

    treffer = []
    juengstes = stand
    for item in items:
        if item.get("Type") != _SESSION_STARTED:
            continue
        datum = _parse_datum(item.get("Date", ""))
        # STRIKT > (Boundary-Fang: inclusive minDate refetcht nicht):
        if datum <= stand:
            continue
        treffer.append((datum, item))
        if datum > juengstes:
            juengstes = datum

    # REVIEW 10.12. (Doppelnahlt explizit machen): ohne eigenen Lader
    # dient DERSELBE Transport für /Entries UND /Users — eine Naht,
    # zwei Endpunkte, nun als Default-Vertrag statt versteckt am Rufort.
    if verzeichnis_lader is None:
        verzeichnis_lader = transport

    verzeichnis: dict[str, str] | None = None
    for _, item in sorted(treffer, key=_treffer_sort):
        name = (item.get("Name") or "").strip()
        user_id = item.get("UserId")
        if user_id:
            if verzeichnis is None:
                verzeichnis = {}
                for zeile in verzeichnis_lader(
                        base_url.rstrip("/") + "/Users") or []:
                    if zeile.get("Id") is not None and zeile.get("Name"):
                        verzeichnis[str(zeile["Id"])] = str(zeile["Name"])
            name = verzeichnis.get(str(user_id), name)
        if not name:
            continue
        reise_ein(conn, EREIGNIS_JELLYFIN, {"benutzer": name})

    # Position zwingend fortschreiben — AUCH bei null Treffern, sonst
    # bleibt das Erstinitial-Lawinenfenster permanent bestehen.
    _schreibe_position(conn, juengstes.isoformat())
    return len(treffer)


def erzeuge_http_transport(api_key: str) -> Callable[[str], list[dict]]:
    """Produkttransport: echter HTTP-GET gegen die Jellyfin-REST-API.
    LIVEREFINDNIS 10.12. (Skill-Referenz jellyfin-rest-live-befunde):
    - Auth PRIMÄR als 'Authorization: MediaBrowser Token="<key>"'
      (nacktes X-Emby-Token wird mit 401 abgewiesen, X-Emby-Token
      bleibt kompatibelshalber parallel mit);
    - Antworthyle DOPPELT: /Entries liefert den Items-Wrapper, /Users
      ein NACKTES Array (dieser Transport dient als Doppelnahlt für
      beide Poll-Arten — poll_einmal default);
    - Fehler schlagen kontrolliert hoch (stille Retry-Spur beim Beat)."""
    import urllib.error
    import urllib.request

    def transport(url: str) -> list[dict]:
        anfrage = urllib.request.Request(url, method="GET")
        # Jellyfin-Auth: die PROVEN Form 'Authorization: MediaBrowser
        # Token="<key>"' (Live-Gegenprobe 10.12.: nacktes X-Emby-Token
        # wird mit 401 abgewiesen; User-Preflight-Form greift) —
        # X-Emby-Token bleibt kompatibelshalber parallel mit.
        anfrage.add_header("Authorization",
                           f'MediaBrowser Token="{api_key}"')
        anfrage.add_header("X-Emby-Token", api_key)
        anfrage.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(anfrage, timeout=10) as antwort:
                daten = json.loads(antwort.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError(f"Jellyfin-Abfrage misslang: {exc}") from exc
        if isinstance(daten, list):
            # /Users (Verzeichnislader-Naht) antwortet NACKT:
            return [z for z in daten if isinstance(z, dict)]
        items = daten.get("Items")
        return items if isinstance(items, list) else []

    return transport
