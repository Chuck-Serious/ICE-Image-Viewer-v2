"""T6 — Jellyfin-Poller: Lesekern mit injizierbarem Transport (Scheibe 2)
und Beat-Anbindung (Scheibe 3).

Der Transport wird als Callable INJEZIERT (testeindämmung ohne Netz); der
Produkttransport (Scheibe 3) setzt darauf auf und ruft Jellyfin per HTTP.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.jellyfin_poll import (
    JELLYFIN_POLL_SEKUNDEN,
    POLL_INITIAL_ZURUECK_HOURS,
    EREIGNISNAME,
    JellyfinKonfig,
    erzeuge_http_transport,
    lese_position,
    poll_einmal,
    standard_position,
)
from app.melden import EREIGNIS_JELLYFIN, melde_text
from app.schema import init_database


@pytest.fixture()
def poll_db(tmp_path):
    db_pfad = tmp_path / "viewer.sqlite3"
    conn = sqlite3.connect(db_pfad)
    conn.row_factory = sqlite3.Row
    init_database(conn)
    conn.commit()
    yield conn, db_pfad
    conn.close()


def _treffer_transport(items):
    """Fake-Transport: liefert ActivityLog-Items, merkt die gesendete URL."""
    aufgerufen = []

    def transport(url: str) -> list[dict]:
        aufgerufen.append(url)
        return items

    transport.aufgerufen = aufgerufen
    return transport


def _item(typ, datum, name):
    return {"Type": typ, "Date": datum, "Name": name}


JETZT = "2026-12-10T10:30:00.000+00:00"


def test_konstanten_stehen_vertragsgemaess():
    """Intervall gemäss Spec (30 s) und Erstinitial (24 h) als benannte
    Konstanten — der Spec-Nagel gegen stilles Abweichen."""
    assert JELLYFIN_POLL_SEKUNDEN == 30
    assert POLL_INITIAL_ZURUECK_HOURS == 24
    assert EREIGNISNAME == "jellyfin_anmeldung"


def test_standard_position_liegt_24h_zurueck():
    """Erstinitial NOW-24h (kein Melde-Lawine nach First-Deploy)."""
    moment = datetime.now(timezone.utc)
    stand = datetime.fromisoformat(standard_position())
    sekunden_rueck = (moment - stand).total_seconds()
    assert 24 * 3600 - 5 <= sekunden_rueck <= 24 * 3600 + 5


def test_filter_nur_sessionstarted_und_name_geparsed(poll_db):
    """FILTER-Nagel: fremde ActivityLog-Types fallen durch, SessionStarted
    mit 'Z'-Suffix-Datum (Jellyfin-Format) wird gelesen."""
    conn, _ = poll_db
    items = [
        _item("SessionStarted", "2026-12-10T10:29:00.500Z", "Bob"),
        _item("SessionStopped", "2026-12-10T10:29:05.000Z", "Bob"),
        _item("UserAuthenticationFailed", "2026-12-10T10:29:06.000Z", "Eve"),
    ]
    transport = _treffer_transport(items)
    eingereiht = poll_einmal(conn, "http://jf.local", "key", transport)
    assert eingereiht == 1, (
        "Nur SessionStarted zaehlt als Anlass")
    url = transport.aufgerufen[-1]
    assert url.startswith("http://jf.local/System/ActivityLog/Entries"), (
        "Die Abfrage geht gegen den versionierten Entries-Endpunkt")


def test_einreihung_geht_in_die_outbox_mit_benutzer_parameter(poll_db):
    """OUTBOX-Nagel: je Treffer reise_ein(EREIGNIS_JELLYFIN,
    {'benutzer': Name}) — der Textkatalog rendert daraus den englischen
    Einzeiler (Hausregel-Abweichung)."""
    conn, db_pfad = poll_db
    poll_einmal(conn, "http://jf.local", "key", _treffer_transport([
        _item("SessionStarted", "2026-12-10T10:29:00.500Z", "Bob"),
    ]))

    zeilen = conn.execute(
        "SELECT ereignis, parameter FROM melden_outbox").fetchall()
    assert len(zeilen) == 1
    assert zeilen[0]["ereignis"] == EREIGNIS_JELLYFIN
    assert json.loads(zeilen[0]["parameter"]) == {"benutzer": "Bob"}

    text = melde_text(EREIGNIS_JELLYFIN,
                      {"benutzer": "Bob"},
                      "10:29")
    assert text == "Signed in: Bob on Jellyfin (10:29).", (
        "Der Einzeiler bleibt nüchtern (ASCII, einzeilig)")


def test_position_rueckt_auf_max_datum_vor_und_verhindert_endloses_refetch(poll_db):
    """POSITIONS-Nagel: nach einem erfolgreichen Poll steht min_date auf
    MAX(DATE); eine identische Zweitlieferung (borderline Boundary,
    inclusive minDate der API) bleibt STRICT-darunter und reiht NICHTS
    nach — auch deutlich jenseits des 60-s-Dedupe-Fensters."""
    conn, _ = poll_db
    items = [
        _item("SessionStarted", "2026-12-10T10:20:00.000+00:00", "Bob"),
        _item("SessionStarted", "2026-12-10T10:28:30.000+00:00", "Ann"),
    ]
    poll_einmal(conn, "http://jf.local", "key", _treffer_transport(items))
    stand = datetime.fromisoformat(lese_position(conn))
    assert stand == datetime.fromisoformat("2026-12-10T10:28:30.000+00:00"), (
        "Die Position rueckt auf das juengste Datum")

    poll_einmal(conn, "http://jf.local", "key", _treffer_transport(items))
    assert conn.execute(
        "SELECT COUNT(*) FROM melden_outbox").fetchone()[0] == 2, (
        "Die Refetch-Grenzlieferung erzeugt keine Duppels")


def test_erstinitial_bei_leerer_tabelle_und_persistenz_danach(poll_db):
    """FIRST-POLL-Nagel: ohne gespeicherte Position fragt der Poller mit
    NOW-24h an und persistiert die berechnete Position SOFORT (auch bei
    null Treffern) — kein Lawinenfenster, kein vergessener Stand."""
    conn, _ = poll_db
    transport = _treffer_transport([])
    poll_einmal(conn, "http://jf.local", "key", transport)

    moment = datetime.now(timezone.utc)
    url = transport.aufgerufen[-1]
    # minDate-Parameter sachgerecht dekodieren und gegen NOW-24h halten:
    from urllib.parse import parse_qs, urlsplit

    parameter = parse_qs(urlsplit(url).query)
    übermittelt = datetime.fromisoformat(parameter["minDate"][0])
    soll = (moment - timedelta(hours=POLL_INITIAL_ZURUECK_HOURS)
            ).replace(microsecond=0)
    dauer = abs((soll - übermittelt).total_seconds())
    assert dauer < 60, (
        "Der Erstpoll fragt mit NOW-24h an")
    assert lese_position(conn) is not None, (
        "Auch ein trefferloser Erstpoll persistiert die Position")


def test_ausfall_transport_veraendert_nichts(poll_db):
    """AUSFALL-Nagel: ein fallender Transport läßt die Ausnahme hoch
    (der Worker-Beat warnt-once), vergißt weder Outbox noch Position —
    stille Retry-Spur ohne Meldeverlust."""
    conn, _ = poll_db
    conn.execute(
        "INSERT INTO jellyfin_poll (id, min_date) VALUES (1, ?)",
        ("2026-12-10T08:00:00.000+00:00",))
    conn.commit()

    def kaputt(url):
        raise ConnectionError("Jellyfin not reachable")

    with pytest.raises(ConnectionError):
        poll_einmal(conn, "http://jf.local", "key", kaputt)
    assert conn.execute(
        "SELECT COUNT(*) FROM melden_outbox").fetchone()[0] == 0
    assert lese_position(conn) == "2026-12-10T08:00:00.000+00:00", (
        "Der Stand bleibt unverändert (kein Fortrücken am Loch)")


def test_benutzer_wird_ueber_userid_verzeichnis_aufgeloest(poll_db):
    """AUFLÖSUNGS-Nagel: SessionStarted trägt NUR UserId + lokalen
    Satz im Name-Feld (Live-Befund 10.12.: 'ICE ist online von
    Firefox', kein Username-Feld) — der Poller löst den Nutzernamen
    über das /Users-Verzeichnis auf; unauflösbare UserId fällt auf den
    rohen Name zurück."""
    conn, _ = poll_db
    items = [
        _item("SessionStarted", "2026-12-10T10:29:00.500Z",
              "ICE ist online von Firefox") | {"UserId": "u42"},
        _item("SessionStarted", "2026-12-10T10:28:00.000Z",
              "Anna ist online von Safari") | {"UserId": "unbekannt-id"},
    ]

    def lader(url):
        assert url.endswith("/Users"), "Das Verzeichnis kommt von /Users"
        return [{"Id": "u42", "Name": "waltraud"}]

    poll_einmal(conn, "http://jf.local", "key", _treffer_transport(items),
                verzeichnis_lader=lader)

    parameter_zeilen = [
        json.loads(z[1])
        for z in conn.execute("SELECT ereignis, parameter FROM melden_outbox")
    ]
    benutzer = {z["benutzer"] for z in parameter_zeilen}
    assert "waltraud" in benutzer, (
        "Die UserId wird zum Nutzernamen aufgeloest")
    assert "Anna ist online von Safari" in benutzer, (
        "Unaufloesbare UserId faellt auf den rohen Name zurueck")


def test_ohne_verzeichnis_lader_bleibt_es_beim_rohen_name(poll_db):
    """VERTRAGS-Nagel (REVIEW 10.12.: Doppelnahlt jetzt DEFAULT-Vertrag):
    ohne eigenen Lader dient derselbe Transport auch fürs /Users-
    Verzeichnis (manueller Abruf ALSO doch) — ein UserId-Treffer OHNE
    Verzeichnistreffer fällt dennoch auf den ROHEN Name zurück (kein
    leerer/abrissrender Benutzername)."""
    conn, _ = poll_db
    poll_einmal(conn, "http://jf.local", "key", _treffer_transport([
        _item("SessionStarted", "2026-12-10T10:29:00.500Z", "Bob"),
    ]))
    parameter = json.loads(conn.execute(
        "SELECT parameter FROM melden_outbox").fetchone()[0])
    assert parameter["benutzer"] == "Bob"


def test_ohne_konfiguration_bleibt_stumm(poll_db):
    """DISABLED-Nagel: fehlende URL/Key → transport-frei, 0 eingereiht —
    der Poller degradiert ruhig statt zu werfen (Deploy ohne Jellyfin)."""
    conn, _ = poll_db
    transport = _treffer_transport([])
    assert poll_einmal(conn, "", "key", transport) == 0
    assert poll_einmal(conn, "http://jf.local", "", transport) == 0
    assert poll_einmal(conn, "", "", transport) == 0
    assert transport.aufgerufen == []


def test_interner_haken_ereignis_lebt_im_katalog():
    """KATALOG-Nagel: das Jellyfin-Ereignis liegt im Melden-Katalog und
    ist von den drei Zulassungs-Ereignissen unterschieden."""
    from app.melden import (EREIGNIS_ANFRAGE_NEU, EREIGNIS_FREIGABE,
                            EREIGNIS_EINLOESUNG)
    assert EREIGNIS_JELLYFIN not in {
        EREIGNIS_ANFRAGE_NEU, EREIGNIS_FREIGABE, EREIGNIS_EINLOESUNG}


# ══════════ T6 Scheibe 3 — Produkttransport + Beat-Anbindung ══════════

def test_http_transport_holt_items_mit_token_header():
    """PRODUKTTRANSPORT-Nagel: echte HTTP-Spur — X-Emby-Token-Header geht
    mit, Items-JSON wird gelesen, HTTP-Fehler schlagen kontrolliert hoch."""
    import http.server
    import threading

    gesehen = {}

    class _JellyfinStub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server-API)
            gesehen["authorization"] = self.headers.get("Authorization")
            körper = json.dumps({"Items": [
                _item("SessionStarted", "2026-12-10T10:29:00.500Z", "Bob"),
            ], "TotalRecordCount": 1}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(körper)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _JellyfinStub)
    dreh = threading.Thread(target=server.serve_forever, daemon=True)
    dreh.start()
    try:
        transport = erzeuge_http_transport("sekret-42")
        items = transport(f"http://127.0.0.1:{server.server_port}/x")
        assert gesehen["authorization"] == 'MediaBrowser Token="sekret-42"', (
            "Der Key geht als Authorization MediaBrowser-Token mit "
            "(Jellyfin-weis proven Form, User-Preflight)")
        assert items[0]["Name"] == "Bob"
    finally:
        server.shutdown()
        server.server_close()


def test_http_transport_parsen_auch_nackte_arrays():
    """NAHTEN-Formen-Nagel (Live-Befund 10.12.): Jellyfin antwortet auf
    /Users mit NAKKTEM ARRAY (kein Items-Wrapper) — derselbe Transport
    dient als Verzeichnislader und muss beide Formen lesen."""
    import http.server
    import threading

    class _ArrayStub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server-API)
            körper = json.dumps([
                {"Id": "u1", "Name": "waltraud"},
            ]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(körper)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ArrayStub)
    dreh = threading.Thread(target=server.serve_forever, daemon=True)
    dreh.start()
    try:
        transport = erzeuge_http_transport("kkk")
        zeilen = transport(f"http://127.0.0.1:{server.server_port}/Users")
        assert zeilen == [{"Id": "u1", "Name": "waltraud"}], (
            "Nackte Arrays werden ohne Wrapper gelesen")
    finally:
        server.shutdown()
        server.server_close()


def test_worker_beat_pollt_jellyfin_und_reiht_ein(tmp_path, monkeypatch):
    """BEAT-Nagel: der MeldenWorker-Beat ruft den Jellyfin-Poll im
    30-s-Takt — erster Beat pollt sofort und reiht ein; ein SOFORT
    zweiter Beat ist taktbewacht (kein Weiterpoll), ein dritter nach
    simuliertem Taktablauf pollt erneut."""
    from app.melden_worker import MeldenWorker

    conn = _frische_db_fuer(tmp_path)
    gerufen = {"n": 0}

    def transport_fabrik(key):
        def transport(url):
            gerufen["n"] += 1
            return [_item("SessionStarted",
                          "2026-12-10T10:%02d:00.000Z" % gerufen["n"],
                          "Waltraud")]
        return transport

    worker = MeldenWorker(
        str(tmp_path / "viewer.sqlite3"),
        # REVIEW 10.12.: die Naht liefert jetzt JellyfinKonfig (NamedTuple,
        # gleitet wie ein 2-Tuple für die Testvergleiche).
        jellyfin_lies_konfig=lambda: JellyfinKonfig("http://jf", "k"),
        jellyfin_transport_fabrik=transport_fabrik)
    try:
        worker._beat(conn)
        assert gerufen["n"] == 1
        zeilen = conn.execute(
            "SELECT COUNT(*) FROM melden_outbox WHERE"
            " ereignis = 'jellyfin_anmeldung'").fetchone()[0]
        assert zeilen == 1, "Ein Beat-Treffer reiht eine Meldung ein"

        worker._beat(conn)
        assert gerufen["n"] == 1, "Innerhalb des 30-s-Takts pollt kein Beat"

        # Takt simuliert abgelaufen:
        worker._jellyfin_zuletzt -= (JELLYFIN_POLL_SEKUNDEN + 1)
        worker._beat(conn)
        assert gerufen["n"] == 2, "Nach Taktablauf pollt der Beat wieder"
    finally:
        conn.close()


def test_worker_default_konfiguration_liest_einstellungen_aus_db(
        tmp_path):
    """CONFIG-Nagel (T7/S2): die Default-Konfigleserin nimmt
    jellyfin_url/jellyfin_api_key aus der Settings-Tabelle EINSTELLUNGEN
    (DIE DB ist die EINZIGE Quelle — gesetzte ENV-Werte sind wittertot,
    geprüft in test_meldungen_panel); leere Ablage bleibt bei zwei
    Leerstrings — Disabled-Vertrag."""
    from app.einstellungen import JELLYFIN_API_KEY, JELLYFIN_URL, setzen
    from app.melden_worker import MeldenWorker

    db_pfad = str(tmp_path / "viewer.sqlite3")
    conn = sqlite3.connect(db_pfad)
    init_database(conn)
    setzen(conn, JELLYFIN_URL, "http://jf.example")
    setzen(conn, JELLYFIN_API_KEY, "kkk")
    conn.commit()
    conn.close()

    worker = MeldenWorker(db_pfad)
    assert worker._lies_jellyfin_konfig() == ("http://jf.example", "kkk")

    leere_conn = sqlite3.connect(str(tmp_path / "leer.sqlite3"))
    init_database(leere_conn)
    leere_conn.commit()
    leere_conn.close()
    nackter_worker = MeldenWorker(str(tmp_path / "leer.sqlite3"))
    assert nackter_worker._lies_jellyfin_konfig() == ("", "")


def _frische_db_fuer(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    init_database(conn)
    return conn
