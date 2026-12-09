"""Nachtlauf-Bericht (Issue #41, Welle 6b, Block 4) — persistente Übergabe
des Nacht-Rescan-Ergebnisses vom CLI-Prozess zum App-Panel.

Abgedeckte Nahtstellen (Seams) des Tickets:

(A) BERICHT-DATEI: <db-dir>/nachtlauf-bericht.json (bindende Grilling-
    Entscheidung, Ticketkommentar #41), ATOMAR geschrieben (tmp+rename),
    KEINE Historientabelle. Schreiber-Funktion und Leser sind frei
    getrennt testbar — Cross-Prozess-Sichtbarkeit beruht allein auf der
    Datei, nicht auf einem geteilten Prozesszustand.
(B) NACHTPROZESS: naechtlicher_rescan schreibt am Ende JEDES Laufs den
    Bericht — auch im SKIP-Fall (Stamm fehlt) und auch, wenn die
    Ingest-Phase crasht (status 'abgebrochen', try/finally-Garantie:
    der Bericht stirbt nicht mit der Ingest-Ausnahme).
(C) FEHLERPROTOKOLL: die ice.resilienz-Fehlerpfade des Laufs (WARNING+)
    werden IM RUN-Objekt gesammelt (Handler-Seam, kein Loggrabbing) und
    mit ISO-Zeitstempeln im Bericht geführt — Fehlerzeilen-Kontext statt
    nur Counts.
(D) ENDPOINT: GET /api/admin/betrieb/status (TB-19e) erweitert um das
    Feld ``nachtlauf_bericht`` — Objekt aus der JSON-Datei, None wenn
    nie gelaufen/Datei fehlt/kaputt. Cross-Prozess-Test: der Bericht
    wird über die SCHREIBER-FunkTION (Sepaiert vom App-Prozess) gelegt,
    der Endpoint liest sie in frischem App-Kontext.
(E) PANEL: admin.html #slot-betrieb zeigt den Bericht (Kennzahlen nach
    Issue-Wortlaut: gescannt+dauer+Fehler-Bool, neue Bilder+Zwillinge+
    Fehler, Datumsschreibungen, Fehlerliste als <details> mit
    Zeitstempeln, Erfolgsfall 'Keine Fehler'); i18n Keyspace
    ``nachtbericht.*`` vier-sprachig (Presence-Nagel im Schema-Test).
"""

import json
import logging
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.medienstamm import Medienziele
from app.rescan_cli import naechtlicher_rescan
from app.security import COOKIE_NAME

from tests.test_betriebsbereich import (
    EMAIL_ADMIN,
    als_angemeldet,
    client_factory,  # noqa: F401 — pytest-Fixture, hier nur re-exportiert
)


# ───────────────────────── Seam (A): Bericht-Datei ─────────────────────────


def test_bericht_pfad_liegt_neben_der_db():
    """Konvention <db-dir>/nachtlauf-bericht.json (bindend #41)."""
    from app.nachtlauf import BERICHT_DATEINAME, bericht_pfad

    pfad = bericht_pfad("/data/kiste/viewer.sqlite3")
    assert pfad.parent.as_posix().endswith("/data/kiste")
    assert pfad.name == BERICHT_DATEINAME == "nachtlauf-bericht.json"


def test_schreibe_bericht_atomar_valid_json_ohne_tmp_rest(tmp_path):
    """ATOMAR (tmp+rename): nach dem Schreiben gibt es keine .tmp-Reste
    im Verzeichnis, und der Inhalt ist valides UTF-8-JSON."""
    from app.nachtlauf import bericht_pfad, schreibe_bericht

    db_pfad = str(tmp_path / "viewer.sqlite3")
    schreibe_bericht(db_pfad, {"status": "ok", "added": 5})

    zielpfad = bericht_pfad(db_pfad)
    assert zielpfad.is_file()
    bericht = json.loads(zielpfad.read_text(encoding="utf-8"))
    assert bericht["status"] == "ok" and bericht["added"] == 5
    reste = list(tmp_path.glob("*.tmp"))
    assert reste == [], f"Tmp-Reste: {reste}"


def test_lese_bericht_none_ohne_datei_und_bei_muell(tmp_path):
    """Leser: fehlende Datei (nie gelaufen) → None; kaputtes JSON → None
    (der Endpoint darf am Bericht nicht sterben)."""
    from app.nachtlauf import bericht_pfad, lese_bericht, schreibe_bericht

    db_pfad = str(tmp_path / "viewer.sqlite3")
    assert lese_bericht(db_pfad) is None

    schreibe_bericht(db_pfad, {"status": "ok"})
    bericht_pfad(db_pfad).write_text("{kaputt", encoding="utf-8")
    assert lese_bericht(db_pfad) is None


