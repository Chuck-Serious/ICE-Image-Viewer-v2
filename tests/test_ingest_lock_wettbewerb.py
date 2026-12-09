"""#43a (Welle 6b, Block 1): Lock-Handling des Ingest gegen Seen-Writer.

Befund C (docs/reviews/2026-12-09-neustart-resilienz-befunde.md): der
Bulk-Rescan hielt die Schreibtransaktion über den GESAMTEN Ingest-Loop
offen; parall laufende seen-UPSERTs (Slideshow-Takt) stießen auf
`sqlite3.OperationalError: database is locked`.

Design-Antwort (bindend, Welle-6b-Spec Block 1):
- `catalog.ingest` commitet stückweise: BEGIN IMMEDIATE am Batch-Start,
  `conn.commit()` je 128 Scan-Einträgen (Konstante im Modul-Kopf, KEIN
  Env-Override — Creep-Regel); die Statistik zählt WEITERHIN über den
  GESAMTen Lauf (Idempotenz-Kontrakte aus TB-4 bleiben unverändert).
- `app.db.open_database`: PRAGMA busy_timeout als benannte Konstante.

Rot/Grün-Physik dieser Tests:
- Die strukturellen Nägel (BEGIN-IMMEDIATE-Position, Konstante,
  busy_timeout-Wert) sind im ALT-Stand rot.
- Die Dual-Writer-Probe trennt ALT/NEU über die Überlappungs-Aussage:
  im ALT-Stand kann der Seen-Writer seine UPSERTs erst NACH Ingest-Ende
  durchbringen (eine Lang-Transaktion hält die Schreibsperre); im
  NEU-Stand gelingen seen-Commits INNERHALB des Ingest-Zeitfensters —
  sonst könnte ein paralleler Writer gar nicht dazwischenkommen.
- Runde 2 der Probe (Merge-Review #41, Blocker 3, 2026-12-09) wiederholt
  den Überlappungs-Nagel gegen die NACHTLAUF-SYNC (datum_sync, #43a-Ver-
  trag auch dort: ACK-Batches statt einer Loop-Dauer-Schreibtx).
"""

import sqlite3
import threading
import time
from pathlib import Path

from app.catalog import INGEST_BATCH_GROESSE, ensure_schema, ingest
from app.db import BUSY_TIMEOUT_MS, open_database
from app.schema import init_database
from app.views_state import ensure_views_schema, markiere_gesehen

REPO_ROOT = Path(__file__).resolve().parent.parent


# ─────────────── Strukturnnägel (Spec Block 1, Beweise c+d) ───────────────


def test_batch_konstante_ist_128_und_wohnt_im_modulkopf_ohne_env_override():
    """Creep-Regel: Batching über Module-Konstante, KEIN Env-Override."""
    assert INGEST_BATCH_GROESSE == 128
    quelltext = (REPO_ROOT / "app" / "catalog.py").read_text(encoding="utf-8")
    assert "getenv" not in quelltext
    assert "os.environ" not in quelltext


def test_begin_immediate_steht_vor_der_ersten_dml_am_ingest():
    """EXPLAIN-Reset (Spec Block 1, Beweis c): BEGIN IMMEDIATE erscheint
    im Ingest-Skelett VOR der ersten DML — der Writer-Lock wird früh und
    ehrlich geholt, nicht erst beim (Batch-)Commit erlebt."""
    quelltext = (REPO_ROOT / "app" / "catalog.py").read_text(encoding="utf-8")
    ingest_koerper = quelltext[
        quelltext.index("def ingest("):quelltext.index("def soft_delete_pfad")
    ]
    assert "BEGIN IMMEDIATE" in ingest_koerper
    assert (
        ingest_koerper.index("BEGIN IMMEDIATE")
        < ingest_koerper.index("INSERT INTO images")
    )


