"""T3 — Melden-Worker: Versand + Retry + Verwerfen (Spec-6c/T3, Ergänzung
10.12. III + T3-Ausführungsverträge).

Naegel an den BINDENDEN Verträgen:
- Ein Sender-Aufruf je Zeile mit ALLEN aufgelösten, deduplizierten
  Nummern; Empfängerauflösung BEIM Versand (NULL/leere Nummern und
  gelöschte User fallen still heraus).
- Erfolg: zustand='versandt', versuche zählt Versuche gesamt.
- Missfolg: Retry-Takt RETRY_MAX=3 / RETRY_SEKUNDEN=60 (benannte
  Konstanten, Q5); beim misslungenen dritten Versuch 'verworfen' +
  Journalzeile MELDEN_VERWORFEN auf ice.melden.
- Leerer auflösbarer Empfangskreis (Auditzeile []) → 'versandt' ohne
  Sender-Ruf (MELDEN_OHNE_EMPFAENGER).
- Unbekanntes Ereignis → 'verworfen' (kein Endlos-Retry auf kaputter
  Zeile).
- Meldungstexte: einzeilige ASCII-Englisch-Literale in app/melden.py
  (nüchtern, informativ — kein Emoji, keine Signaturzeile); der Code
  erscheint ausschließlich bei 'freigabe'.
- Sender-Naht injizierbar (kein echtes Signal in der Suite); der
  Echt-Sender spricht JSON-RPC (method 'send') gegen SIGNAL_RPC_URL
  mit Account aus SIGNAL_ACCOUNT.
"""

import http.server
import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.schema import init_database


