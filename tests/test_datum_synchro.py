"""Datums-Synchronisations-Flag (Issue #41 Teil B, Welle 6b) — Lebens-
zyklus ``images.datum_synchro`` in DREI getrennten Zuständen.

BINDENDE Grilling-Entscheidung (Ticketkommentar #41): Flag als INTEGER
mit benannten Konstanten — SYNCHRONISIERT=1, OFFEN=0,
NICHT_SCHREIBBAR=2; NULL vorbehalten für 'kein Aufnahmedatum, Flag
irrelevant' (Auftakt: alles, was ``aufgenommen`` trägt, startet nach der
Initialmigration SYNCHRONISIERT — das historische Datum kam aus der
Datei).

Nadeln des Tickets:
(1) MIGRATION: datenerhaltend + idempotent im #37-ALTER-Muster
    (app/schema.py-Stil); frische DBs tragen die Spalte im CREATE.
(2) UI-EDIT-PFAD: routes_exif.capture-date setzt das Flag SOFORT auf
    OFFEN in DEMSELBEN DB-Write wie die mtime-Frischhaltung.
(3) NACHTLAUF-LOGIK (DB→Datei, DB ist Owner): alle Zeilen mit
    aufgenommen NOT NULL und Flag OFFEN bekommen DateTimeOriginal per
    exif_ops.set_datetime_original IN DIE DATEI geschrieben — Erfolg →
    SYNCHRONISIERT; Fehler → fehlergruppe datum_schreib, Flag bleibt
    OFFEN (Retry nächster Nachtlauf).
(4) WHITELIST (statisch, VOR Versuch — dokumentierter Entscheid):
    JPEG/JPEG/HEIC/HEIF/TIFF/TIF probieren; PNG-ähnliche ohne
    EXIF-Block gehen SOFORT auf NICHT_SCHREIBBAR (billiger als ein
    toter Schreibversuch je Nacht), EINMAL kategorisiert im Bericht
    (ein aggregierter Logeintrag je Lauf), KEIN Endlos-Retry.
(5) ZWILLING (#40-Kopplung): schreibt der Lauf das Datum in eine HEIC-
    Original-Datei, kriegt der registrierte JPG-Zwilling (im Viewer
    gezeigt!) dasselbe Datum spendiert — best effort; Scheitern des
    Zwillings-Schriebs zählt als datum_schreib-Fehler, rückt aber den
    Primär-ACK nicht zurück.
"""

import base64
import shutil
import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import exif_ops
from app.catalog import ensure_schema, ingest
from app.config import Settings
from app.db import open_database
from app.media_scan import scan_images
from app.rescan_cli import naechtlicher_rescan
from app.schema import init_database
from app.security import hash_token
from tests.catalog_testutil import make_jpeg_echt, make_png_echt

EXIFTOOL_DA = shutil.which("exiftool") is not None


# ───────────────────── (1) Migration ─────────────────────


def baue_alte_db(db_pfad, zeilen):
    """Images-Tabelle im VOR-#41-Stand (ohne datum_synchro, aber mit
    allen Spalten bis dahin) — Migrationsspielwiese."""
    conn = sqlite3.connect(db_pfad)
    try:
        conn.executescript("""
            CREATE TABLE images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path_rel TEXT UNIQUE NOT NULL,
                album TEXT NOT NULL,
                mtime REAL,
                taken_at TEXT,
                aufgenommen TEXT,
                has_jpg_zwilling INTEGER NOT NULL DEFAULT 0,
                scanned_at TEXT,
                deleted_at TEXT
            );
        """)
        conn.executemany(
            "INSERT INTO images (path_rel, album, aufnahmen)"
            " VALUES (?, ?, ?)".replace("aufnahmen", "aufgenommen"),
            zeilen,
        )
        conn.commit()
    finally:
        conn.close()