# ───────────────────────── Seam (B): Nachtläufe ─────────────────────────


@pytest.fixture()
def nachtfeld(tmp_path):
    """Fake-Medienverzeichnis mit drei Mini-Bildern (Extension zählt),
    DB daneben im selben Temp-Ordner."""
    mediapath = tmp_path / "media" / "Urlaub"
    mediapath.mkdir(parents=True)
    for name in ("a.png", "b.jpg", "c.jpeg"):
        (mediapath / name).write_bytes(b"\x89PNG\r\n" + name.encode())
    return Medienziele(
        media_path=str(tmp_path / "media"),
        db_path=str(tmp_path / "viewer.sqlite3"),
    )


def lade_bericht(db_pfad: str) -> dict:
    from app.nachtlauf import lese_bericht

    bericht = lese_bericht(db_pfad)
    assert bericht is not None, "Nachtlauf hat keinen Bericht geschrieben"
    return bericht


def test_run_erfolgreich_schreibt_vollein_bericht(nachtfeld):
    """Erfolgsfall: status 'ok', Kernzahlen gefüllt, started/finished
    ISO-8601 MIT Zeitzonen-Suffix, dauer >= 0, gescannt = 3."""
    naechtlicher_rescan(medienziele=nachtfeld)
    bericht = lade_bericht(nachtfeld.db_path)

    assert bericht["status"] == "ok"
    assert bericht["skip"] is False
    assert bericht["gescannt_gesamt"] == 3
    assert bericht["added"] == 3
    assert bericht["fehler"] == {"scan": 0, "conversion": 0, "datum_schreib": 0}
    assert bericht["zwillinge_konvertiert"] == 0
    assert bericht["zwillinge_registriert"] == 0
    assert bericht["zwillinge_fehler"] == 0
    assert bericht["datume_geschrieben"] == 0
    assert isinstance(bericht["fehlerprotokoll"], list)
    assert bericht["fehlerprotokoll"] == []
    assert bericht["dauer_sekunden"] >= 0

    start = datetime.fromisoformat(bericht["started_at"])
    ende = datetime.fromisoformat(bericht["finished_at"])
    assert start.tzinfo is not None and ende.tzinfo is not None
    assert ende >= start


def test_run_skip_schreibt_bericht_mit_leeren_kernzahlen(tmp_path):
    """SKIP-Regel (Stamm fehlt): auch dieser Lauf hinterlässt einen
    Bericht — status 'ok', Kernzahlen ehrlich None (nichts gescannt)."""
    ziele = Medienziele(
        media_path=str(tmp_path / "der_stamm_fehlt"),
        db_path=str(tmp_path / "viewer.sqlite3"),
    )
    assert naechtlicher_rescan(medienziele=ziele) == 0
    bericht = lade_bericht(ziele.db_path)
    assert bericht["status"] == "ok"
    assert bericht["skip"] is True
    assert bericht["gescannt_gesamt"] is None
    assert bericht["added"] is None


def test_ingest_crash_schreibt_abgebrochen_und_reicht_weiter(
        nachtfeld, monkeypatch):
    """Crash der Ingest-Phase: Bericht 'abgebrochen' mit fehler.scan=1 und
    Fehlereintrag im Protokoll — die Ausnahme selbst stirbt NICHT (der
    Rufende erfährt sie unverändert weiter)."""
    from app import medienstamm

    def explodiert(gescannt, conn, root=None):
        raise RuntimeError("DB-Bock beim Ingest")

    monkeypatch.setattr(medienstamm, "ingest", explodiert)

    with pytest.raises(RuntimeError, match="DB-Bock"):
        naechtlicher_rescan(medienziele=nachtfeld)

    bericht = lade_bericht(nachtfeld.db_path)
    assert bericht["status"] == "abgebrochen"
    assert bericht["fehler"]["scan"] == 1
    assert "NACHTLAUF_ABGEBROCHEN" in bericht["fehlerprotokoll"][0]["text"]