def test_busy_timeout_am_connection_fabrikat_genagelt(tmp_path):
    """Beweis (d): PRAGMA busy_timeout liest den genadelten Wert zurück."""
    assert BUSY_TIMEOUT_MS == 5000
    conn = open_database(str(tmp_path / "viewer.sqlite3"))
    try:
        wert = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert wert == BUSY_TIMEOUT_MS
    finally:
        conn.close()


# ─────────── Statistik über den GESAMTen Lauf (Regression, TB-4) ───────────


def test_statistik_zaehlt_ueber_den_gesamten_lauf_und_batchgrenzen():
    """400 Scan-Einträge = 4 Batches à 128: die Statistik aggregiert über
    den GESAMTen Lauf (added=400), NICHT je Batch; zweiter Lauf fällt auf
    0/0/0 (Idempotenz-Kontrakt TB-4 bleibt unverändert)."""
    pfade = [f"Welle/f{n:04d}.png" for n in range(400)]
    assert len(pfade) > 3 * INGEST_BATCH_GROESSE

    conn = sqlite3.connect(":memory:")
    try:
        statistik = ingest(pfade, conn)
        assert statistik == {
            "added": 400, "updated": 0, "deleted_soft": 0,
            "zwillinge_konvertiert": 0,
            "zwillinge_registriert": 0,
            "zwillinge_fehler": 0,
        }
        bestand = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT path_rel) FROM images"
        ).fetchone()
        assert bestand == (400, 400)

        statistik_zwei = ingest(pfade, conn)
        assert statistik_zwei == {
            "added": 0, "updated": 0, "deleted_soft": 0,
            "zwillinge_konvertiert": 0,
            "zwillinge_registriert": 0,
            "zwillinge_fehler": 0,
        }
        bestand_zwei = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT path_rel) FROM images"
        ).fetchone()
        assert bestand_zwei == (400, 400)
    finally:
        conn.close()


# ───────────────────────── Dual-Writer-Probe (Beweis b) ───────────────────