def test_migration_faellt_spalte_datenerhaltend_nach(tmp_path):
    """ALTER-Muster #37: Bestand mit Datum → SYNCHRONISIERT (1), Bestand
    ohne Datum → NULL; die aufgenommen-Werte selbst bleiben unangetastet
    (datenerhaltend)."""
    from app.datum_sync import SYNCHRONISIERT

    db_pfad = str(tmp_path / "viewer.sqlite3")
    baue_alte_db(db_pfad, [
        ("Urlaub/a.jpg", "Urlaub", "2024-03-05T12:34:56"),
        ("Urlaub/b.png", "Urlaub", None),
    ])

    conn = open_database(db_pfad)
    ensure_schema(conn)
    zeilen = list(conn.execute(
        "SELECT path_rel, aufgenommen, datum_synchro FROM images"
        " ORDER BY path_rel"))
    conn.close()

    assert zeilen == [
        ("Urlaub/a.jpg", "2024-03-05T12:34:56", SYNCHRONISIERT),
        ("Urlaub/b.png", None, None),
    ]


def test_migration_idempotent(tmp_path):
    """Zweiter ensure_schema-Lauf: Werte bleiben GLEICH (kein Reset, kein
    Doppelt-ALTER — PRAGMA-gated wie die Geschwister)."""
    from app.datum_sync import SYNCHRONISIERT

    db_pfad = str(tmp_path / "viewer.sqlite3")
    baue_alte_db(db_pfad, [("Urlaub/a.jpg", "Urlaub", "2024-01-01T00:00:00")])

    conn = open_database(db_pfad)
    ensure_schema(conn)
    erster = list(conn.execute(
        "SELECT path_rel, aufgenommen, datum_synchro FROM images"))
    ensure_schema(conn)  # Zweitlauf
    zweiter = list(conn.execute(
        "SELECT path_rel, aufgenommen, datum_synchro FROM images"))
    conn.close()
    assert erster == zweiter == [
        ("Urlaub/a.jpg", "2024-01-01T00:00:00", SYNCHRONISIERT),
    ]


def test_frische_db_bekommt_spalte_im_create(tmp_path):
    """Frische DB: Spalte existiert ohne ALTER (NULL-default im Leben des
    Inserts — der Ingest seedt bewusst)."""
    conn = open_database(str(tmp_path / "viewer.sqlite3"))
    try:
        ensure_schema(conn)
        spalten = {
            zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")
        }
        assert "datum_synchro" in spalten
    finally:
        conn.close()


# ───────────── Konstanten + Whitelist (bindende Grilling-Entscheidung) ─────────────


def test_konstanten_vertrag():
    """Benannte Konstanten (bindend): 1/0/2, Null = kein Datum."""
    from app.datum_sync import NICHT_SCHREIBBAR, OFFEN, SYNCHRONISIERT

    assert SYNCHRONISIERT == 1
    assert OFFEN == 0
    assert NICHT_SCHREIBBAR == 2


def test_whitelist_jpeg_heic_tiff_statisch():
    """Statische Extension-Whitelist VOR Versuch (billiger als der tote
    Schreibversuch je Nacht): jpg/jpeg/heic/heif/tiff/tif rein — png &
    Freunde sofort raus."""
    from app.datum_sync import SCHREIBBARE_ERWEITERUNGEN

    for extension in (".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff"):
        assert extension in SCHREIBBARE_ERWEITERUNGEN
    for extension in (".png", ".gif", ".bmp", ".webp"):
        assert extension not in SCHREIBBARE_ERWEITERUNGEN


# ───────────── (3)+(4) Nachtlauf-Logik: drei Pfade ─────────────


@pytest.fixture()
def sync_conn(tmp_path):
    """DB + Medienstamm; gibt (conn, media_root) — Bilder die Tests
    selbst per make_*_echt (da mach_pathsichere Path-Args)."""
    basis = tmp_path / "media"
    basis.mkdir()
    conn = open_database(str(tmp_path / "viewer.sqlite3"))
    ensure_schema(conn)
    yield SimpleNamespace(conn=conn, media_root=str(basis), basis=basis)
    conn.close()


def fuettere(conn_ns, path_rel, *, aufgenommen, flag, zwilling=0,
             geloescht=False):
    conn_ns.conn.execute(
        "INSERT INTO images (path_rel, album, aufgenommen, datum_synchro,"
        " has_jpg_zwilling, deleted_at) VALUES (?, 'Urlaub', ?, ?, ?, ?)",
        (path_rel, aufgenommen, flag, zwilling,
         "2026-12-09T03:00:00+00:00" if geloescht else None),
    )
    conn_ns.conn.commit()


def aufnahmewert(tag="2024-06-01T08:30:00"):
    return datetime.fromisoformat(tag)