def test_fehlerprotokoll_sammelt_resilienz_warnings_im_run(
        nachtfeld, monkeypatch):
    """Handler-Seam: eine warning auf ice.resilienz während des Laufs
    (hier: vom gestubbten Ingest emittiert, wie die ZWILLING_KONVERT_
    FEHLT-Pfade echt) landet mit ISO-Zeitstempel im Bericht — und der
    Lauf gilt als 'mit_fehlern', obwohl die Ingest selbst aufging."""
    from app import medienstamm

    def warnt_und_ingestet(gescannt, conn, root=None):
        medienstamm.RESCAN_LOGGER.warning(
            "ZWILLING_KONVERT_FEHLT Pfad=Urlaub/x.heic Grund=simuliert")
        return {"added": 3, "updated": 0, "deleted_soft": 0}

    monkeypatch.setattr(medienstamm, "ingest", warnt_und_ingestet)

    naechtlicher_rescan(medienziele=nachtfeld)
    bericht = lade_bericht(nachtfeld.db_path)

    assert bericht["status"] == "mit_fehlern"
    zeilen = bericht["fehlerprotokoll"]
    assert len(zeilen) == 1
    eintrag = zeilen[0]
    assert "ZWILLING_KONVERT_FEHLT" in eintrag["text"]
    assert eintrag["ebene"] == "WARNING"
    # ISO-Zeitstempel MIT TZ (Berichtscontract):
    assert datetime.fromisoformat(eintrag["zeit"]).tzinfo is not None


# ─── Merge-Review #41, Blocker 1+2: Sync-Phase ↔ Bericht-Protokoll ───


@pytest.fixture()
def sync_feld(nachtfeld):
    """nachtfeld + EINE OFFEN-DB-Zeile mit Aufnahmedatum: die Sync-Phase
    hat Arbeit (probiert, die Datei zu beschreiben). Bewusst auf einem
    ECHTEN Scan-Pfad ('Urlaub/b.jpg') und mit dortiger mtime — der Ingest
    des Laufs bleibt strukturell stumm (gleiches Album, gleiche mtime,
    Datum vorhanden), die Zeile überlebt aktiv und OFFEN."""
    conn = sqlite3.connect(nachtfeld.db_path)
    try:
        from app.catalog import ensure_schema

        ensure_schema(conn)
        import os

        b_mtime = os.stat(os.path.join(nachtfeld.media_path, "Urlaub",
                                       "b.jpg")).st_mtime
        conn.execute(
            "INSERT INTO images (path_rel, album, aufgenommen,"
            " datum_synchro, mtime, scanned_at)"
            " VALUES ('Urlaub/b.jpg', 'Urlaub',"
            " '2024-06-01T08:30:00', 0, ?, '2026-12-09T03:00:00+00:00')",
            (b_mtime,))
        conn.commit()
    finally:
        conn.close()
    return nachtfeld


def test_je_datei_sync_warnung_landet_im_bericht_protokoll(
        sync_feld, monkeypatch):
    """Blocker 1 (Reviewer-Probe): scheitert EIN je-Datei-Schrieb der
    Sync-Phase (readonly/exiftool-Schock), muss die DATUM_SCHREIB_FEHLT-
    Warnung im Bericht-Fehlerprotokoll erscheinen — die Sync-Phase läuft
    INNERHALB des `with protokoll`-Blocks, damit der Sammler sie mitfasst
    und das Panel-`details` bei Sync-Fehlern gefüllt ist (vor dem Fix
    endete der Protokoll-Block vor der Sync-Phase → Probe zeigte
    datum_fehler=1 bei LEEREM Protokoll)."""
    from app import exif_ops
    from app.exif_ops import CODE_MEDIUM_READONLY, ExifMutationsFehler

    def scheitert(pfad, zeit):
        raise ExifMutationsFehler(CODE_MEDIUM_READONLY, "Kein Schreibrecht",
                                  pfad)

    monkeypatch.setattr(exif_ops, "set_datetime_original", scheitert)

    naechtlicher_rescan(medienziele=sync_feld)
    bericht = lade_bericht(sync_feld.db_path)

    assert bericht["fehler"]["datum_schreib"] == 1
    warnzeilen = [z for z in bericht["fehlerprotokoll"]
                  if "DATUM_SCHREIB_FEHLT" in z["text"]]
    assert warnzeilen, (
        "je-Datei-Sync-Warnung erreichte das Bericht-Fehlerprotokoll "
        "NICHT — Sync-Phase läuft offenbar am Protokoll-Handler vorbei."
    )
    assert warnzeilen[0]["ebene"] == "WARNING"
    assert datetime.fromisoformat(warnzeilen[0]["zeit"]).tzinfo is not None
    assert bericht["status"] == "mit_fehlern"


