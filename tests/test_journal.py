"""T7/S6b — Journal-Backend (Spec-6c T7-Ausführungsnachträge, bindend).

Bindender Vertrag (Spec 6c, Grill-Runde 2):
- NEUE Tabelle ``journal`` (id, zeit_utc, quelle CHECK in
  ('rescan','outbox','nachtlauf','admin'), text, details_json NULL),
  im Hausemuster IDEMPOTENT (init_database kann wiederholt laufen).
- Schreiber V1 (vier Kategorien): A) Rescan-Läufe mit SUMMEN
  (added/updated/deleted_soft — KEINE Pfadlisten, KEINE
  Verschiebungs-Erkennung im Scankern) am COLLECTIVE-Knoten
  guarded_rescan; B) Outbox-Übergänge (eingereiht/versandt/
  verworfen) in der Melden-Naht; C) Nachtlauf/Pflege-Stati im
  nächtlichen Rescan-CLI; D) Admin-Aktionen im Panel (Freigabe,
  Sperren, Löschen, Flags, Nummern, Konfiguration-Speichern).
- RETENTION: der Nachtlauf rotiert auf 30 Tage STANDARD, konfigurierbar
  über ``einstellungen`` (Key ``journal_retention_tage``).
- PANEL-ENDPUNKT: GET /admin/journal (quelle-Filter, Limit 100 Default,
  Max 200, Offset für Mehr-laden), Session-Gate wie die übrigen Panel-
  AJAX-Endpoints (404-Konvention).
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from test_admin_panel import als_angemeldet, baue_app

from app.journal import (
    journalisiere,
    lese_journal,
    rotiere_journal,
)
from app.schema import init_database


@pytest.fixture()
def frische_db():
    """Junge In-Memory-DB mit vollem Schema (Hausemuster-Init)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_database(conn)
    return conn


@pytest.fixture()
def client(tmp_path):
    """Panel-Client mit isolierter DB; führt den DB-Pfad mit (Seeding)."""
    with baue_app(tmp_path) as aktiver_client:
        aktiver_client.db_pfad = str(tmp_path / "viewer.sqlite3")
        yield aktiver_client


# ── Schema: Tabelle + CHECK + Idempotenz ─────────────────────────────────


def test_journal_tabelle_check_und_idempotenz(frische_db):
    """Die Tabelle existiert nach init_database; die quelle-CHECK-Zwangsjacke
    verwirft fremde Quellen (IntegrityError); ein ZWEITER init_database-Lauf
    scheitert nicht (Hausemuster) und verliert keine Zeilen."""
    spalten = {zeile["name"] for zeile in
               frische_db.execute("PRAGMA table_info(journal)")}
    assert {"id", "zeit_utc", "quelle", "text", "details_json"} <= spalten

    journalisiere(frische_db, "rescan", "erster Eintrag")
    init_database(frische_db)  # zweiter Lauf — idempotent
    assert lese_journal(frische_db)["eintraege"][0]["text"] == \
        "erster Eintrag"

    # App-Schicht: journalisiere wehrt fremde Quellen ab (ValueError);
    # DDL-Schicht: die CHECK-Zwangsjacke verwirft per SQL-Insert ebenso
    # (beide Jacken hängen am gleichen Tupel, QUELLEN ↔ DDL):
    with pytest.raises(ValueError):
        journalisiere(frische_db, "journalctl", "unbekannte Quelle")
    with pytest.raises(sqlite3.IntegrityError):
        frische_db.execute(
            "INSERT INTO journal (zeit_utc, quelle, text)"
            " VALUES ('2026-12-10T19:00:00+00:00', 'journalctl', 'x')")


def test_zeit_utc_default_und_details_json_rundtransport(frische_db):
    """zeit_utc wird serverseitig auf UTC-ISO gesetzt (kein leeres Feld),
    details nimmt ein Dict und kommt identisch zurück (JSON-Rundtrip);
    details=None bleibt NULL → im Leser None."""
    journalisiere(frische_db, "outbox", "ohne Details")
    journalisiere(frische_db, "admin", "mit Details",
                  details={"aktion": "freigabe", "email": "a@b.c"})
    eintraege = lese_journal(frische_db)["eintraege"]
    neueste, aeltere = eintraege[0], eintraege[1]
    assert neueste["details"] == {"aktion": "freigabe", "email": "a@b.c"}
    datetime.fromisoformat(neueste["zeit_utc"])
    assert aeltere["details"] is None


# ── Lesen: Ordnung, Limit, Offset, Filter ─────────────────────────────────


