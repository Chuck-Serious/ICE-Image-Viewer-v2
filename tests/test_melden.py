"""T2 — Melden-Fundament (Spec-6c-Ergänzung 10.12. III).

Naegel an den BINDENDEN Verträgen: Outbox-Postalium + Index (eine
Migration, der T3-Worker füttert nur), users.signal_nummer, und der
reise_ein-Vertrag (synchrones Micro-DML OHNE Eigen-Commit, 60-s-Dedupe
pro Ereignis + Parameterinhalt, Treffer = None ohne Schreiben,
Empfänger je Zeile als JSON-Array user_ids: Admins mit signal_nummer,
bei 'einloesung' ZUSÄTZLICH der Gerätebesitzer — falls er eine Nummer
hat, sonst still übersprungen).
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from app.melden import melde_text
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


# ── Migration: Outbox-Postalium + Index ──────────────────────────────────

_OUTBOX_SPALTEN = {
    "id", "ereignis", "empfaenger", "parameter", "erstellt_at",
    "zustand", "versuche", "naechster_versuch_at", "versandt_at",
    "verworfen_at",
}


def test_outbox_postalium_komplett_und_idempotent(tmp_path):
    """Spec 10.12. III: das VERSAND-Postalium steht EINSTIG (der T3-Worker
    rüstet NIE nach), und der Zweitlauf der Migration bleibt still."""
    conn = _frische_db(tmp_path)
    spalten = {zeile[1] for zeile in conn.execute(
        "PRAGMA table_info(melden_outbox)")}
    assert _OUTBOX_SPALTEN <= spalten, (
        f"Postalium unvollständig: es fehlen {_OUTBOX_SPALTEN - spalten}")

    # DEFAULT-Zustände: neu eingereiht heißt 'wartend', 0 Versuche.
    conn.commit()

    init_database(conn)  # Zweitlauf: keine Exception, keine Duplikate
    # Zugriffspruefung ueber die Index-SPALten (der Name luegt nie, ist
    # aber auch kein Vertrag): (zustand, naechster_versuch_at) muss als
    # Praefix eines Outbox-Indexes existieren.
    for indexname in (zeile[1] for zeile in
                      conn.execute("PRAGMA index_list(melden_outbox)")):
        spalten = [zeile[2] for zeile in
                   conn.execute(f"PRAGMA index_info({indexname})")]
        if spalten[:2] == ["zustand", "naechster_versuch_at"]:
            break
    else:
        raise AssertionError(
            "Dem T3-Worker fehlt der Zugriffspfad (zustand, "
            "naechster_versuch_at)")


def test_users_signal_nummer_datenerhaltend_idempotent(tmp_path):
    """users.signal_nummer (TEXT, NULL = keine Nummer): Bestandszeile
    bleibt unangetastet, Zweitlauf erzeugt keine Duplikatspalte."""
    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "bestand@example.org")
    conn.commit()
    vor = dict(zip(
        [zeile[1] for zeile in conn.execute("PRAGMA table_info(users)")],
        conn.execute("SELECT * FROM users WHERE email = ?",
                     ("bestand@example.org",)).fetchone(),
    ))

    init_database(conn)
    init_database(conn)

    spalten = [zeile[1] for zeile in conn.execute("PRAGMA table_info(users)")]
    assert spalten.count("signal_nummer") == 1, (
        "Zweitlauf darf die Spalte nicht vervielfältigen")
    nach = dict(zip(spalten, conn.execute(
        "SELECT * FROM users WHERE email = ?",
        ("bestand@example.org",)).fetchone()))
    vor.pop("signal_nummer", None)
    nach.pop("signal_nummer")
    assert vor == nach, "Bestandszeile wurde von der Migration verändert"


# ── reise_ein-Vertrag ────────────────────────────────────────────────────

def test_reise_ein_reiht_wartende_zeile_mit_admin_empfaengern_ein(tmp_path):
    """Erfolgsfall: Micro-DML OHNE Eigen-Commit (außen bleibt bis zum
   Aufrufer-Commit nichts sichtbar), Empfänger = alle Admins mit Nummer,
    Zeile 'wartend' mit 0 Versuchen, Rückgabe = Outbox-Id."""
    from app.melden import EREIGNIS_ANFRAGE_NEU, reise_ein

    conn = _frische_db(tmp_path)
    admin_mit = _satz_benutzer(conn, "chef@example.org",
                               admin=True, nummer="+4179000001")
    _satz_benutzer(conn, "chef-ohne@example.org", admin=True, nummer=None)
    _satz_benutzer(conn, "normale@example.org", admin=False,
                   nummer="+4179000002")
    conn.commit()

    outbox_id = reise_ein(conn, EREIGNIS_ANFRAGE_NEU,
                          {"email": "NEU@example.org "})

    assert isinstance(outbox_id, int)
    # Außenfläche vor dem Fremd-Commit: noch KEINE Zeile sichtbar.
    fremd = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    assert fremd.execute(
        "SELECT COUNT(*) FROM melden_outbox").fetchone()[0] == 0, (
        "reise_ein darfers keinen Eigen-Commit machen — die Zeile gehört "
        "in die bestehende Endpunkt-Transaktion")
    fremd.close()

    conn.commit()
    zeile = conn.execute(
        "SELECT ereignis, empfaenger, parameter, zustand, versuche"
        " FROM melden_outbox WHERE id = ?", (outbox_id,)).fetchone()
    assert zeile[0] == "anfrage_neu"
    assert json.loads(zeile[1]) == [admin_mit], (
        "Empfänger sind genau die Admins MIT signal_nummer")
    assert json.loads(zeile[2])["email"] == "neu@example.org", (
        "Die E-Mail wird normalisiert (trim + lower) eingereiht")
    assert zeile[3] == "wartend" and zeile[4] == 0


def test_reise_ein_dedupe_innerhalb_60_sekunden_kein_zweites_schreiben(
        tmp_path):
    """60-s-Fenster pro Ereignis + Parameterinhalt: Wiederholungsaufruf
    liefert None und schreibt NICHTS; außerhalb des Fensters (Zeile mit
    erstellt_at 61 s zurück) darf derselbe Anlass neu eingereiht werden."""
    from app.melden import DEDUPE_FENSTER_SEKUNDEN, reise_ein

    assert DEDUPE_FENSTER_SEKUNDEN == 60, (
        "Spec-Parameter: das Dedupe-Fenster ist eine benannte 60er-Konstante")

    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True, nummer="+41")
    conn.commit()

    erster = reise_ein(conn, "einloesung",
                       {"email": "x@example.org", "geraet": "Handy"})
    zweiter = reise_ein(conn, "einloesung",
                        {"email": "x@example.org", "geraet": "Handy"})
    assert zweiter is None, "Dedupe-Treffer = None"
    assert conn.execute("SELECT COUNT(*) FROM melden_outbox"
                        ).fetchone()[0] == 1, "Dedupe-Treffer schreibt nicht"

    # T4-Auslegung: geraet ist METRIK, nicht Anlass-Identität — derselbe
    # Anlass (E-Mail) mit anderem Label binnen 60 s bleibt stumm (das ist
    # der Cross-Hook-Fall redeem→autologin im echten Ablauf).
    tablet = reise_ein(conn, "einloesung",
                       {"email": "x@example.org", "geraet": "Tablet"})
    assert tablet is None, (
        "Geraetelabel darf die Dedupe-Identitaet nicht sprengen")

    # Anders Parametrisierung = anderer Anlass, kein Treffer: die
    # Identität trägt der Parameter-KERN (freigabe: der Code); ein
    # anderer Code ist eine andere Freigabe.
    freigabe_a = reise_ein(conn, "freigabe",
                           {"email": "x@example.org", "code": "aaa111"})
    freigabe_b = reise_ein(conn, "freigabe",
                           {"email": "x@example.org", "code": "bbb222"})
    assert isinstance(freigabe_a, int) and isinstance(freigabe_b, int) \
        and freigabe_a != freigabe_b, (
        "Der Parameter-KERN bleibt dedupe-wirksam (anderer Code = "
        "anderer Anlass)")
    # Altes Fenster: Zeile außerhalb der 60 s darf wieder zählen — der
    # Seed benutzt DASSELBE isoformat wie die Produktion (kein
    # SQLite-datetime-Kreuzformat, sonst bewiese der Test nur die
    # Lexikalik zweier Formate, nicht die Fensterlogik).
    alt = (datetime.now(timezone.utc)
           - timedelta(seconds=61)).isoformat()
    conn.execute(
        "UPDATE melden_outbox SET erstellt_at = ?, parameter = ?"
        " WHERE id = ?",
        (alt,
         json.dumps({"email": "x@example.org", "geraet": "Handy"},
                    sort_keys=True, ensure_ascii=False), erster),
    )
    conn.commit()
    wieder = reise_ein(conn, "einloesung",
                       {"email": "x@example.org", "geraet": "Handy"})
    assert isinstance(wieder, int) and wieder != erster, (
        "Außerhalb des 60-s-Fensters ist derselbe Anlass wieder erlaubt")


def test_einloesung_ergaenzt_besitzer_nur_mit_nummer(tmp_path):
    """Bei 'einloesung' bekommt ZUSÄTZLICH der Gerätebesitzer die Meldung —
    nur wenn ER eine signal_nummer hat (sonst still übersprungen, kein
    Fehler); Admin-Besitzer erscheinen NICHT doppelt."""
    from app.melden import EREIGNIS_EINLOESUNG, reise_ein

    conn = _frische_db(tmp_path)
    chef = _satz_benutzer(conn, "chef@example.org", admin=True, nummer="+41")
    besitzer = _satz_benutzer(conn, "besitz@example.org", admin=False,
                              nummer="+4179999999")
    conn.commit()

    outbox_id = reise_ein(conn, EREIGNIS_EINLOESUNG,
                          {"email": "besitz@example.org", "code": "abc"})
    empfaenger = json.loads(conn.execute(
        "SELECT empfaenger FROM melden_outbox WHERE id = ?",
        (outbox_id,)).fetchone()[0])
    assert empfaenger == [chef, besitzer], (
        "Admins zuerst, Besitzer ergänzt, keine Duplikate")

    stummer = _satz_benutzer(conn, "stumm@example.org", admin=False,
                             nummer=None)
    conn.commit()
    outbox_id = reise_ein(conn, EREIGNIS_EINLOESUNG,
                          {"email": "stumm@example.org", "code": "abc"})
    empfaenger = json.loads(conn.execute(
        "SELECT empfaenger FROM melden_outbox WHERE id = ?",
        (outbox_id,)).fetchone()[0])
    assert empfaenger == [chef], (
        "Der stumme Besitzer taucht NICHT auf (keine Nummer); der"
        " Empfängerkreis besteht nur aus den Admins mit Nummer")

    # Besitzer, der zugleich Admin ist: eine Id, nicht zwei.
    chef_id = reise_ein(conn, EREIGNIS_EINLOESUNG,
                        {"email": "chef@example.org", "code": "abc"})
    empfaenger = json.loads(conn.execute(
        "SELECT empfaenger FROM melden_outbox WHERE id = ?",
        (chef_id,)).fetchone()[0])
    assert empfaenger == [chef]


def test_leerer_empfaengerkreis_schreibt_trotzdem_auditzeile(tmp_path):
    """Kein Admin mit Nummer (Brandneu-Installation): die Zeile bleibt
    als Audit-Spur bestehen, Empfänger-Array leer — der T3-Worker überspringt
    sie dann natürlich."""
    from app.melden import EREIGNIS_FREIGABE, reise_ein

    conn = _frische_db(tmp_path)
    _satz_benutzer(conn, "chef@example.org", admin=True, nummer=None)
    conn.commit()

    outbox_id = reise_ein(conn, EREIGNIS_FREIGABE,
                          {"email": "neu@example.org", "code": "xyz"})
    assert isinstance(outbox_id, int)
    empfaenger = json.loads(conn.execute(
        "SELECT empfaenger FROM melden_outbox WHERE id = ?",
        (outbox_id,)).fetchone()[0])
    assert empfaenger == []


def test_geraet_label_steuerzeichen_werden_geglättet(tmp_path):
    """REVIEW-Nagel (Standards-Runde 10.12., URTEIL): payload.label ist
    FREIE CLIENT-EINGABE — ein Mehrzeilen-/Control-Zeichen-Label darf den
    einzeiligen ASCII-Meldungsvertrag nicht sprengen (sonst textet ein
    Angreifer die Admin-Meldung um)."""
    from app.melden import EREIGNIS_EINLOESUNG, reise_ein

    conn = _frische_db(tmp_path)
    reise_ein(conn, EREIGNIS_EINLOESUNG,
              {"email": "x@example.org",
               "geraet": "b\u00f6sesGer\u00e4t\r\nBetreff: PWN\u0007"})
    parameter = json.loads(conn.execute(
        "SELECT parameter FROM melden_outbox").fetchone()[0])
    label = parameter["geraet"]
    assert "\r" not in label and "\n" not in label and "\u0007" not in label, (
        "Steuerzeichen kommen NICHT in die Outbox-Zeile")
    text = melde_text(EREIGNIS_EINLOESUNG, parameter, "10:00")
    assert len(text.splitlines()) == 1, (
        "Die gerenderte Meldung bleibt EINzeilig")


def test_dedupe_scan_ueberspringt_unlesbare_bestandszeile(tmp_path):
    """REVIEW-Nagel (Standards-Runde 10.12., NOTE): eine handverletzte
    parameter-Zeile im 60-s-Fenster darf KEINE spätere Hook-Transaktion
    (redeem/freigabe/antrag) mit ValueError erschiessen — der Scan
    springt still über sie (dieselbe Defensive, die der Worker für
    Gift-Zeilen hat, symmetrisch gemacht)."""
    from app.melden import EREIGNIS_FREIGABE, reise_ein

    conn = _frische_db(tmp_path)
    conn.execute(
        "INSERT INTO melden_outbox (ereignis, empfaenger, parameter,"
        " erstellt_at) VALUES ('einloesung', '[]', '{kaputtes json', ?)",
        ((datetime.now(timezone.utc)
          - timedelta(seconds=10)).isoformat(),))
    conn.commit()

    outbox_id = reise_ein(conn, EREIGNIS_FREIGABE,
                          {"email": "x@example.org", "code": "abc"})
    assert isinstance(outbox_id, int), (
        "Die kaputte Bestandszeile blockiert das Einreihen nicht")