def test_offen_jpeg_schreibt_in_die_datei_und_setzt_1(sync_conn,
                                                      monkeypatch):
    """PFAD ERFOLG: JPEG OFFEN → set_datetime_original mit dem
    geparsten DB-Wert gerufen, Flag → SYNCHRONISIERT, Zähler
    datume_geschrieben=1."""
    from app import datum_sync

    schriebe = []
    monkeypatch.setattr(
        exif_ops, "set_datetime_original",
        lambda pfad, zeit: schriebe.append((pfad, zeit)))

    make_jpeg_echt(sync_conn.basis / "Urlaub", "foto.jpg")
    fuettere(sync_conn, "Urlaub/foto.jpg",
             aufgenommen="2024-06-01T08:30:00", flag=datum_sync.OFFEN)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert ergebnis["datume_geschrieben"] == 1
    assert ergebnis["datum_fehler"] == 0
    schrift, zeit = schriebe[0]
    assert schrift.endswith("/media/Urlaub/foto.jpg")
    assert zeit == aufnahmewert()
    (flag,) = sync_conn.conn.execute(
        "SELECT datum_synchro FROM images WHERE path_rel='Urlaub/foto.jpg'"
    ).fetchone()
    assert flag == datum_sync.SYNCHRONISIERT


def test_offen_png_wird_statisch_nicht_schreibbar(sync_conn, monkeypatch):
    """PFAD PNG: statische Whitelist VOR Versuch — set_datetime_original
    wird NICHT gerufen, Flag → NICHT_SCHREIBBAR (Dauerzustand, kein
    Retry), einmalig kategorisiert (ein aggregierter Logeintrag, egal
    wie viele PNGs)."""
    from app import datum_sync

    rufe = []
    monkeypatch.setattr(
        exif_ops, "set_datetime_original",
        lambda pfad, zeit: rufe.append((pfad, zeit)))

    make_png_echt(sync_conn.basis / "Urlaub", "grafik.png")
    make_png_echt(sync_conn.basis / "Urlaub", "banner.png")
    fuettere(sync_conn, "Urlaub/grafik.png",
             aufgenommen="2024-06-01T08:30:00", flag=datum_sync.OFFEN)
    fuettere(sync_conn, "Urlaub/banner.png",
             aufgenommen="2024-06-01T09:00:00", flag=datum_sync.OFFEN)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert rufe == [], "PNG darf keinen (toten) Schreibversuch kosten"
    assert ergebnis["datum_nicht_schreibbar"] == 2
    assert ergebnis["datum_fehler"] == 0
    flags = dict(sync_conn.conn.execute(
        "SELECT path_rel, datum_synchro FROM images"))
    assert flags["Urlaub/grafik.png"] == datum_sync.NICHT_SCHREIBBAR
    assert flags["Urlaub/banner.png"] == datum_sync.NICHT_SCHREIBBAR


def test_scheitern_laesst_offen_und_zaehlt_fehlergruppe(sync_conn,
                                                        monkeypatch):
    """PFAD FEHLER: Schreibversuch bricht (readonly) → Flag bleibt OFFEN
    (Retry nächster Nachtlauf), datum_fehler=1, WARN-Zeile auf
    ice.resilienz (Pfad + Grund — Bericht-Fehlerpfad-Contract)."""
    from app import datum_sync
    from app.exif_ops import ExifMutationsFehler, CODE_MEDIUM_READONLY

    def scheitert(pfad, zeit):
        raise ExifMutationsFehler(
            CODE_MEDIUM_READONLY, "Kein Schreibrecht", pfad)

    monkeypatch.setattr(exif_ops, "set_datetime_original", scheitert)

    make_jpeg_echt(sync_conn.basis / "Urlaub", "schief.jpg")
    fuettere(sync_conn, "Urlaub/schief.jpg",
             aufgenommen="2024-06-01T08:30:00", flag=datum_sync.OFFEN)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert ergebnis["datume_geschrieben"] == 0
    assert ergebnis["datum_fehler"] == 1
    (flag,) = sync_conn.conn.execute(
        "SELECT datum_synchro FROM images WHERE path_rel='Urlaub/schief.jpg'"
    ).fetchone()
    assert flag == datum_sync.OFFEN  # unangetastet → nächster Nachtlauf