def _phasen_bock(monkeypatch):
    """Sync-Phase komplett zum Einsturz bringen (Monkeypatch am
    rescan_cli-Import, genau wie der Phasen-Containment sie fängt)."""
    from app import rescan_cli

    def explodiert(conn, media_root):
        raise RuntimeError("Sync-Phasen-Bock")

    monkeypatch.setattr(rescan_cli, "synchronisiere_aufnahmedaten",
                        explodiert)


def test_sync_phasen_crash_hebt_status_ehrlich_auf_mit_fehlern(
        nachtfeld, monkeypatch):
    """Blocker 2a: crashed die Sync-Phase GANZ (Phasen-Ausnahme), darf
    der Bericht NICHT 'ok' sagen — status 'mit_fehlern' UND das
    dedizierte Boolesch-Feld sync_phase_gebrochen=true. Bewusste
    Kennzahl-Wahl: der Phasen-Crash wird NICHT in fehler.datum_schreib
    gepatscht (das zählt ehrlich je-Datei-Schreibfehler) — eigenes
    Boolesch-Feld plus Status-Hebung statt verfälschter Zählweise."""
    _phasen_bock(monkeypatch)

    # Phasen-Containment: der Lauf bleibt exit-ehrlich (kein Abbruch nach
    # außen, ADR-0011-Exitvertrag), berichtet aber ehrlich 'mit_fehlern':
    assert naechtlicher_rescan(medienziele=nachtfeld) == 0
    bericht = lade_bericht(nachtfeld.db_path)

    assert bericht["status"] == "mit_fehlern"
    assert bericht["sync_phase_gebrochen"] is True
    assert bericht["datume_geschrieben"] == 0
    # NICHT ins je-Datei-Konto gepatscht (Phase ≠ Einzelschrieb):
    assert bericht["fehler"]["datum_schreib"] == 0


def test_sync_phasen_crash_warnt_mit_iso_zeitstempel_im_protokoll(
        nachtfeld, monkeypatch):
    """Blocker 2b: die Phasenwarnung DATUM_SYNC_FEHLSCHLAG erreicht (via
    ice.resilienz, im `with protokoll`-Fenster) das Bericht-Fehler-
    protokoll — WARNING-Zeile mit vollem ISO-Zeitstempel MIT TZ."""
    _phasen_bock(monkeypatch)

    naechtlicher_rescan(medienziele=nachtfeld)
    bericht = lade_bericht(nachtfeld.db_path)

    warnzeilen = [z for z in bericht["fehlerprotokoll"]
                  if "DATUM_SYNC_FEHLSCHLAG" in z["text"]]
    assert warnzeilen, (
        "Phasen-Crash-Warnung erreichte das Bericht-Fehlerprotokoll "
        "NICHT (Vorher-Stand: 'mit_fehlern' versprochen, 'ok' geliefert)."
    )
    eintrag = warnzeilen[0]
    assert eintrag["ebene"] == "WARNING"
    assert "RuntimeError" in eintrag["text"] and "Sync-Phasen-Bock" \
        in eintrag["text"]
    assert datetime.fromisoformat(eintrag["zeit"]).tzinfo is not None


# ─────────────────── Seam (D): /admin/betrieb/status ───────────────────


def test_status_endpoint_liest_bericht_cross_prozess(client_factory):
    """Cross-Prozess-Contract: der Bericht kommt über die DATEI zustande
    (Schreiber-Funktion = getrennter Prozess-Flow), der ENDPOINT liest
    sie im frischen App-Kontext — kein geteilter Prozesszustand."""
    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")

        # Noch nie gelaufen → None (TB-19e-Kontract erweitert, nicht gebrochen):
        basis = client.get("/api/admin/betrieb/status").json()
        assert "nachtlauf_bericht" in basis
        assert basis["nachtlauf_bericht"] is None

        # Separater "Prozess" legt den Bericht neben die App-DB:
        from app.nachtlauf import schreibe_bericht

        db_pfad = client.app.state.settings.db_path
        ablage = {
            "started_at": "2026-12-09T02:30:00+00:00",
            "finished_at": "2026-12-09T02:31:41+00:00",
            "dauer_sekunden": 101.0,
            "status": "mit_fehlern",
            "skip": False,
            "gescannt_gesamt": 4021,
            "added": 12,
            "fehler": {"scan": 0, "conversion": 2, "datum_schreib": 1},
            "zwillinge_konvertiert": 7,
            "zwillinge_registriert": 3,
            "zwillinge_fehler": 2,
            "datume_geschrieben": 5,
            "datum_nicht_schreibbar": 2,
            "fehlerprotokoll": [{
                "zeit": "2026-12-09T02:30:04+00:00",
                "ebene": "WARNING",
                "text": "ZWILLING_KONVERT_FEHLT Pfad=x Grund=y",
            }],
        }
        schreibe_bericht(db_pfad, ablage)

        nachlauf = client.get("/api/admin/betrieb/status").json()
        assert nachlauf["nachtlauf_bericht"] == ablage