def _frische_db(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    init_database(conn)
    return conn


def _satz_benutzer(conn, email, *, admin=False, nummer=None):
    cursor = conn.execute(
        "INSERT INTO users (email, created_at, is_admin, signal_nummer)"
        " VALUES (?, '2026-12-10T08:00:00+00:00', ?, ?)",
        (email, int(admin), nummer),
    )
    return cursor.lastrowid


def _reih_ein(conn, ereignis, parameter):
    """Outbox-Zeile über den ECHTEN T2-Einschub (kein Roh-SQL), committed."""
    from app.melden import reise_ein

    outbox_id = reise_ein(conn, ereignis, parameter)
    conn.commit()
    return outbox_id


def _zeile(conn, outbox_id):
    return conn.execute(
        "SELECT zustand, versuche, naechster_versuch_at, versandt_at,"
        " verworfen_at FROM melden_outbox WHERE id = ?",
        (outbox_id,),
    ).fetchone()


class _AufnehmerSender:
    """Sender-Naht: nimmt Rufe auf, wirft optional einen definierten
    Fehler (Misserfolgspfad), ohne echtes Signal anzurühren."""

    def __init__(self, fehler: Exception | None = None):
        self.rufe: list[tuple[list[str], str]] = []
        self.fehler = fehler

    def __call__(self, nummern, text):
        self.rufe.append((list(nummern), text))
        if self.fehler is not None:
            raise self.fehler


def _verarbeite(conn, sender, jetzt=None):
    from app.melden_worker import verschicke_faellige

    return verschicke_faellige(conn, sender, jetzt=jetzt)


# ── Erfolgsfall + Empfängerauflösung beim Versand ────────────────────────


def test_versand_ruft_sender_einmal_mit_allen_nummern_und_markiert_zeile(
        tmp_path):
    """Erfolgsfall: EIN Sender-Ruf mit den aufgelösten Nummern, Zeile
    'versandt' (versandt_at gesetzt, versuche=1, kein nächster Versuch).
    Der Text ist einzeilig, ASCII (nüchtern, kein Schmuck) und trägt die
    E-Mail, das Gerät und die lokale Uhrzeit — den Code NUR bei
    'freigabe' (er steht hier als Parameter, darf aber im
    Anmelde-Text nicht wieder auftauchen)."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    _satz_benutzer(conn, "besitz@example.org", admin=False,
                   nummer="+4179000220")
    conn.commit()
    outbox_id = _reih_ein(
        conn, "einloesung",
        {"email": "besitz@example.org", "geraet": "Pixel", "code": "abc"})

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    assert len(sender.rufe) == 1, "genau EIN Sender-Ruf je Zeile"
    nummern, text = sender.rufe[0]
    assert nummern == ["+4179000110", "+4179000220"]

    zustand, versuche, naechster, versandt_at, verworfen_at = _zeile(
        conn, outbox_id)
    assert zustand == "versandt"
    assert versuche == 1, "versuche zählt Versuche gesamt"
    assert naechster is None, "kein weiterer Versuch angesetzt"
    assert versandt_at is not None and verworfen_at is None

    # Text-Vertrag: nüchtern, einzeilig, ASCII, Inhalt-only.
    assert isinstance(text, str) and "\n" not in text, (
        "kein Mehrzeiler — keine Signaturzeile")
    assert text.isascii(), "kein Emoji/Unicode-Schmuck in Meldungstexten"
    assert "besitz@example.org" in text
    assert "Pixel" in text
    assert "abc" not in text, (
        "der Code erscheint ausschließlich bei 'freigabe'")
    assert __import__("re").search(r"\(\d\d:\d\d\)", text), (
        "lokale Uhrzeit (HH:MM) des Ereignisses im Text")


def test_stumme_leere_und_tote_empfaenger_fallen_still_heraus(tmp_path):
    """Auflösung BEIM Versand: NULL-Nummer, Trim-leere Nummer und eine
    inzwischen gelöschte User-Id im Empfänger-Array stoßen KEINEN Ruf
    an; eine doppelt genannte Nummer geht genau EINMAL raus."""
    conn = _frische_db(tmp_path)
    chef = _satz_benutzer(conn, "chef@example.org", admin=True,
                          nummer="+4179000110")
    _satz_benutzer(conn, "stumm@example.org", admin=True, nummer=None)
    _satz_benutzer(conn, "leer@example.org", admin=True, nummer="   ")
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu",
                          {"email": "neu@example.org"})
    # Handnacharbeit der Arrays (Konstellation, die reise_ein so nie
    # einreiht — genau deshalb NICHT Teil des T2-Vertrags): tote Id +
    # Doppelnummer, um die Versandseitige Bereinigung zu nageln.
    conn.execute(
        "UPDATE melden_outbox SET empfaenger = ? WHERE id = ?",
        (json.dumps([chef, 424242, chef]), outbox_id),
    )
    conn.commit()

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    assert len(sender.rufe) == 1
    nummern, _ = sender.rufe[0]
    assert nummern == ["+4179000110"], (
        "nur belastbare Nummern, Duplikate einmal")


def test_leerer_kreis_geht_ohne_sender_ruf_auf_versandt(tmp_path):
    """Die reine Auditzeile (Empfänger []) wird OHNE Sender-Ruf
    geschlossen: zustand='versandt', versandt_at gesetzt — keine
    Zombie-Zeile im Wartezimmer."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "stumm@example.org", admin=True, nummer=None)
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu",
                          {"email": "audit@example.org"})

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    assert sender.rufe == []
    zustand, versuche, _, versandt_at, _ = _zeile(conn, outbox_id)
    assert zustand == "versandt" and versandt_at is not None


# ── Retry-Takt (Q5: 3 Versuche, 60 s Abstand) ────────────────────────────


def test_missfolg_setzt_versuche_und_naechsten_versuch_genau_60s(tmp_path):
    """Erster Missfolg: Zeile bleibt 'wartend', versuche=1,
    naechster_versuch_at GENAU RETRY_SEKUNDEN später (dasselbe
    isoformat-Zwilling wie die Produktion); sie wird vor diesem Termin
    NICHT erneut behandelt."""
    from app.melden_worker import MELDEN_RETRY_SEKUNDEN

    assert MELDEN_RETRY_SEKUNDEN == 60, "Q5: Abstand 60 s (Konstante)"

    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu",
                          {"email": "x@example.org"})

    moment = datetime.now(timezone.utc).isoformat()
    sender = _AufnehmerSender(fehler=RuntimeError("daemon tot"))
    _verarbeite(conn, sender, jetzt=moment)

    zustand, versuche, naechster, versandt_at, _ = _zeile(conn, outbox_id)
    assert zustand == "wartend" and versuche == 1
    assert versandt_at is None
    delta = (datetime.fromisoformat(naechster)
             - datetime.fromisoformat(moment))
    assert delta == timedelta(seconds=60), (
        "naechster_versuch_at = genau RETRY_SEKUNDEN nach dem Moment")

    # Vor dem Termin ruht die Zeile: derselbe Moment erneut → nichts.
    anzahl_vorher = len(sender.rufe)
    _verarbeite(conn, sender, jetzt=moment)
    assert len(sender.rufe) == anzahl_vorher
    assert _zeile(conn, outbox_id)[1] == 1