def test_heic_zwilling_bekommt_datum_mit(sync_conn, monkeypatch):
    """ZWILLING (bindende NB-Entscheidung): Primär-HEIC kriegt das Datum,
    der registrierte JPG-Zwilling (im Viewer gezeigt) DASSELBE — zwei
    exiftool-Schriebe, ein Flag-ACK auf der HEIC-Zeile."""
    from app import datum_sync

    schriebe = []
    monkeypatch.setattr(
        exif_ops, "set_datetime_original",
        lambda pfad, zeit: schriebe.append((pfad, zeit)))

    make_jpeg_echt(sync_conn.basis / "Urlaub", "iphone.jpg")
    fuettere(sync_conn, "Urlaub/iphone.heic",
             aufgenommen="2024-06-01T08:30:00",
             flag=datum_sync.OFFEN, zwilling=1)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert ergebnis["datume_geschrieben"] == 1
    assert [pfad.split("/")[-1] for pfad, _ in schriebe] == [
        "iphone.heic", "iphone.jpg"]
    (flag,) = sync_conn.conn.execute(
        "SELECT datum_synchro FROM images WHERE path_rel='Urlaub/iphone.heic'"
    ).fetchone()
    assert flag == datum_sync.SYNCHRONISIERT


def test_zwillingsschrieb_fehler_faellt_ins_fehlerkonto(sync_conn,
                                                        monkeypatch):
    """Zwilling-Schrieb scheitert (Datei weg): Primär-ACK bleibt
    (flag=1, KEIN endloser Doppel-Retry je Nacht), aber der Fehler zählt
    in datum_schreib und landet als WARN-Zeile im Protokoll-Pfad."""
    from app import datum_sync

    def schreibt_nur_primaer(pfad, zeit):
        if pfad.endswith(".jpg"):
            raise RuntimeError("Zwilling futsch")
    monkeypatch.setattr(
        exif_ops, "set_datetime_original", schreibt_nur_primaer)

    make_jpeg_echt(sync_conn.basis / "Urlaub", "iphone.jpg")  # Twin da
    fuettere(sync_conn, "Urlaub/iphone.heic",
             aufgenommen="2024-06-01T08:30:00",
             flag=datum_sync.OFFEN, zwilling=1)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert ergebnis["datume_geschrieben"] == 1
    assert ergebnis["datum_fehler"] == 1
    (flag,) = sync_conn.conn.execute(
        "SELECT datum_synchro FROM images WHERE path_rel='Urlaub/iphone.heic'"
    ).fetchone()
    assert flag == datum_sync.SYNCHRONISIERT


def test_ack_commits_passieren_in_der_funktion_frische_verbindung_sieht_flags(
        sync_conn, monkeypatch):
    """#43a Commit-Bescheid (gegenüber Erststand GEÄNDERT): die Sync-
    Funktion committet ihre ACK-Batches SELBST (conn.commit() am Ende
    jedes schreibe_ack_batch) — eine FRISCHE Verbindung sieht die
    SYNCHRONISIERT-Flags OHNE jeden Rufender-Commit; mit 300 OFFEN-
    Zeilen wird die Batchgrenze (SYNC_ACK_BATCH_GROESSE = 128) bewusst
    mehrfach übertreten."""
    from app import datum_sync

    monkeypatch.setattr(
        exif_ops, "set_datetime_original", lambda pfad, zeit: None)

    pfade = [f"Welle/f{n:04d}.jpg" for n in range(300)]
    for pfad in pfade:
        fuettere(sync_conn, pfad, aufgenommen="2024-06-01T08:30:00",
                 flag=datum_sync.OFFEN)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert ergebnis["datume_geschrieben"] == 300
    # Frische Verbindung = Plattenspiegel: Funktion hat selbst committet.
    frisch = open_database(str(sync_conn.basis.parent / "viewer.sqlite3"))
    try:
        gezaehlt = frisch.execute(
            "SELECT"
            " SUM(datum_synchro = ?),"   # SYNCHRONISIERT
            " SUM(datum_synchro = ?)"    # OFFEN geblieben
            " FROM images",
            (datum_sync.SYNCHRONISIERT, datum_sync.OFFEN),
        ).fetchone()
    finally:
        frisch.close()
    assert gezaehlt == (300, 0)


