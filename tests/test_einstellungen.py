"""T7/S1 — Settings-Speicher: Tabelle `einstellungen` + Zugriff (Spec 6c,
T7-Ausführungsentwürfe 10.12.: Schlüssel-Wert-Tabelle key/wert, idempotente
Migration nach Hausmuster; die DB ist DIE einzige Konfigquelle).

Naegel:
- Postalium (key, wert) + stiller Zweitlauf der Migration (Bestandszeilen
  bleiben unberührt, keine Duplikate).
- Accessor-Vertrag: lesen() mit Default, setzen() als UPSERT (genau EINE
  Zeile je Schlüssel) als Micro-DML OHNE Eigen-Commit (der Panel-Endpunkt
  bleibt Transaktionsherr — Muster reise_ein).
- Die drei Spec-Feldnamen sind benannte Konstanten (Tippfehler-Drift-Schutz,
  wortgleich mit der Spec).
"""

import sqlite3

from app.schema import init_database


def _frische_db(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    init_database(conn)
    return conn


# ── Migration: Postalium + Idempotenz ────────────────────────────────────


def test_einstellungen_postalium_und_stiller_zweitlauf(tmp_path):
    """Die Tabelle trägt genau (key, wert), der Zweitlauf bleibt still und
    fäßt Bestandszeilen nicht an."""
    conn = _frische_db(tmp_path)
    spalten = [zeile[1] for zeile in
               conn.execute("PRAGMA table_info(einstellungen)")]
    assert spalten == ["key", "wert"], (
        f"Postalium (key, wert) erwartet, gefunden: {spalten}")

    conn.execute(
        "INSERT INTO einstellungen (key, wert) VALUES ('bestand', 'ja')")
    conn.commit()

    init_database(conn)  # Zweitlauf: keine Exception
    init_database(conn)  # Dritlauf ebenso still

    zeile = conn.execute(
        "SELECT wert FROM einstellungen WHERE key = 'bestand'").fetchone()
    assert zeile == ("ja",), "Bestandszeile wurde von der Migration angerührt"
    anzahl = conn.execute("SELECT COUNT(*) FROM einstellungen").fetchone()[0]
    assert anzahl == 1, "Zweitlauf durfte keine Duplikate erzeugen"


# ── Accessor-Vertrag (app.einstellungen) ─────────────────────────────────


def test_lesen_unbekannt_gibt_default(tmp_path):
    """lesen() auf unbekanntem Schlüssel: None bzw. der übergebene
    Default — kein KeyError, keine Zeile entsteht."""
    from app.einstellungen import lesen

    conn = _frische_db(tmp_path)
    assert lesen(conn, "niemals_gesetzt") is None
    assert lesen(conn, "niemals_gesetzt", "") == ""
    assert lesen(conn, "niemals_gesetzt", "7") == "7"
    anzahl = conn.execute("SELECT COUNT(*) FROM einstellungen").fetchone()[0]
    assert anzahl == 0, "lesen darf keine Zeile anlegen"


def test_setzen_und_lesen_roundtrip_plus_upsert(tmp_path):
    """setzen() schreibt, lesen() holt denselben Wert zurück; erneutes
    setzen() desselben Schlüssels überschreibt — es bleibt GENAU EINE
    Zeile je Schlüssel (UPSERT, kein append)."""
    from app.einstellungen import lesen, setzen

    conn = _frische_db(tmp_path)
    setzen(conn, "jellyfin_url", "http://localhost:8096")
    conn.commit()
    assert lesen(conn, "jellyfin_url") == "http://localhost:8096"

    setzen(conn, "jellyfin_url", "http://127.0.0.1:8096")
    setzen(conn, "jellyfin_api_key", "geheim12")
    conn.commit()
    assert lesen(conn, "jellyfin_url") == "http://127.0.0.1:8096"
    assert lesen(conn, "jellyfin_api_key") == "geheim12"

    # Leerer Wert ist LEGAL (bewusste Leerung, z. B. 'keine Meldungen'):
    setzen(conn, "jellyfin_api_key", "")
    conn.commit()
    assert lesen(conn, "jellyfin_api_key") == ""

    anzahl = conn.execute("SELECT COUNT(*) FROM einstellungen").fetchone()[0]
    assert anzahl == 2, (
        "UPSERT: zwei gesetzte Schlüssel = zwei Zeilen, keine Vielfachen")


def test_setzen_ist_micro_dml_ohne_eigen_commit(tmp_path):
    """setzen() committet NICHT selbst (Muster reise_ein): die Außenwelt
    (Fremdverbindung) sieht nichts vor dem Commit des Endpunkts —
    Ablage und Panelspeicherung sterben/leben mit derselben Transaktion."""
    from app.einstellungen import setzen

    conn = _frische_db(tmp_path)
    setzen(conn, "jellyfin_url", "http://localhost:8096")

    fremd = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    assert fremd.execute(
        "SELECT COUNT(*) FROM einstellungen").fetchone()[0] == 0, (
        "setzen darf keinen Eigen-Commit machen")
    fremd.close()

    conn.commit()
    fremd = sqlite3.connect(str(tmp_path / "viewer.sqlite3"))
    assert fremd.execute(
        "SELECT wert FROM einstellungen WHERE key = 'jellyfin_url'"
    ).fetchone() == ("http://localhost:8096",)
    fremd.close()


def test_feldschluessel_wortgleich_mit_spec():
    """Die drei Spec-Feldnamen als benannte Konstanten, wortgleich mit
    der Spec (T7-Ausführungsentwürfe 10.12.) — kein String-Drift zwischen
    Panel, Worker-Naht und T8-Lesung."""
    import app.einstellungen as modul

    assert modul.JELLYFIN_URL == "jellyfin_url"
    assert modul.JELLYFIN_API_KEY == "jellyfin_api_key"
    assert modul.INVITE_GUELTIGKEIT_TAGE == "invite_gueltigkeit_tage"