def test_lese_journal_ordnung_limit_offset_filter(frische_db):
    """DESC-Ordnung (neueste zuerst); limit/offset paginieren stabil
    (Seite 2 schließt ohne Doppel direkt an); der quelle-Filter
    schneidet die Menge ein (Validierung schon am CHECK passiert)."""
    basis = datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)
    for i in range(7):
        frische_db.execute(
            "INSERT INTO journal (zeit_utc, quelle, text) VALUES (?, ?, ?)",
            ((basis + timedelta(seconds=i)).isoformat(),
             "admin" if i % 2 else "outbox", f"E{i}"),
        )
    frische_db.commit()

    alles = lese_journal(frische_db, limit=10)["eintraege"]
    texte = [e["text"] for e in alles]
    assert set(texte) == {f"E{i}" for i in range(7)}
    ids = [e["id"] for e in alles]
    assert ids == sorted(ids, reverse=True), (
        "Journal lest nicht neueste-zuerst")

    seite = lese_journal(frische_db, limit=3, offset=3)["eintraege"]
    assert len(seite) == 3
    assert not set(e["id"] for e in seite) & set(ids[:3]), (
        "Offset-Pagination überlappt die erste Seite")

    gefiltert = lese_journal(frische_db, quelle="outbox",
                             limit=10)["eintraege"]
    assert gefiltert and all(e["quelle"] == "outbox" for e in gefiltert)


# ── Retention: Rotieren nach journal_retention_tage ───────────────────────


def test_rotiere_journal_standard_und_konfiguration(frische_db):
    """Standard-Vertrag: ohne Konfiguration rotiert rotiere_journal auf
    30 Tage; mit einstellungen-Key journal_retention_tage=7
    sterben 8-Tage-Zeilen. Rückgabe = Anzahl gelöschter Zeilen."""
    jetzt = datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)

    def einfuegen(alter_tage: int) -> None:
        frische_db.execute(
            "INSERT INTO journal (zeit_utc, quelle, text) VALUES (?, ?, ?)",
            ((jetzt - timedelta(days=alter_tage)).isoformat(),
             "nachtlauf", f"Alter {alter_tage}d"))

    for alter in (1, 29, 31, 40):
        einfuegen(alter)
    frische_db.commit()

    # Ohne Konfiguration: Standard 30 Tage.
    geschlachtet = rotiere_journal(frische_db, jetzt=jetzt.isoformat())
    assert geschlachtet == 2, "Standard-Retention (30 Tage) verletzt"
    uebrig = {zeile["text"] for zeile in frische_db.execute(
        "SELECT text FROM journal")}
    assert uebrig == {"Alter 1d", "Alter 29d"}

    # Mit Konfiguration: journal_retention_tage = 7 — jetzt fallen auch
    # die 29-Tage-Zeile (Rest vom Standardlauf) und die frische 8-Tage-
    # Zeile; 1d und 2d bleiben.
    frische_db.execute(
        "INSERT INTO einstellungen (key, wert)"
        " VALUES ('journal_retention_tage', '7')")
    einfuegen(8)
    einfuegen(2)
    frische_db.commit()
    assert rotiere_journal(frische_db, jetzt=jetzt.isoformat()) == 2
    uebrig2 = {zeile["text"] for zeile in frische_db.execute(
        "SELECT text FROM journal")}
    assert uebrig2 == {"Alter 1d", "Alter 2d"}


def test_rotiere_journal_schrottige_konfiguration_faellt_auf_standard(
        frische_db):
    """Unparsebare/Unsinn-Werte (abc, 0) kippen die Rotation nicht:
    Standard 30 Tage greift statt zu kippen (robustes Fallback-Muster
    wie im Einstellungen-Leser)."""
    jetzt = datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc)
    frische_db.execute(
        "INSERT INTO journal (zeit_utc, quelle, text) VALUES (?, ?, ?)",
        ((jetzt - timedelta(days=45)).isoformat(), "nachtlauf", "alt"))
    frische_db.execute(
        "INSERT INTO einstellungen (key, wert)"
        " VALUES ('journal_retention_tage', 'abc')")
    frische_db.commit()
    assert rotiere_journal(frische_db, jetzt=jetzt.isoformat()) == 1


# ── Endpunkt: GET /admin/journal (Panel-Gate 404-Konvention) ──────────────


def test_admin_journal_endpoint_filter_und_pagination(client):
    """GET /admin/journal: Admin-Session erhält Einträge (DESC),
    quelle-Parameter filtert, limit/offset durchgereicht; »limit«-Übergriff
    (>200) wird auf 200 begrenzt — kein Rohbau-Missgriff. Seeding läuft
    in DIESELBE DB, die der Endpoint liest (Connection-Helper der
    Testapparatur, derselbe Weg wie im Betrieb)."""
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    # Direktes Seeding in DIESELBE Datei-DB, die der Endpoint liest
    # (Pfad trägt der Client-Fixture):
    with sqlite3.connect(client.db_pfad) as seeding:
        for i in range(6):
            journalisiere(seeding, "admin" if i % 2 else "outbox",
                          f"Probe{i}")

    ok = client.get("/admin/journal", params={"limit": 5})
    assert ok.status_code == 200
    korpus = ok.json()
    assert "eintraege" in korpus and len(korpus["eintraege"]) == 5

    gefiltert = client.get("/admin/journal",
                           params={"quelle": "admin"}).json()
    assert gefiltert["eintraege"] and all(
        e["quelle"] == "admin" for e in gefiltert["eintraege"])

    seite2 = client.get("/admin/journal",
                        params={"limit": 4, "offset": 4}).json()
    seite1 = client.get("/admin/journal",
                        params={"limit": 4, "offset": 0}).json()
    ids1 = {e["id"] for e in seite1["eintraege"]}
    ids2 = {e["id"] for e in seite2["eintraege"]}
    assert not (ids1 & ids2), "Pagination überlappt"

    gross = client.get("/admin/journal", params={"limit": 5000}).json()
    assert len(gross["eintraege"]) <= 200