def test_dritter_missfolg_verwirft_zeile_mit_journalzeile(
        tmp_path, caplog):
    """Nach RETRY_MAX misslungenen Versuchen: zustand='verworfen',
    verworfen_at gesetzt, Journalzeile MELDEN_VERWORFEN auf ice.melden
    (Q5: 'verwerfen + Journal-Eintrag')."""
    from app.melden_worker import MELDEN_RETRY_MAX

    assert MELDEN_RETRY_MAX == 3, "Q5: höchstens 3 Versuche (Konstante)"

    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu",
                          {"email": "x@example.org"})
    # Zwei Fehlschläge liegen hinter der Zeile (Boot-Überleben: die
    # Row trägt ihren Stand selbst, kein Prozessgedächtnis nötig).
    conn.execute(
        "UPDATE melden_outbox SET versuche = 2 WHERE id = ?",
        (outbox_id,))
    conn.commit()

    sender = _AufnehmerSender(fehler=RuntimeError("daemon tot"))
    with caplog.at_level(logging.WARNING, logger="ice.melden"):
        _verarbeite(conn, sender)

    zustand, versuche, _, _, verworfen_at = _zeile(conn, outbox_id)
    assert zustand == "verworfen"
    assert versuche == 3 and verworfen_at is not None
    assert any("MELDEN_VERWORFEN" in rekord.getMessage()
               for rekord in caplog.records), (
        "Journal-Eintrag auf ice.melden beim Verwerfen")


def test_erfolg_nach_zwei_missfolgen_zaehlt_versuche_gesamt(tmp_path):
    """Ein am dritten Anlauf glückender Versand schließt als 'versandt'
    mit versuche=3 — der Zähler kennt kein Zurückrollen."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu",
                          {"email": "x@example.org"})
    conn.execute("UPDATE melden_outbox SET versuche = 2 WHERE id = ?",
                 (outbox_id,))
    conn.commit()

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    zustand, versuche, _, versandt_at, verworfen_at = _zeile(
        conn, outbox_id)
    assert zustand == "versandt"
    assert versuche == 3
    assert versandt_at is not None and verworfen_at is None


# ── Kaputte Zeile + Textkatalog ──────────────────────────────────────────


def test_unbekanntes_ereignis_wird_verworfen_ohne_endlos_retry(
        tmp_path, caplog):
    """Ein Ereignis ohne Katalog-Eintrag rendert keinen Text → die Zeile
    wird verworfen (Journal), statt ewig zu pendeln; der Sender wird
    nie angerührt."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    outbox_id = _reih_ein(conn, "kauderwelsch",
                          {"email": "x@example.org"})

    sender = _AufnehmerSender()
    with caplog.at_level(logging.WARNING, logger="ice.melden"):
        _verarbeite(conn, sender)

    assert sender.rufe == []
    zustand, _, _, _, verworfen_at = _zeile(conn, outbox_id)
    assert zustand == "verworfen" and verworfen_at is not None
    assert any("MELDEN_VERWORFEN" in rekord.getMessage()
               for rekord in caplog.records)