def test_irrelevante_zeilen_bleiben_unberuehrt(sync_conn, monkeypatch):
    """NULL-Datum, SYNCHRONISIERT, NICHT_SCHREIBBAR, weich gelöscht —
    keiner davon kostet einen Schreibversuch; auch Flag NULL (kein
    aufgenommen-Datum, Flag irrelevant) bleibt unangetastet."""
    from app import datum_sync

    rufe = []
    monkeypatch.setattr(
        exif_ops, "set_datetime_original",
        lambda pfad, zeit: rufe.append(pfad))

    make_jpeg_echt(sync_conn.basis / "Urlaub", "weg.jpg")
    fuettere(sync_conn, "Urlaub/ohne_datum.jpg", aufgenommen=None, flag=None)
    fuettere(sync_conn, "Urlaub/schon_sync.jpg",
             aufgenommen="2024-06-01T08:30:00", flag=datum_sync.SYNCHRONISIERT)
    fuettere(sync_conn, "Urlaub/png_case.png",
             aufgenommen="2024-06-01T08:30:00",
             flag=datum_sync.NICHT_SCHREIBBAR)
    fuettere(sync_conn, "Urlaub/weg_geloscht.jpg",
             aufgenommen="2024-06-01T08:30:00", flag=datum_sync.OFFEN,
             geloescht=True)

    ergebnis = datum_sync.synchronisiere_aufnahmedaten(
        sync_conn.conn, sync_conn.media_root)

    assert rufe == []
    assert ergebnis == {
        "datume_geschrieben": 0,
        "datum_nicht_schreibbar": 0,
        "datum_fehler": 0,
    }


# ───────────── Ingest seitet das Flag für NEUE Zeilen ─────────────


def test_ingest_seedet_flag_neue_zeilen(tmp_path):
    """Neue Ingest-Zeilen starten SYNCHRONISIERT (Datum kam AUS der
    Datei) bzw. NULL ohne Datum — die Historienannahme des Issues."""
    wurzel = tmp_path / "media"
    (wurzel / "Urlaub").mkdir(parents=True)
    if EXIFTOOL_DA:
        make_jpeg_echt(wurzel / "Urlaub", "mit_datum.jpg")
        from tests.catalog_testutil import setze_exif_datetime_original
        setze_exif_datetime_original(
            wurzel / "Urlaub" / "mit_datum.jpg", "2024:06:01 08:30:00")
    make_jpeg_echt(wurzel / "Urlaub", "ohne_datum.jpg")

    conn = open_database(str(tmp_path / "viewer.sqlite3"))
    try:
        ensure_schema(conn)
        ingest(scan_images(str(wurzel)), conn, root=str(wurzel))
        conn.commit()
        if EXIFTOOL_DA:
            (_, flag) = conn.execute(
                "SELECT aufgenommen, datum_synchro FROM images"
                " WHERE path_rel='Urlaub/mit_datum.jpg'").fetchone()
            assert flag == 1  # SYNCHRONISIERT: Datei ist die Quelle
        (flag_ohne,) = conn.execute(
            "SELECT datum_synchro FROM images"
            " WHERE path_rel='Urlaub/ohne_datum.jpg'").fetchone()
        # Ohne EXIF-Wert (bzw. ohne exiftool): Flag irrelevant = NULL.
        assert flag_ohne is None
    finally:
        conn.close()


# ───────────── (2) UI-Edit-Pfad: OFFEN in derselben Tx ─────────────


GERAETE_TOKEN = "tb41-geraet-token"