def test_admin_journal_endpoint_gate_und_validation(client):
    """Ohne Admin-Session → 404 (Panel-AJAX-Konvention, ADR-0006);
    eine UNKNOWN quelle (nicht im CHECK-Katalog) → 422, niemals SQL-Text
    interpoliert."""
    ohne = client.get("/admin/journal")
    assert ohne.status_code == 404

    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    fremd = client.get("/admin/journal", params={"quelle": "journalctl"})
    assert fremd.status_code == 422


# ── Schreiber-Verdrahtung (Quelltext-Nägel an den vier Nahtstellen) ───────


def test_schreiber_a_rescan_summen_am_collective_knoten():
    """A: guarded_rescan (DER Knoten, durch den Nacht- UND Handrescan
    laufen) journalisiert je Lauf die SUMMEN — bewusst KEINE Pfadlisten
    (User-Bescheid 10.12.) und KEINE Verschiebungs-Erkennung im Kern."""
    quelle = __import__("pathlib").Path(
        __file__).resolve().parents[1]
    text = (quelle / "app" / "medienstamm.py").read_text(
        encoding="utf-8")
    funkkopf = text[text.index("def guarded_rescan"):(
        text.index("def ", text.index("def guarded_rescan") + 10))]
    assert "journalisiere" in funkkopf, (
        "guarded_rescan schreibt keinen Journal-Eintrag")
    assert "herkunft" in funkkopf  # Kontextbuchung (rescan-Kategorie)
    for summe in ("added", "updated", "deleted_soft"):
        assert summe in funkkopf, f"Summenanteil {summe} fehlt"


def test_schreiber_b_outbox_uebergaenge_in_arbeiter_naht():
    """B: eingereiht (reise_ein) sowie versandt/verworfen (_schliesse_ab)
    journalisieren — Quell-Kategorien aus dem Melden-Modul."""
    quelldir = __import__("pathlib").Path(__file__).resolve().parents[1]
    worker = (quelldir / "app" / "melden_worker.py").read_text(
        encoding="utf-8")
    abschnitt = worker[worker.index("def _schliesse_ab"):(
        worker.index("def verschicke_faellige"))]
    assert "journalisiere" in abschnitt, (
        "Outbox-Übergänge (versandt/verworfen) journalisieren nicht")
    melden = (quelldir / "app" / "melden.py").read_text(
        encoding="utf-8")
    reise = melden[melden.index("def reise_ein"):]
    assert "journalisiere" in reise, (
        "Eingereihte Meldungen werden nicht journalisiert")


def test_schreiber_c_nachtlauf_stati_im_rescan_cli():
    """C: der nächtliche Lauf (rescan_cli.main) journalisiert seinen
    Status — UND zieht die RETENTION (journal_retention_tage) im selben
    Zug (bindender Spec-Punkt: 'Nachtlauf rotiert')."""
    quelldir = __import__("pathlib").Path(__file__).resolve().parents[1]
    cli = (quelldir / "app" / "rescan_cli.py").read_text(
        encoding="utf-8")
    haupt = cli[cli.index("def naechtlicher_rescan"):]
    assert 'quelle="nachtlauf"' in haupt or '"nachtlauf"' in haupt
    assert "rotiere_journal" in haupt, (
        "Der Nachtlauf rotiert das Journal nicht")


def test_schreiber_d_admin_aktionen_im_panel():
    """D: Freigabe, Sperren/Entsperren, Hartlöschen, Flags,
    Signal-Nummer und Konfiguration-Speichern journalisieren je Aktion
    (Admin-Email als Wer-Kontext, ohne Secrets)."""
    quelldir = __import__("pathlib").Path(__file__).resolve().parents[1]
    quelltext = (quelldir / "app" / "routes_admin.py").read_text(
        encoding="utf-8")
    for aktion, marke in (
        ("freigabe", "def freigabe_kern"),
        ("sperren", "def sperre_um"),
        ("hartloeschen", "def loesche_benutzer_hart"),
        ("signal", "def setze_signal_nummer"),
        ("einstellungen", "def meldungen_speichern"),
    ):
        stelle = quelltext.find(marke)
        assert stelle != -1, f"Aktionsroute {aktion} nicht gefunden"
        feld = quelltext[stelle:stelle + 3000]
        assert "journalisiere" in feld, (
            f"Aktion {aktion} journalisiert nicht")