def test_textkatalog_liefert_die_spec_literal_nuechtern(tmp_path):
    """Die drei Texte als wörtliche englische Einzeiler (Spec,
    T3-Ausführungsverträge); unbekanntes Ereignis = KeyError."""
    from app.melden import melde_text

    assert melde_text(
        "anfrage_neu", {"email": "a@b.c"}, "08:15"
    ) == "New access request: a@b.c (08:15)."
    assert melde_text(
        "freigabe", {"email": "a@b.c", "code": "AB12CD34EF56GH78"},
        "08:15"
    ) == "Access granted: a@b.c. Invitation code: AB12CD34EF56GH78"
    assert melde_text(
        "einloesung", {"email": "a@b.c", "geraet": "Pixel"}, "08:15"
    ) == "Signed in: a@b.c via Pixel (08:15)."
    # Fehlender Pflicht-Platzhalter → KeyError (Verwerfen-Pfad statt
    # irreführender Lücke wie „via -“ bei den Admins), unbekanntes
    # Ereignis ebenfalls.
    with pytest.raises(KeyError):
        melde_text("einloesung", {"email": "a@b.c"}, "08:15")
    with pytest.raises(KeyError):
        melde_text("kauderwelsch", {"email": "a@b.c"}, "08:15")


def test_giftzeile_blockiert_nicht_die_charge(tmp_path):
    """Eine Zeile mit kaputtem Empfänger-JSON wird verworfen
    (grund=text_mangelhaft), und die gesunden nachfolgenden Zeilen der
    Charge werden dennoch behandelt — eine einzige Giftzeile stockt
    weder Beat noch Queue (LIMIT-Selection nach id!)."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    gift = _reih_ein(conn, "anfrage_neu", {"email": "gift@example.org"})
    gesund = _reih_ein(conn, "anfrage_neu", {"email": "heil@example.org"})
    conn.execute(
        "UPDATE melden_outbox SET empfaenger = '{kaputt' WHERE id = ?",
        (gift,))
    conn.commit()

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    assert len(sender.rufe) == 1, "Gesundzeile wird trotzdem versandt"
    assert "heil@example.org" in sender.rufe[0][1]
    gift_zeile = _zeile(conn, gift)
    assert gift_zeile[0] == "verworfen" and gift_zeile[4] is not None
    gesund_zeile = _zeile(conn, gesund)
    assert gesund_zeile[0] == "versandt" and gesund_zeile[3] is not None
    # Kein Sendeversuch an der Giftzeile: der Versuchszähler bleibt unberührt.
    assert gift_zeile[1] == 0


def test_defektes_parameter_json_wird_auch_verworfen(tmp_path):
    """Auch kaputtes PARAMETER-JSON (nicht nur Empfänger-JSON) führt in
    den Verwerfen-Pfad — der Fangkorb umschließt beide Lesungen und das
    Textrendering gemeinsam."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True,
                   nummer="+4179000110")
    conn.commit()
    outbox_id = _reih_ein(conn, "anfrage_neu", {"email": "x@example.org"})
    conn.execute(
        "UPDATE melden_outbox SET parameter = 'nicht-json' WHERE id = ?",
        (outbox_id,))
    conn.commit()

    sender = _AufnehmerSender()
    _verarbeite(conn, sender)

    assert sender.rufe == []
    zustand, versuche, _, _, verworfen_at = _zeile(conn, outbox_id)
    assert zustand == "verworfen" and verworfen_at is not None
    assert versuche == 0


# ── Lebensspanne + Echt-Sender-Protokoll ─────────────────────────────────


def test_lifespan_montiert_und_demontiert_den_arbeiter(tmp_path):
    """Der Worker startet als Daemon im Lifespan-Hook (Muster
    MedienWatcher) und stoppt sauber beim Herunterfahren — kein
    Thread-Leak zwischen Kontexten."""
    from app.config import Settings
    from app.main import create_app

    cfg = Settings(media_path=str(tmp_path / "medien"),
                   db_path=str(tmp_path / "viewer.sqlite3"))
    app = create_app(cfg)

    with TestClient(app) as client:
        arbeiter = getattr(app.state, "melden_worker", None)
        assert arbeiter is not None, (
            "Lifespan montiert den Melden-Worker (app.state)")
        assert arbeiter.laeuft()
        assert client.get("/healthz").status_code == 200
    assert not arbeiter.laeuft(), "sauberer Stop beim Shutdown"

    # Zweiter Zyklus im selben Prozess: kein Doppelmontieren-Leak.
    with TestClient(app):
        assert arbeiter.laeuft()
    assert not arbeiter.laeuft()