@pytest.fixture()
def exif_client(tmp_path):
    """App wie in tests/test_routes_exif.exif_umgebung (Minimal-Nachbau:
    temp Stamm, zwei echte JPEGs, gefüllter Index)."""
    wurzel = tmp_path / "images"
    (wurzel / "Urlaub").mkdir(parents=True)
    make_jpeg_echt(wurzel / "Urlaub", "a.jpg")
    settings = Settings(
        media_path=str(wurzel),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    client = TestClient(create_app_from(settings))
    with client:
        conn = sqlite3.connect(settings.db_path)
        try:
            init_database(conn)
            ensure_schema(conn)
            ingest(scan_images(str(wurzel)), conn, root=str(wurzel))
            # Flag-Startstand: SYNCHRONISIERT (wie nach Migration/Lauf):
            conn.execute(
                "UPDATE images SET datum_synchro = 1, aufgenommen ="
                " '2024-01-02T03:04:05'")
            flag_namen = ("download", "upload", "rotate", "mark_private",
                          "edit_description", "edit_capture_date")
            werte = [1 if f == "edit_capture_date" else 0
                     for f in flag_namen]
            platzhalter = ", ".join("?" * len(flag_namen))
            cur = conn.execute(
                f"INSERT INTO users (email, {', '.join(flag_namen)},"
                " created_at) VALUES (?, " + platzhalter + ", ?)",
                ("markierer@example.org", *werte,
                 "2026-12-09T00:00:00+00:00"),
            )
            moment = "2026-12-09T00:00:00+00:00"
            conn.execute(
                "INSERT INTO devices (user_id, token_hash, label,"
                " created_at, last_seen_at) VALUES (?, ?, 'T', ?, ?)",
                (cur.lastrowid, hash_token(GERAETE_TOKEN), moment, moment),
            )
            conn.commit()
        finally:
            conn.close()
    client.cookies.set("device_token", GERAETE_TOKEN)
    return SimpleNamespace(client=client, settings=settings)


def create_app_from(settings):
    from app.main import create_app
    return create_app(settings=settings)


def test_capture_date_edit_setzt_flag_offen_in_selbiger_db_write(
        exif_client, monkeypatch):
    """UI-Edit-Pfad: EIN UPDATE (mtime UND datum_synchro = OFFEN), ein
    Commit — im Strukturnagel 'SET mtime = ?, datum_synchro = ?' und im
    Endstand sichtbar."""
    monkeypatch.setattr(
        exif_ops, "set_datetime_original", lambda pfad, zeit: None)
    monkeypatch.setattr(exif_ops, "get_orientation", lambda pfad: None)

    antwort = exif_client.client.post(
        "/api/images/Urlaub/a.jpg/capture-date",
        json={"datetime": "2026-05-04T10:11:12"},
    )
    assert antwort.status_code == 200

    conn = sqlite3.connect(exif_client.settings.db_path)
    try:
        mtime, flag = conn.execute(
            "SELECT mtime, datum_synchro FROM images"
            " WHERE path_rel='Urlaub/a.jpg'").fetchone()
    finally:
        conn.close()
    assert mtime is not None
    assert flag == 0  # OFFEN — SOFORT, nicht erst Nachtlauf


def test_capture_date_strukturnagel_ein_update_statement():
    """Strukturnagel: mtime-Frischhaltung und Flag-Reset passieren in
    DEMSELBEN UPDATE-Statement (routes_exif), nicht als zweite Tx."""
    import inspect

    from app import routes_exif
    quelle = inspect.getsource(routes_exif)
    assert "datum_synchro" in quelle
    # GENAU EIN kombiniertes Statement im mtime-Pfad:
    assert "SET mtime = ?, datum_synchro = ?" in quelle


# ───────────── Nachtlauf-Integration (Bericht verzahnt) ─────────────


@pytest.mark.skipif(not EXIFTOOL_DA, reason="exiftool fehlt")
def test_nachtlauf_syncs_phase_fliesst_in_den_bericht(tmp_path, monkeypatch):
    """Ende-zu-Ende: Ingest läuft, dann Sync-Phase — ein OFFEN-JPEG
    faktisch beschrieben (exiftool-Echtlauf), Bericht trägt
    datume_geschrieben=1 / fehler.datum_schreib=0; der PNG-Bruder geht
    auf NICHT_SCHREIBBAR und erscheint als datum_nicht_schreibbar=1.
    Zeilen werden mit ihrem ECHTEN Datei-mtime gesät (Struktur-Update
    des Ingest bleibt aus → aufgenommen-Seed überlebt; der EXIF-Wert in
    der JPEG-Datei macht die Lesung konsistent)."""
    import os as os_mod

    from app.nachtlauf import lese_bericht
    from tests.catalog_testutil import setze_exif_datetime_original

    media = tmp_path / "media" / "Urlaub"
    media.mkdir(parents=True)
    jpg = make_jpeg_echt(media, "nachtfoto.jpg")
    png = make_png_echt(media, "bildschirmfoto.png")
    setze_exif_datetime_original(jpg, "2024:06:01 08:30:00")
    db_path = str(tmp_path / "viewer.sqlite3")

    # Vorbewohnende Zeilen im OFFEN-Stand (als hätte der UI-Edit gegriffen):
    conn = open_database(db_path)
    try:
        ensure_schema(conn)
        for datei, path_rel, datum in (
                (jpg, "Urlaub/nachtfoto.jpg", "2024-06-01T08:30:00"),
                (png, "Urlaub/bildschirmfoto.png", "2024-06-01T09:00:00")):
            conn.execute(
                "INSERT INTO images (path_rel, album, aufgenommen,"
                " datum_synchro, mtime, scanned_at)"
                " VALUES (?, 'Urlaub', ?, 0, ?, '2026-12-09T03:00:00+00:00')",
                (path_rel, datum, os_mod.stat(datei).st_mtime),
            )
        conn.commit()
    finally:
        conn.close()

    from app.medienstamm import Medienziele

    naechtlicher_rescan(medienziele=Medienziele(
        media_path=str(tmp_path / "media"), db_path=db_path))

    conn = open_database(db_path)
    try:
        flags = dict(conn.execute(
            "SELECT path_rel, datum_synchro FROM images"))
    finally:
        conn.close()
    assert flags["Urlaub/nachtfoto.jpg"] == 1     # SYNCHRONISIERT
    assert flags["Urlaub/bildschirmfoto.png"] == 2  # NICHT_SCHREIBBAR

    # Und in der Datei steht danach das EXIF-Datum:
    from app.exif_ops import get_datetime_original
    assert get_datetime_original(str(jpg)) == "2024-06-01T08:30:00"

    bericht = lese_bericht(db_path)
    assert bericht["datume_geschrieben"] == 1
    assert bericht["datum_nicht_schreibbar"] == 1
    assert bericht["fehler"]["datum_schreib"] == 0


# ───────────── Flags an den Konsumorten (Listen/API + Panel) ─────────────


def test_listen_und_metadaten_tragen_flag(tmp_path):
    """list_images_page / list_all_images_page / get_active_image reichen
    datum_synchro durch — Quelle des Panel-Indikators."""
    from app.catalog import (
        get_active_image, list_all_images_page, list_images_page,
    )

    conn = open_database(str(tmp_path / "viewer.sqlite3"))
    try:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO images (path_rel, album, aufgenommen,"
            " datum_synchro) VALUES ('Urlaub/a.jpg', 'Urlaub',"
            " '2024-06-01T08:30:00', 0)")
        conn.commit()

        seite = list_images_page(conn, "Urlaub", 1, 10)
        assert seite["items"][0]["datum_synchro"] == 0
        quer = list_all_images_page(conn, 1, 10)
        assert quer["items"][0]["datum_synchro"] == 0
        aktiv = get_active_image(conn, "Urlaub/a.jpg")
        assert aktiv["datum_synchro"] == 0
    finally:
        conn.close()


def test_panel_markierung_metadata_indicator_seams():
    """Seam-Nägel: viewer.html trägt das Indikator-Feld, viewer.js mappt
    die drei Zustände über TEXTE_KEYS auf den datumsync-Keyspace."""
    import re
    from pathlib import Path

    basis = Path(__file__).resolve().parent.parent
    html = (basis / "app" / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    assert 'id="md-datums-sync"' in html

    js = (basis / "app" / "static" / "js" / "viewer.js").read_text(
        encoding="utf-8")
    assert 'md-datums-sync' in js
    assert "datum_synchro" in js
    # Alle drei Zustände haben einen i18n-Key-Nachbarn (NULL → versteckt):
    for kurz in ("datumsync_offen", "datumsync_nicht_schreibbar",
                 "datumsync_synchronisiert"):
        assert re.search(rf"\b{kurz}:", js), f"TEXTE_KEYS-Eintrag {kurz} fehlt"


def test_datumsync_keyspace_vier_sprachig():
    """Presence-Nagel: Keyspace datumsync.* in allen vier Sprachdateien."""
    from test_i18n_json_schema import SPRACHEN, _flach, _lade

    erwartet = {
        "datumsync.synchronisiert",
        "datumsync.offen",
        "datumsync.nicht_schreibbar",
    }
    for sprache in SPRACHEN:
        keys = set(_flach(_lade(sprache)))
        fehlen = erwartet - keys
        assert not fehlen, f"{sprache}.json fehlt: {sorted(fehlen)}"
        assert _lade(sprache)["datumsync"]["offen"].strip()