def test_dual_writer_probe_bulk_ingest_neben_seen_writes(tmp_path):
    """Bulk-Ingest (viele Zeilen) und parallele seen-UPSERTs auf einer
    echten SQLite-Datei: kein IntegrityError, kein OperationalError
    'database is locked', Endbestand statistisch konsistent.

    Überlappungs-Nagel: mindestens EIN seen-Commit muss VOLLZUG (inkl.
    Commit-Rückkehr) INNERHALB des Ingest-Zeitfensters liegen — genau das
    wird erst durch stückweises Committen möglich. Der Endbestand zählt
    ehrlich gegen die Platte: COUNT(images) == Seed + Ingest, alle
    seen-UPSERTs ohne Fehler durchgebracht und dauerhaft."""

    db_pfad = str(tmp_path / "viewer.sqlite3")

    # Seed: Schema + 200 existierende Bilder (IDs 1..200), auf die der
    # Seen-Writer im Wettkampf trifft — Mimik: Bestand + laufender Rescan.
    seed = open_database(db_pfad)
    try:
        init_database(seed)
        ensure_schema(seed)  # images/private_marks (Portal-Schema allein reicht nicht)
        ensure_views_schema(seed)
        seed.executemany(
            "INSERT INTO images (path_rel, album, scanned_at)"
            " VALUES (?, 'Alt', '2026-12-01T00:00:00+00:00')",
            [(f"Alt/f{n:04d}.png",) for n in range(200)],
        )
        seed.commit()
    finally:
        seed.close()

    neue_pfade = [f"Neu/f{n:05d}.png" for n in range(5000)]

    barrier = threading.Barrier(2)
    fertig = threading.Event()
    protokoll: list[tuple] = []          # ('ingest'|'seen', start, ende, …)
    schreib_fehler: list[str] = []
    laeuft_fehler: list[str] = []
    seen_erfolge: set[int] = set()

    def laeuft_ingest() -> dict:
        conn_a = open_database(db_pfad)
        try:
            barrier.wait()
            start = time.monotonic()
            statistik = ingest(neue_pfade, conn_a)
            conn_a.commit()
            ende = time.monotonic()
            protokoll.append(("ingest", start, ende))
            return statistik
        except Exception as fehler:  # noqa: BLE001 — sichtbar machen, nicht fressen
            laeuft_fehler.append(f"{type(fehler).__name__}: {fehler}")
            raise
        finally:
            fertig.set()
            conn_a.close()

    def schreibt_seen() -> None:
        conn_b = open_database(db_pfad)
        try:
            barrier.wait()
            versaenge = 0
            while not fertig.is_set() and versaenge < 200_000:
                versaenge += 1
                bild_id = 1 + (versaenge % 200)
                try:
                    start = time.monotonic()
                    markiere_gesehen(conn_b, 7, bild_id)
                    conn_b.commit()
                    ende = time.monotonic()
                    protokoll.append(("seen", start, ende, bild_id))
                    seen_erfolge.add(bild_id)
                except (sqlite3.OperationalError, sqlite3.IntegrityError) as fehler:
                    schreib_fehler.append(f"{type(fehler).__name__}: {fehler}")
                # Realistisches Tempo (Slideshow-Abstand skaliert): kleine
                # Luken zwischen den Writes — der Ingest-Lauf bekommt die
                # Batch-Grenzen FAIR zu fassen (kein Mikrosekunden-Verhungern).
                time.sleep(0.001)
        finally:
            conn_b.close()

    ingest_ergebnis: list[dict] = []

    def kapsel_ingest() -> None:
        ingest_ergebnis.append(laeuft_ingest())

    thread_a = threading.Thread(target=kapsel_ingest)
    thread_b = threading.Thread(target=schreibt_seen)
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=60)
    thread_b.join(timeout=60)
    assert not thread_a.is_alive() and not thread_b.is_alive(), \
        "Dual-Writer-Probe hing im Deadlock/Busy-Endlos"

    # Kein Lock-/Integritaetsfehler auf der Seen-Seite, kein Ingest-Fehler:
    assert schreib_fehler == [], (
        f"Seen-Writer stieß auf {len(schreib_fehler)} Fehler, "
        f"z. B. {schreib_fehler[:3]}"
    )
    assert laeuft_fehler == [], (
        f"Ingest-Lauf meldete {len(laeuft_fehler)} Fehler: {laeuft_fehler}"
    )

    # Statistik über den gesamten Lauf, Batch-Grenzen unsichtbar; die
    # 200er Alt-Kohorte wird vom Scannen der NEU-Pfade weich gelöscht
    # (Soft-Delete-Kontrakt, TB-4) — deleted_soft zählt sie mit:
    statistik = ingest_ergebnis[0]
    assert statistik == {
        "added": 5000, "updated": 0, "deleted_soft": 200,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }

    # Überlappungsnagel: ein seen-Commit liegt INNERHALB des Ingest-
    # fensters — nur mit stückweisem Committen möglich.
    ingest_fenster = next(p for p in protokoll if p[0] == "ingest")
    _, ing_start, ing_ende = ingest_fenster
    seen_im_fenster = [
        p for p in protokoll
        if p[0] == "seen" and ing_start < p[2] < ing_ende
    ]
    assert seen_im_fenster, (
        "Kein einziger seen-Commit landete im Ingest-Zeitfenster — "
        "der Ingest hält die Schreibsperre offensichtlich stückweise "
        "NICHT frei."
    )

    # Endbestand konsistent & dauerhaft (frische Verbindung = Plattenspiegel):
    kontroll = open_database(db_pfad)
    try:
        zeilen = kontroll.execute(
            "SELECT"
            " (SELECT COUNT(*) FROM images),"
            " (SELECT COUNT(DISTINCT path_rel) FROM images),"
            " (SELECT COUNT(*) FROM image_views),"
            " (SELECT COUNT(DISTINCT user_id || ':' || image_id)"
            "   FROM image_views)"
        ).fetchone()
    finally:
        kontroll.close()
    images, images_eindeutig, views, views_eindeutig = zeilen
    assert (images, images_eindeutig) == (5200, 5200)
    # Jeder erfolgreiche UPSERT liegt genau EINmal je (user, image) vor;
    # keine halben/verschollenen Writes:
    assert views == views_eindeutig == len(seen_erfolge)

    # ══════════ Runde 2 (#41 Teil B / #43a): Sync-Phase ↔ Seen-Writer ══════════
    # Merge-Review Blocker 3 (2026-12-09): der #43a-Phasenvertrag gilt
    # auch für die Nachtlauf-Sync — die Flag-ACKs müssen in kurzen
    # BEGIN-IMMEDIATE-Batches (SYNC_ACK_BATCH_GROESSE) geschrieben wer-
    # den, NIE in einer Transaktion, die über das ganze exiftool-Fenster
    # spannt. Probe im ingest-Muster: PARALLEL zur Sync-Phase läuft ein
    # seen-Writer; INNERHALB des Sync-Fensters muss mindestens EIN
    # seen-Commit landen (großzügig formuliert gegen SUITE-Last-Flackern:
    # bewusst >=1 statt einer exakten Rate — dokumentiert im Fix-Commit).
    from app.datum_sync import (SYNC_ACK_BATCH_GROESSE,
                                SYNCHRONISIERT, synchronisiere_aufnahmedaten)

    assert SYNC_ACK_BATCH_GROESSE == 128
    # .jpg-Paare (umbenannt, WEIL die statische Whitelist .png ohne
    # Versuch sofort auf NICHT_SCHREIBBAR stellt — das Spawn-Fenster,
    # um das es in dieser Runde geht, gibt es nur auf .jpg/-ähnlichen):
    sync_pfade = [pfad[:-4] + ".jpg" for pfad in neue_pfade[:1000]]
    vorbereitung = open_database(db_pfad)
    try:
        vorbereitung.executemany(
            "UPDATE images SET path_rel = ?,"
            " aufgenommen = '2024-06-01T08:30:00',"
            " datum_synchro = 0 WHERE path_rel = ?",
            list(zip(sync_pfade, neue_pfade[:1000])),
        )
        vorbereitung.commit()
    finally:
        vorbereitung.close()

    barrier_zwei = threading.Barrier(2)
    fertig_zwei = threading.Event()
    sync_fenster: list[tuple] = []       # (start, ende, ergebnis)
    seen_erfolge_sync: set[int] = set()
    schreib_fehler_zwei: list[str] = []
    laeuft_fehler_zwei: list[str] = []

    def laeuft_sync() -> None:
        conn_c = open_database(db_pfad)
        try:
            barrier_zwei.wait()
            start = time.monotonic()
            # Fake-Schreiber MIT kleinem Schlaf: theatralisch verlängert
            # das "exiftool"-Fenster pro Zeile — im ALT-Stand (eine
            # Loop-Dauer-Schreibtx) käme der Seen-Writer NICHT vorbei.
            ergebnis = synchronisiere_aufnahmedaten(
                conn_c, str(tmp_path),
                schreiber=lambda pfad, zeit: time.sleep(0.0005))
            ende = time.monotonic()
            sync_fenster.append((start, ende, ergebnis))
        except Exception as fehler:  # noqa: BLE001 — sichtbar, nicht fressen
            laeuft_fehler_zwei.append(f"{type(fehler).__name__}: {fehler}")
            raise
        finally:
            fertig_zwei.set()
            conn_c.close()

    def schreibt_seen_gegen_sync() -> None:
        conn_d = open_database(db_pfad)
        try:
            barrier_zwei.wait()
            versaenge = 0
            while not fertig_zwei.is_set() and versaenge < 200_000:
                versaenge += 1
                bild_id = 200 + (versaenge % 200) + 1  # 201..400 (Neu-Bestand)
                try:
                    start = time.monotonic()
                    markiere_gesehen(conn_d, 7, bild_id)
                    conn_d.commit()
                    ende = time.monotonic()
                    protokoll.append(("sync_seen", start, ende, bild_id))
                    seen_erfolge_sync.add(bild_id)
                except (sqlite3.OperationalError, sqlite3.IntegrityError) as fehler:
                    schreib_fehler_zwei.append(
                        f"{type(fehler).__name__}: {fehler}")
                time.sleep(0.001)
        finally:
            conn_d.close()

    thread_c = threading.Thread(target=laeuft_sync)
    thread_d = threading.Thread(target=schreibt_seen_gegen_sync)
    thread_c.start()
    thread_d.start()
    thread_c.join(timeout=60)
    thread_d.join(timeout=60)
    assert not thread_c.is_alive() and not thread_d.is_alive(), \
        "Sync-Dual-Writer-Probe hing im Deadlock/Busy-Endlos"

    assert schreib_fehler_zwei == [], (
        f"Seen-Writer stieß in der Sync-Runde auf "
        f"{len(schreib_fehler_zwei)} Fehler, z. B. {schreib_fehler_zwei[:3]}"
    )
    assert laeuft_fehler_zwei == [], (
        f"Sync-Lauf meldete {len(laeuft_fehler_zwei)} Fehler: "
        f"{laeuft_fehler_zwei}"
    )

    fenster_start, fenster_ende, sync_ergebnis = sync_fenster[0]
    assert sync_ergebnis["datume_geschrieben"] == 1000
    assert sync_ergebnis["datum_fehler"] == 0

    # Überlappungsnagel der Sync-Runde: mindestens EIN seen-Commit liegt
    # INNERHALB des Sync-Fensters — die ACK-Batches halten die Schreib-
    # sperre stückweise frei (#43a-Vertrag an der Sync-Phase).
    seen_im_sync_fenster = [
        p for p in protokoll
        if p[0] == "sync_seen" and fenster_start < p[2] < fenster_ende
    ]
    assert seen_im_sync_fenster, (
        "Kein einziger seen-Commit landete im Sync-Zeitfenster — die "
        "Sync-Phase hält die Schreibsperre offensichtlich NICHT stückweise "
        "frei (#43a-Vertrag an der Sync-Phase gebrochen)."
    )

    # Endstand auf der Platte (frische Verbindung): ALLE 1000 ACKs
    # SYNCHRONISIERT — und zwar ohne Rufender-Commit, die Sync schreibt
    # ihre Batches selbst fest (Commit-Bescheid im #43a-Vertrag):
    kontrolle_sync = open_database(db_pfad)
    try:
        (offen_uebrig,) = kontrolle_sync.execute(
            "SELECT COUNT(*) FROM images"
            " WHERE datum_synchro = 0 AND path_rel LIKE 'Neu/%'"
        ).fetchone()
        (flags_synchro,) = kontrolle_sync.execute(
            "SELECT COUNT(*) FROM images"
            " WHERE datum_synchro = ? AND path_rel IN (%s)"
            % ", ".join("?" * len(sync_pfade)),
            (SYNCHRONISIERT, *sync_pfade),
        ).fetchone()
    finally:
        kontrolle_sync.close()
    assert offen_uebrig == 0
    assert flags_synchro == len(sync_pfade)
    # Seen-Erfolge der Sync-Runde dauerhaft (kein halber Write):
    kontrolle_views = open_database(db_pfad)
    try:
        (views_sync,) = kontrolle_views.execute(
            "SELECT COUNT(DISTINCT image_id) FROM image_views"
            " WHERE user_id = 7 AND image_id IN (%s)"
            % ", ".join("?" * 200),
            tuple(range(201, 401)),
        ).fetchone()
    finally:
        kontrolle_views.close()
    assert views_sync == len(seen_erfolge_sync)