class _JsonRpcStub(http.server.BaseHTTPRequestHandler):
    """Nimmt EINEN JSON-RPC-Post an und antwortet auf die Server-
    Instanz hinterlegte Antwort (kassiert Kopf + Nutzlast)."""

    def do_POST(self):  # noqa: N802 (Bibliotheksvorgabe)
        laenge = int(self.headers.get("Content-Length", "0"))
        nutzlast = json.loads(self.rfile.read(laenge))
        with self.server.kassier_lock:
            self.server.kassiert.append((dict(self.headers), nutzlast))
        koerper = json.dumps(self.server.antwort).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(koerper)))
        self.end_headers()
        self.wfile.write(koerper)

    def log_message(self, format, *args):  # noqa: A002
        pass  # kein Suite-Lärm


def _stub_server(antwort):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _JsonRpcStub)
    server.kassiert = []
    server.kassier_lock = threading.Lock()
    server.antwort = antwort
    dreher = threading.Thread(target=server.serve_forever, daemon=True)
    dreher.start()
    return server


def test_echt_sender_spricht_json_rpc_send(tmp_path):
    """Der Echt-Sender packt method='send' mit account/recipients/
    message in den JSON-RPC-Umschlag gegen SIGNAL_RPC_URL und liest die
    Erfolgshülle; eine Error-Hülle wirft (Retry-Pfad übernimmt)."""
    from app.melden_worker import SIGNAL_RPC_URL

    assert SIGNAL_RPC_URL == "http://127.0.0.1:8099/api/v1/rpc"

    server = _stub_server({"jsonrpc": "2.0", "id": 1,
                           "result": {"timestamp": 1}})
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/v1/rpc"
        from app.melden_worker import signal_rpc_sender

        signal_rpc_sender(["+4179000110"], "Signed in: a@b.c.",
                          url=url, konto="+4199000111")
        with server.kassier_lock:
            kopf, nutzlast = server.kassiert[0]
        assert kopf.get("Content-Type") == "application/json"
        assert nutzlast["jsonrpc"] == "2.0"
        assert nutzlast["method"] == "send"
        assert nutzlast["params"]["account"] == "+4199000111"
        assert nutzlast["params"]["recipients"] == ["+4179000110"]
        assert nutzlast["params"]["message"] == "Signed in: a@b.c."
    finally:
        server.shutdown()
        server.server_close()


def test_echt_sender_error_huelle_und_fehlender_account_misslingen(
        tmp_path, monkeypatch):
    """Error-Hülle vom Daemon und ein fehlender/leerer SIGNAL_ACCOUNT
    werfen beide (Sender misslingt vertragsgemäß → Retry-/Verwerfen-
    Pfad, ganz normal)."""
    from app.melden_worker import signal_rpc_sender

    server = _stub_server({"jsonrpc": "2.0", "id": 1,
                           "error": {"code": -1, "message": "boom"}})
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/v1/rpc"
        with pytest.raises(RuntimeError):
            signal_rpc_sender(["+4179000110"], "Text", url=url,
                              konto="+4199000111")
    finally:
        server.shutdown()
        server.server_close()

    # Hüllenbruch: 200 OHNE 'error', aber auch ohne 'result' — zählt
    # als Missfolg (Review 10.12.: Journal bleibt Wahrheit).
    huellen_stub = _stub_server({"jsonrpc": "2.0", "id": 1})
    try:
        url = f"http://127.0.0.1:{huellen_stub.server_port}/api/v1/rpc"
        with pytest.raises(RuntimeError):
            signal_rpc_sender(["+4179000110"], "Text", url=url,
                              konto="+4199000111")
    finally:
        huellen_stub.shutdown()
        huellen_stub.server_close()

    monkeypatch.delenv("SIGNAL_ACCOUNT", raising=False)
    with pytest.raises(RuntimeError):
        signal_rpc_sender(["+4179000110"], "Text",
                          url="http://127.0.0.1:1/", konto="")