def test_status_endpoint_bekomme_bericht_vom_echten_nachtlauf(
        client_factory, nachtfeld):
    """Echte Kette: naechtlicher_rescan schreibt den Bericht NEBEN einer
    (anderen) DB; der App-Endpoint liest die Datei des EIGENEN settings.
    db_path."""
    from app.nachtlauf import schreibe_bericht

    naechtlicher_rescan(medienziele=nachtfeld)  # berichtet neben nachtfeld-DB

    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        db_pfad = client.app.state.settings.db_path
        # App-DB ist eine andere → None (Nachbar-Berichte sickern nicht):
        fremder = client.get("/api/admin/betrieb/status").json()
        assert fremder["nachtlauf_bericht"] is None
        # Legt der Bericht der App-DB vor, liest der Endpoint ihn:
        schreibe_bericht(db_pfad, {"status": "ok", "added": 1})
        assert client.get("/api/admin/betrieb/status").json()[
            "nachtlauf_bericht"]["added"] == 1


# ───────────────────── Seam (E): Panel (slot-betrieb) ─────────────────────


MARKER_NACHTBERICHT = (
    'id="betrieb-nachtbericht"',
    'id="betrieb-nacht-gescannt"',
    'id="betrieb-nacht-dauer"',
    'id="betrieb-nacht-status"',
    'id="betrieb-nacht-fehler"',
    'id="betrieb-nacht-added"',
    'id="betrieb-nacht-zwillinge"',
    'id="betrieb-nacht-datume"',
    'id="betrieb-nacht-protokoll-detail"',
    'id="betrieb-nacht-protokoll"',
)


def test_panel_traegt_nachtbericht_marker(client_factory):
    """slot-betrieb zeigt den Bericht: Kennzahlen-IDs, <details>-Protokoll,
    Konsum des Feldes nachtlauf_bericht, Fallback-Keyspace nachtbericht.*
    (i18n-Vormerkung TB-23-Policy)."""
    with client_factory(medienstamm_existiert=True) as client:
        als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
        html = client.get("/admin").text
        for marker in MARKER_NACHTBERICHT:
            assert marker in html, f"Nachtbericht-Marker fehlt: {marker}"
        # Datenherkunft: das Statusfeld wird im FE verbraucht:
        assert "nachtlauf_bericht" in html
        # i18n-Keyspace-Namensraum sichtbar (Fallback-Tabelle):
        assert "nachtbericht." in html
        # Erfolgswort 'keine Fehler' als Key-Konstant vertreten:
        assert "nachtbericht.keine_fehler" in html


def test_panel_nachtbericht_keyspace_vier_sprachig():
    """Presence-Nagel: der i18n-Keyspace nachtbericht.* existiert in
    ALLEN vier Sprachdateien (Keymengen-Identität via allgemeinem
    Schema-Test; hier Verschwinden laut schlagen)."""
    from test_i18n_json_schema import SPRACHEN, _flach, _lade

    erwartet = {
        "nachtbericht.titel",
        "nachtbericht.kein_bericht",
        "nachtbericht.status_ok",
        "nachtbericht.status_mit_fehlern",
        "nachtbericht.status_abgebrochen",
        "nachtbericht.gescannt",
        "nachtbericht.dauer",
        "nachtbericht.fehler",
        "nachtbericht.keine_fehler",
        "nachtbericht.neue_bilder",
        "nachtbericht.zwillinge",
        "nachtbericht.datume",
        "nachtbericht.datum_nicht_schreibbar",
        "nachtbericht.fehlerprotokoll",
    }
    for sprache in SPRACHEN:
        keys = set(_flach(_lade(sprache)))
        fehlen = erwartet - keys
        assert not fehlen, f"{sprache}.json fehlt: {sorted(fehlen)}"
        assert _lade(sprache)["nachtbericht"]["keine_fehler"].strip()
