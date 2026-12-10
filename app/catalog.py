"""Bildindex – Persistenz & Ingest (ADR-0006).

Datenmodell laut ADR-0006: Bild-Schluessel = Pfad relativ zum
Bildstamm (path_rel, UNIQUE). Geloeschte Dateien werden nur weich
markiert (deleted_at), weil Jellyfin dieselben Ordner nutzt und wir
niemals physische Dateien anfassen.

Ingester ist idempotent: wiederholte Aufrufe mit gleichem Scan
veraendern nichts (Statistik faellt auf 0, keine Duplikatzeilen).
"""

import logging
import os
import sqlite3
from datetime import datetime, timezone

from app.exif_ops import exiftool_da, get_datetime_original
from app.heic_zwilling import (
    ZWILLING_SUFFIX,
    bilde_zwilling_index,
    ist_heic,
    konvertiere_zu_jpg,
    uebernimme_datetime_original,
    zwilling_schluessel,
)
from app.media_scan import album_of
from app.datum_sync import SYNCHRONISIERT
from app.views_state import ensure_views_schema


#: Resilienz-Logger wie in app/medienstamm.py / app/wartung.py
#: (journalctl-freundlich, Grossbuchstaben-Keywords).
RESILIENZ_LOGGER = logging.getLogger("ice.resilienz")

#: Transaktionsumfang des Ingest —
#: stückweise Committierung je SCAN-Batch. Bisher hielt der Ingest die
#: Schreibtransaktion über den GESAMTen Loop offen (inkl. exiftool-Spawns
#: je neuem/geändertem File); parall laufende seen-UPSERTs stießen auf
#: 'database is locked' (500er). Konvention (bindend, Welle-6b-Spec):
#: BEGIN IMMEDIATE am Batch-Start (Writer-Lock früh und ehrlich holen,
#: statt den Konflikt erst am COMMIT zu erleben), conn.commit() nach
#: JEDEM Batch von INGEST_BATCH_GROESSE Scan-Einträgen. Die Statistik
#: zählt WEITERHIN über den GESAMTen Lauf (Idempotenz-Kontrakte
#: bleiben unverändert). Konstante im Modul-Kopf, KEIN Env-Override
#: (Creep-Regel).
INGEST_BATCH_GROESSE = 128

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path_rel    TEXT UNIQUE NOT NULL,
    album       TEXT NOT NULL,
    mtime       REAL,
    taken_at    TEXT,
    aufgenommen  TEXT,
    has_jpg_zwilling INTEGER NOT NULL DEFAULT 0,
    datum_synchro INTEGER,
    beschreibung TEXT,
    scanned_at  TEXT,
    deleted_at  TEXT
);

-- Quersicht 'Alle Alben': LIKE-freie Querliste ohne Album-Bound
-- laeuft sortiert nach (album, path_rel) ueber den gesamten Bestand –
-- zusammengesetzter Index macht Paging dort zu einem Indexbereichs-Scan.
CREATE INDEX IF NOT EXISTS idx_images_album_path_rel ON images(album, path_rel);

-- Privat-Markierung (ADR-0006): GLOBAL pro Bild, nicht pro
-- Benutzer. marked_by traegt den LETZTEN Markierer (Upsert); die
-- historische Vereinfachung ist in app/privacy.py dokumentiert.
CREATE TABLE IF NOT EXISTS private_marks (
    image_id   INTEGER PRIMARY KEY REFERENCES images(id) ON DELETE CASCADE,
    marked_by  INTEGER NOT NULL REFERENCES users(id),
    marked_at  TEXT NOT NULL
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Legt Tabellen/Indizes an (idempotent, CREATE IF NOT EXISTS).

    Das Aufnahmedatum ``aufgenommen`` kommt zusaetzlich als
    ISOLIERTER ALTER-Block herein — bestehende Installationen werden
    datenerhaltend nachgerüstet (Stil-Rubrik app/schema.py).

    -- Redundanz-Abbau: der Einzellindex
    ``idx_images_album`` (album) ist ein reines Präfix des Verbundindex
    ``idx_images_album_path_rel`` (album, path_rel); er kostete beim
    Ingest jede Änderung DREIFACH (Zeile + zwei Indexpfade) ohne
    Plannutzen. Idempotenter DROP im Ensure-Stil (DROP INDEX IF EXISTS):
    bei Bestandsdatenbanken fällt er weg, auf frischen wird er gar
    nicht erst angelegt — die Album-/Quersichtpfade laufen weiter über
    den Verbundindex (EXPLAIN-Beweis in tests/test_fk_indizes.py).
    """
    conn.executescript(SCHEMA_SQL)
    conn.execute("DROP INDEX IF EXISTS idx_images_album")
    _rueste_aufgenommen_nach(conn)
    _rueste_has_jpg_zwilling_nach(conn)
    _rueste_datum_synchro_nach(conn)
    _rueste_beschreibung_nach(conn)


#: TB-10 (#46-Vorläufer): Spalten-Nachruestung der images-Tabelle im
#: vertrauten Format (Spaltenname, SQL-Typdefinition). Semantik:
#: freie Benutzer-Beschreibung je Bild, TEXT; NULL = keine Beschreibung
#: ('leer = löschen' im Endpunkt, Muster wie signalnummer-Abmeldung).
_BESCHREIBUNG_SPALTEN_IMAGES: tuple[tuple[str, str], ...] = (
    ("beschreibung", "TEXT"),
)


def _rueste_beschreibung_nach(conn: sqlite3.Connection) -> None:
    """images.beschreibung datenerhaltend nachruesten (TB-10).

    Idempotent per PRAGMA table_info — frische Datenbanken tragen die
    Spalte schon im CREATE oben, hier bleibt der Lauf wirkungslos.
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")
    }
    for name, typdefinition in _BESCHREIBUNG_SPALTEN_IMAGES:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE images ADD COLUMN {name} {typdefinition}"
            )


#: Spalten-Nachruestung der images-Tabelle, Format wie in
#: app/schema.py (_NACHTRAEGLICHE_SPALTEN): (Spaltenname, SQL-Typdefinition).
#: Semantik: DateTimeOriginal je Datei, TEXT, ISO-8601 (naiv); NULL =
#: kein EXIF-Wert (PNG ohne EXIF bleibt legitim, Anzeige '-').
_AUFNAHME_SPALTEN_IMAGES: tuple[tuple[str, str], ...] = (
    ("aufgenommen", "TEXT"),
)


#: Spalten-Nachruestung der images-Tabelle,
#: Format wie in app/schema.py (_NACHTRAEGLICHE_SPALTEN): (Spaltenname,
#: SQL-Typdefinition). Semantik: HEIC-JPG-Zwilling bestandsgleich
#: neben dem Original (Ticket-Entscheid Modell A); 0 = keins bekannt,
#: 1 = Zwilling vorhanden (Bestandspaare registriert, Nachtlauf hat
#: konvertiert). Kein Bezug aufs Dateisystem in der Migration — der
#: Nachtlauf registriert/converte beim nächsten Rescan selbst.
_ZWILLING_SPALTEN_IMAGES: tuple[tuple[str, str], ...] = (
    ("has_jpg_zwilling", "INTEGER NOT NULL DEFAULT 0"),
)


def _rueste_aufgenommen_nach(conn: sqlite3.Connection) -> None:
    """images.aufgenommen datenerhaltend nachruesten.

    Idempotent per PRAGMA table_info — frische Datenbanken tragen die
    Spalte schon im CREATE oben, hier bleibt der Lauf wirkungslos.
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")
    }
    for name, typdefinition in _AUFNAHME_SPALTEN_IMAGES:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE images ADD COLUMN {name} {typdefinition}"
            )


def _rueste_has_jpg_zwilling_nach(conn: sqlite3.Connection) -> None:
    """images.has_jpg_zwilling nachruesten.

    Datenerhaltend/idempotent per PRAGMA table_info — exakt das
    ALTER-Muster (_rueste_aufgenommen_nach); frische Datenbanken tragen
    die Spalte schon im CREATE oben, hier bleibt der Lauf wirkungslos.
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")
    }
    for name, typdefinition in _ZWILLING_SPALTEN_IMAGES:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE images ADD COLUMN {name} {typdefinition}"
            )


#: Spalten-Nachruestung der images-Tabelle im
#: vertrauten Format (Spaltenname, SQL-Typdefinition). Semantik (bindend,
#: INTEGER mit NULL-Semantik — 1 SYNCHRONISIERT,
#: 0 OFFEN, 2 NICHT_SCHREIBBAR, NULL 'kein Aufnahmedatum, Flag irrele-
#: vant'. Migrationstext: Initialbestand SYNCHRONISIERT wo aufgenommen
#: NOT NULL (das historische Datum kam AUS der Datei), sonst NULL.
_DATUM_SYNCHRO_SPALTEN_IMAGES: tuple[tuple[str, str], ...] = (
    ("datum_synchro", "INTEGER"),
)


def _rueste_datum_synchro_nach(conn: sqlite3.Connection) -> None:
    """images.datum_synchro datenerhaltend nach-

    rüsten — ALTER-Muster (PRAGMA-gated, idempotent; frische DBs
    tragen die Spalte schon im CREATE). Die Migrations-Rückfüllung
    läuft bewusst nur im frisch ge-ALTERten Zweig (Spalte brandneu ⇒
    überall NULL): aufgenommen NOT NULL → SYNCHRONISIERT, sonst NULL
    (Flag irrelevant). Keine Anfassung der Datums-WERTE (datenerhaltend);
    zweite Läufe sehen die Spalte und tun nichts (idempotent).
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(images)")
    }
    for name, typdefinition in _DATUM_SYNCHRO_SPALTEN_IMAGES:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE images ADD COLUMN {name} {typdefinition}"
            )
            conn.execute(
                "UPDATE images SET datum_synchro = CASE"
                " WHEN aufgenommen IS NOT NULL THEN 1 ELSE NULL END"
            )


def _jetzt_iso() -> str:
    """UTC-Zeitstempel im ISO-Format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _lese_aufnahme(datei: str | None) -> str | None:
    """DateTimeOriginal je Datei lesen; Lesefehler -> None.

    Kein einziges Dateiproblem darf den Ingest sprengen: exiftool-Fehler
    (korrupte Bytes, Kommando-Niete) tauchen als NULL durch — der
    naechste Rescan versucht es ohnehin wieder. Das
    gilt SINNGEMAESS auch fuer ein fehlendes exiftool-Binary
    (FileNotFoundError ist ein OSError und wurde vorher NICHT
    gefangen — im Phase-1b-Kreis lief es als Konvertier-Fehler durch).
    Der Aufrufer entscheidet per exiftool_da()-Gate, ob es ueberhaupt
    einen Versuch gibt; dieser Fang ist die defensive zweite Linie.
    """
    if datei is None:
        return None
    try:
        return get_datetime_original(datei)
    except (RuntimeError, OSError):
        return None


def ingest(
    scan_result: list[str],
    conn: sqlite3.Connection,
    root: str | None = None,
) -> dict[str, int]:
    """Idempotenter Upserter über die Scan-Ergebnisse.

    - Neue Pfade werden angelegt (added).
    - Bekannte Pfade werden aktualisiert, sobald mtime/Album/Loesch-
      zustand abweichen (updated); unveränderte bleiben unangetastet,
      dadurch ist der zweite Aufruf beobachtbar wirkungslos.
    - Bilder, die im Scan fehlen, bekommen deleted_at gesetzt
      (Soft-Delete, deleted_soft); ihre Zeile bleibt bestehen.
    - Wieder auftauchende Dateien werden reaktiviert.

    root (optional): Wenn gesetzt, wird mtime je Datei mitgeschrieben;
    ohne root bleibt mtime NULL (Scan-Signatur liefert nur Pfade).

    Aufnahmedatum-Readout: Beim Ingest liest exiftool
    DateTimeOriginal je Datei EINMAL und schreibt ``aufgenommen``
    (ISO-8601) — neu angelegte Zeilen, strukturelle Updates (mtime/
    Album/Reaktivierung) sowie Altbestand mit NULL ("Nacht-Rescan
    fuellt NULLs auf"); NULL-Ergebnis (kein EXIF, defekte Lesung)
    bleibt legitim und kostet den Retry beim naechsten Rescan.

    -- Transaktionsumfang: Der Lauf
    gliedert sich in zwei Phasen:

    1. LESERPHASE (ohne Schreibsperre): je Pfad einmalig mtime-Stat und
       — nur bei Lesepflicht (neu/geändert/NULL-Aufnahme) — der
       exiftool-Spawn. Die teuren Dateisystem-/Subprozess-Kosten liegen
       damit AUSSERHALB jeglicher Schreibtransaktion; ein 128er-Batch
       hält den Writer-Lock nur noch für reine DML (Microsekunden statt
       Sekunden-Spawns).
    2. SCHREIBPHASE je BATCH (INGEST_BATCH_GROESSE Scan-Einträgen):
       BEGIN IMMEDIATE am Batch-Start, alle DML des Batches, dann
       conn.commit() — ein paralleler Seen-Writer kommt je Batch-Grenze
       vorbei (Dual-Writer-Probe, tests/test_ingest_lock_wettbewerb.py).

    Die Statistik (added/updated/deleted_soft) zählt WEITERHIN über den
    GESAMTen Lauf — die Batch-Grenzen sind beobachtbar UNSICHTBAR
    (Idempotenz-Kontrakte, Dubletten-Abwehr).

    -- HEIC-JPG-Zwillings-Pipeline: In derselben
    Zwei-Phasen-Struktur läuft zusätzlich Phase 1b (Konvertierung/
    Erkennung in der LESERPHASE, Flag-Schreibung in der SCHREIBPHASE,
    siehe app/heic_zwilling). Die Rückgabe führt die drei neuen Zähler
    zwillinge_konvertiert/zwillinge_registriert/zwillinge_fehler mit —
    sie zählen ebenfalls über den Gesamten Lauf und werden über den
    Statistik-Pfad (RESCAN_STATISTIK / Prozess-Cache) für den
    Nachtbericht durchgereicht. Ohne root ruht die Pipeline.
    """
    ensure_schema(conn)
    jetzt = _jetzt_iso()

    #: exiftool eine Verbindungsperiode lang nur nutzen, wenn es
    #: vorhanden ist UND es Dateien zu lesen gibt (root gesetzt).
    durft_lesen = root is not None and exiftool_da()

    bestaand: dict[str, tuple] = {
        zeile[0]: zeile[1:]
        for zeile in conn.execute(
            "SELECT path_rel, album, mtime, deleted_at, aufgenommen,"
            " has_jpg_zwilling FROM images"
        )
    }

    # ── Phase 1: Leserphase — Scan deduplizieren, mtime + EXIF lesen.
    # dict.fromkeys behält die Scan-Reihenfolge und wirft Dubletten im
    # SCAN-ERGEBNIS raus (Guard am EINEN Kern, weil
    # alle Rescan-Herkünfte serve/watcher/cli durch ingest laufen): ein
    # einmal gesehener Pfad zählt GENAU EINMAL — weder Statistik noch
    # Bestand ändern sich gegenüber einem dublettenfreien Scan.
    eindeutig: list[str] = list(dict.fromkeys(scan_result))

    verarbeitet: dict[str, tuple] = {}
    for path_rel in eindeutig:
        album = album_of(path_rel)
        mtime: float | None = None
        datei: str | None = None
        if root is not None:
            datei = os.path.join(root, *path_rel.split("/"))
            try:
                mtime = os.stat(datei).st_mtime
            except OSError:
                mtime = None
        alt = bestaand.get(path_rel)
        aufnahme: str | None = None
        lies_aufnahme = (
            durft_lesen
            and datei is not None
            and (alt is None or mtime != (alt[1] if alt else None)
                 or (alt[3] if alt else None) is None)
        )
        if lies_aufnahme:
            aufnahme = _lese_aufnahme(datei)
        verarbeitet[path_rel] = (album, mtime, aufnahme)

    # ── Phase 1b: HEIC-JPG-Zwillings-Pipeline — schweres Dekodie-
    # ren/Encodieren wie die exiftool-Lesung bewusst AUSSERHALB jeglicher
    # Schreibtx (Phasenvertrag bleibt unangetastet). Ohne root (nur
    # Pfadsignatur) gibt es keine Dateiarbeit: Pipeline stillgelegt.
    #
    # - Bestands-Paar befindet sich im Scan (case-insensitive, .jpg/.jpeg):
    #   nur REGISTRIEREN (Flag in der Schreibphase), Zähler
    #   zwillinge_registriert — die JPG-Datei wird NICHT angefasst.
    # - HEIC ohne Zwilling: Konvertierung mit pillow-heif (bindend, im
    #   Python-Prozess), Zwilling MIT DEMSELBEN Basisnamen (.jpg) NEBEN
    #   dem Original; DateTimeOriginal des HEIC wandert per exiftool in
    #   den Zwilling (Koppel Datumssync) — das Datum wird hierfür
    #   bewusst JEDEM Konvertierer frisch gelesen, unabhängig vom
    #   lies_aufnahme-Gate (das nur bei neu/ändert/NULL öffnet).
    # - MISSERFOLG (Korruption, exiftool-Ausfall): Zähler
    #   zwillinge_fehler, der Scan-Durchlauf läuft NORMAL weiter — ein
    #   einzelner Fehler killt den Lauf nicht (Ticket-Point c). Halbgare
    #   Zwillingsziele räumt der Konvertierer selbst ab.
    #
    # Rollentrennung/Degradation: Der KONVERTIERER ist
    # pillow-heif (im Python-Prozess, binaerfrei); nur die DateTime-
    # Original-UEBERNAHME braucht exiftool. Feilt das Binary, wird
    # TROTZDEM konvertiert — bewusst OHNE EXIF-Transfer (Zwilling ohne
    # Aufnahmedatum) und einmalig mit ZWILLING_OHNE_EXIFTOOL-Warnung
    # auf ice.resilienz. Das Gate (exiftool_da) ist damit in Phase 1b
    # SYMMETRISCH zu Phase 1; Leseschocks (RuntimeError wie OSError/
    # fehlendes Binary) tauchen als NULL durch und kosten keinen
    # Fehlerzaehler mehr.
    #
    # Datums-Rueckfall: Scheitert die frische Lesung
    # (None), faellt die Uebernahme auf das Bestands-Aufnahmedatum der
    # DB-Zeile (Spalte ``aufgenommen``, Backfill) zurueck, BEVOR der
    # Flag gesetzt wird — ein datumsloser Zwilling mit Flag entsteht
    # nur noch, wenn gar keine bekannte gute Datumquelle existierte
    # (HEIC trug nie EXIF). Scheitert hingegen der KONVERTIER- oder
    # TRANSFER-Schriftzug selbst, zaehlt zwillinge_fehler mit
    # ZWILLING_KONVERT_FEHLT-Warnung (Pfad + Grund) und der Flag bleibt
    # ungesetzt — der naechste Nachtlauf wiederholt sauber.
    #
    # Der neu geschriebene Zwilling landet erst beim NÄCHSTEN physischen
    # Scan (nächster Nachtlauf) als regulärer Katalogzutritt — dieser
    # Lauf ingestet nur das HEIC selbst. Damit bleibt der Ingest strikt
    # idempotent RÜCKGESPIELT auf seinen Aufruf: derselbe scan_result
    # liefert dieselben Zeilen, nichts wird weichgelöscht.
    zwilling_statistik = {
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }
    zwilling_aktion: dict[str, str] = {}  # path_rel -> konvertiert/registriert
    if root is not None:
        zwilling_index = bilde_zwilling_index(eindeutig)
        #: Gate SYMMETRISCH zu Phase 1: das exiftool-
        #: Binary ist nur fuer die DATUMSUEBERNAHME noetig — der
        #: Konvertierer ist pillow-heif und binaerfrei. Ohne Binary
        #: wird TROTZDEM konvertiert, bewusst ohne EXIF-Transfer.
        exiftool_bereit = exiftool_da()
        exif_degradation_gewarnt = False
        for path_rel in eindeutig:
            if not ist_heic(path_rel):
                continue
            alt_zeile = bestaand.get(path_rel)
            if alt_zeile is not None and alt_zeile[4] == 1:
                # Flag-Rueckweg bewusst NICHT implementiert (Randfall:
                # ist ein Zwilling
                # spaeter geloescht worden, bleibt Flag=1 — eine
                # Nacht-Neukonvertierung wuerde ein ehemals byte-
                # gleiches Bestands-JPG durch einen Neu-Konvertierer
                # ersetzen (Provenienzbruch); Ruecksetzen plus
                # Regenerieren waere ein Folgeticket.
                continue
            zwilling = zwilling_index.get(zwilling_schluessel(path_rel))
            if zwilling is not None:
                zwilling_aktion[path_rel] = "registriert"
                zwilling_statistik["zwillinge_registriert"] += 1
                continue
            datei = os.path.join(root, *path_rel.split("/"))
            ziel = os.path.splitext(datei)[0] + ZWILLING_SUFFIX
            # Datumsquelle in zwei Stufen (Stufe 1 ist
            # die frische exiftool-Lesung am Eltern-HEIC; scheitert sie
            # (None), greift Stufe 2 — das Bestands-Aufnahmedatum der
            # DB-Zeile (alt_zeile[3], Backfill). Erst wenn BEIDE
            # leer sind, wandert der Zwilling datumslos und mit Flag
            # in die Welt (legitimer Fall: das HEIC trug nie EXIF).
            # Ohne Binary entfaellt der Transfer ganz (Degradation,
            # einmalig gewarnt); siehe Funktions-/Modul-Docstring.
            aufnahme_zwilling: str | None = None
            if exiftool_bereit:
                aufnahme_zwilling = _lese_aufnahme(datei)
                if aufnahme_zwilling is None and alt_zeile is not None:
                    aufnahme_zwilling = alt_zeile[3]
            elif not exif_degradation_gewarnt:
                RESILIENZ_LOGGER.warning(
                    "ZWILLING_OHNE_EXIFTOOL Konvertierung laeuft ohne"
                    " Datumsuebernahme (exiftool fehlt; pillow-heif"
                    " bleibt der Konvertierer)"
                )
                exif_degradation_gewarnt = True
            try:
                konvertiere_zu_jpg(datei, ziel)
                if aufnahme_zwilling is not None:
                    uebernimme_datetime_original(ziel, aufnahme_zwilling)
            except Exception as fehler:
                # Fehlerpfad: der Zaehler
                # allein sagt dem Nachtbericht nicht, WELCHE
                # Datei hier naechtlich haengt — Pfad und Grund stehen
                # jetzt auf ice.resilienz (Hauskonvention, wie
                # MEDINSTAMM_FEHLT).
                zwilling_statistik["zwillinge_fehler"] += 1
                RESILIENZ_LOGGER.warning(
                    "ZWILLING_KONVERT_FEHLT Pfad=%s Grund=%s"
                    " (Lauf laeuft weiter; Wiederholung im naechsten"
                    " Nachtlauf)",
                    path_rel,
                    fehler,
                )
                continue
            zwilling_aktion[path_rel] = "konvertiert"
            zwilling_statistik["zwillinge_konvertiert"] += 1

    # ── Phase 2: Schreibphase je Batch — BEGIN IMMEDIATE am Batch-Start,
    # Commit je INGEST_BATCH_GROESSE Einträgen; Statistik über den Lauf.
    def _batch_beginn() -> None:
        # Defensive: ein noch offenes Delayed-Transaction (z. B. DDL-
        # Nachhall des Ensure) wird festgeschrieben, damit BEGIN
        # IMMEDIATE nicht an 'within a transaction' scheitert.
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")

    added = updated = 0
    try:
        _batch_beginn()
        for bearbeitet, path_rel in enumerate(verarbeitet, start=1):
            album, mtime, aufnahme = verarbeitet[path_rel]
            alt = bestaand.get(path_rel)
            aktion = zwilling_aktion.get(path_rel)
            if alt is None:
                # Neue Zeilen starten mit dem Flag im
                # Historien-Sinn (Datum kam AUS der Datei → SYNCHRONI-
                # SIERT); ohne Datum NULL (Flag irrelevant). Struktur-
                # UPDATES andererseits fassen das Flag bewusst NICHT an
                # (Datei→DB-Richtung; das Flag lebt in der DB→Datei-
                # Richtung — UI-Edit/Nachtlauf).
                conn.execute(
                    "INSERT INTO images (path_rel, album, mtime,"
                    " scanned_at, aufgenommen, has_jpg_zwilling,"
                    " datum_synchro) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        path_rel, album, mtime, jetzt, aufnahme,
                        1 if aktion is not None else 0,
                        SYNCHRONISIERT if aufnahme is not None else None,
                    ),
                )
                added += 1
            else:
                album_alt, mtime_alt, deleted_alt, aufnahme_alt, flag_alt = alt
                if (
                    album_alt != album
                    or mtime != mtime_alt
                    or deleted_alt is not None
                ):
                    conn.execute(
                        "UPDATE images SET album = ?, mtime = ?,"
                        " scanned_at = ?, deleted_at = NULL, aufgenommen = ?"
                        " WHERE path_rel = ?",
                        (album, mtime, jetzt, aufnahme, path_rel),
                    )
                    updated += 1
                elif aufnahme is not None and aufnahme != aufnahme_alt:
                    # Stiller Backfill (NULL-Auffuellung), ohne den
                    # updated-Zaehler zu verruecken — Struktur bleibt,
                    # nur Indexinhalt reichert sich.
                    conn.execute(
                        "UPDATE images SET aufgenommen = ? WHERE path_rel = ?",
                        (aufnahme, path_rel),
                    )
                if aktion is not None and flag_alt != 1:
                    #: Flag-Flip in der Schreibphase (Micro-DML im
                    # Batch-Kreis wie jede andere Schreibung hier).
                    conn.execute(
                        "UPDATE images SET has_jpg_zwilling = 1"
                        " WHERE path_rel = ?",
                        (path_rel,),
                    )
            if bearbeitet % INGEST_BATCH_GROESSE == 0:
                conn.commit()
                _batch_beginn()

        # Soft-Delete: indizierte, aktive Bilder, die der Scan nicht mehr sieht.
        fehlend = [
            (p,) for p in bestaand
            if p not in verarbeitet and bestaand[p][2] is None
        ]
        deleted_soft = len(fehlend)
        if fehlend:
            conn.executemany(
                "UPDATE images SET deleted_at = ? WHERE path_rel = ?",
                [(jetzt, p[0]) for p in fehlend],
            )
        conn.commit()
    except Exception:
        # Nur die OFFENE Teil-Batch-Rückstand zurückrollen; bereits
        # committete Batches bleiben (Stückwechsel-Konvention). Der
        # Fehler selbst wandert unverändert zum Rufenden (500er-Vertrag).
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error:
            pass
        raise

    return {
        "added": added,
        "updated": updated,
        "deleted_soft": deleted_soft,
        **zwilling_statistik,
    }


def soft_delete_pfad(conn: sqlite3.Connection, path_rel: str) -> bool:
    """Markiert den Eintrag eines Pfades weich geloescht (User-Entscheid
    inkl. Self-Healing beim Bildhit 'Datei fehlt'). Idempotent:
    fehlt der Eintrag oder ist schon geloescht, passiert nichts.
    Return True, wenn eine Zeile FRISCH geloescht wurde."""
    zeit = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        "UPDATE images SET deleted_at = ? WHERE path_rel = ? AND deleted_at IS NULL",
        (zeit, path_rel),
    )
    conn.commit()
    return cursor.rowcount > 0


def restore_eintrag(
    conn: sqlite3.Connection,
    album: str,
    path_rel: str,
) -> dict | None:
    """Setzt deleted_at eines weich geloeschten Eintrags zurueck.

    ID-ERHALTEND (Bindung, Move-Semantik-Analogie): bewusst UPDATE auf der
    BESTEHENDEN Zeile statt Neuinsert — favorites/private_marks/image_views
    haengen an images.id, das unverändert bleibt; Marks ueberleben den
    Restore anatomisch. Album-gebunden wie list_deleted_images; Aktiv-
    Eintraege und unbekannte Pfade liefern None (Route daraus 404, Konven-
    tion 'Existenz nicht ratbar'). Kein File-Access hier: die Route- Seite
    bleibt rein Rekord-Ebene; eine inzwischen wirklich verschwundene Datei
    stuft der erste Serve-Hit per bestehendem Self-Healing erneut weich.
    """
    ensure_schema(conn)
    cursor = conn.execute(
        "UPDATE images SET deleted_at = NULL"
        " WHERE album = ? AND path_rel = ? AND deleted_at IS NOT NULL",
        (album, path_rel),
    )
    conn.commit()
    if cursor.rowcount == 0:
        return None
    zeile = conn.execute(
        "SELECT id, path_rel, album FROM images WHERE album = ? AND path_rel = ?",
        (album, path_rel),
    ).fetchone()
    return {"id": zeile[0], "path_rel": zeile[1], "album": zeile[2]}


def list_albums(
    conn: sqlite3.Connection,
    *,
    betrachter_id: int | None = None,
    ist_admin: bool = False,
) -> list[dict]:
    """Alle Alben mit Bildzahl; weich geloeschte Bilder zaehlen nicht mit.

    Fuer Nicht-Berechtigte (ADR-0006; weder Admin noch der
    aktuelle Markierer) sind privat markierte Bilder AUSGEBLENDET –
    auch in den Zaehlungen. Anonymous (betrachter_id None) sieht kein
    privates Bild.
    """
    ensure_schema(conn)
    if ist_admin:
        zeilen = conn.execute(
            "SELECT i.album, COUNT(*) AS image_count FROM images i"
            " WHERE i.deleted_at IS NULL GROUP BY i.album ORDER BY i.album"
        ).fetchall()
    else:
        einblick = betrachter_id if betrachter_id is not None else -1
        zeilen = conn.execute(
            "SELECT i.album, COUNT(*) AS image_count FROM images i"
            " WHERE i.deleted_at IS NULL"
            " AND NOT EXISTS (SELECT 1 FROM private_marks pm"
            "     WHERE pm.image_id = i.id AND pm.marked_by != ?)"
            " GROUP BY i.album ORDER BY i.album",
            (einblick,),
        ).fetchall()
    return [{"album": album, "image_count": zahl} for album, zahl in zeilen]


def _sichtbarkeits_filter(
    betrachter_id: int | None, ist_admin: bool
) -> tuple[str, tuple]:
    """SQL-Fragment, das private Bilder fuer Nicht-Berechtigte ausblendet.

    ADR-0006-Regel 1:1 wie im Einzelalbum-Endpoint: Admin sieht alles;
    sonst gilt "aktuelle Markiererin ja, alle anderen nein" – Anonymous
    (betrachter_id None) sieht kein privates Bild. Die existenzielle
    Nicht-Ratbarkeit zieht durch ALLE Listen und Meta-Auswertungen
 (inkl. Quersicht-Kandidatenmenge).
    """
    if ist_admin:
        return "", ()
    einblick = betrachter_id if betrachter_id is not None else -1
    return (
        " AND NOT EXISTS (SELECT 1 FROM private_marks pm"
        "     WHERE pm.image_id = i.id AND pm.marked_by != ?)",
        (einblick,),
    )


def list_images_page(
    conn: sqlite3.Connection,
    album: str,
    page: int,
    page_size: int,
    *,
    betrachter_id: int | None = None,
    ist_admin: bool = False,
    nur_privat: bool = False,
) -> dict:
    """Eine Seite von Bildern eines Albums, sortiert nach path_rel.

    Seite hinter dem Ende liefert eine leere items-Liste (kein 404).
    Private Bilder (ADR-0006) sind fuer Nicht-Berechtigten
    (weder Admin noch aktueller Markierer) ausgeblendet; total zaehlt
    ebenfalls nur die sichtbaren Bilder (differenzierte Sicht).

    ``nur_privat`` verengt die Sichtmenge BACKEND-seitig
    auf privat markierte Bilder (PRIVAT_MARKIERT_FRAGMENT) — die
    Sichtbarkeits-Filterung bleibt VORGELAGERT unangetastet.
    """
    ensure_schema(conn)
    filter_sql, filter_params = _sichtbarkeits_filter(betrachter_id, ist_admin)
    if nur_privat:
        filter_sql += PRIVAT_MARKIERT_FRAGMENT
    gesamt = conn.execute(
        "SELECT COUNT(*) FROM images i"
        " WHERE i.album = ? AND i.deleted_at IS NULL" + filter_sql,
        (album, *filter_params),
    ).fetchone()[0]
    offset = (page - 1) * page_size
    zeilen = conn.execute(
        "SELECT i.path_rel, i.album, i.taken_at, i.aufgenommen,"
        " i.has_jpg_zwilling, i.datum_synchro, i.beschreibung FROM images i"
        " WHERE i.album = ? AND i.deleted_at IS NULL" + filter_sql +
        " ORDER BY i.path_rel LIMIT ? OFFSET ?",
        (album, *filter_params, page_size, offset),
    ).fetchall()
    return {
        "album": album,
        "page": page,
        "page_size": page_size,
        "total": gesamt,
        "items": [
            {"path_rel": p, "album": a, "taken_at": t, "aufgenommen": auf,
             "has_jpg_zwilling": zwilling, "datum_synchro": synchro,
             "beschreibung": beschreibung}
            for p, a, t, auf, zwilling, synchro, beschreibung in zeilen
        ],
    }


def get_active_image(conn: sqlite3.Connection, path_rel: str) -> dict | None:
    """Index-Eintrag holen, wenn aktiv (nicht weich geloescht), sonst None.

    liefert zusaetzlich die interne Bild-ID (Join-Schluessel fuer
    private_marks, ADR-0006).
    """
    zeile = conn.execute(
        "SELECT id, path_rel, album, taken_at, aufgenommen,"
        " has_jpg_zwilling, datum_synchro, beschreibung FROM images"
        " WHERE path_rel = ? AND deleted_at IS NULL",
        (path_rel,),
    ).fetchone()
    if zeile is None:
        return None
    return {
        "id": zeile[0],
        "path_rel": zeile[1],
        "album": zeile[2],
        "taken_at": zeile[3],
        "aufgenommen": zeile[4],
 # Flag ride along — der Serve mapped bei gesetztem
        # Flag die ANZEIGE auf den JPG-Zwilling (Studie und Wahl des
        # Ortes im bilddatei-Docstring).
        "has_jpg_zwilling": zeile[5],
 # Datums-Sync-Flag ride along — Quelle des kleinen
        # Indikators im Metadaten-Panel (viewer.js, md-datums-sync).
        "datum_synchro": zeile[6],
        # TB-10: Beschreibung reist mit (Metadaten-Panel füllt die Textarea).
        "beschreibung": zeile[7],
    }


def list_deleted_images(
    conn: sqlite3.Connection,
    album: str,
) -> list[dict]:
    """Weich geloeschte Eintraege EINES Albums, sortiert nach path_rel.

    Anker des Admin-Filters 'Nur Geloeschte' (GET /api/albums/{name}/
    images?geloeschte=1, Admin-only — das 404-fuer-Nicht-Admins entschei-
    det die Route, hier liegt rein die Query). Album-gebunden: ``album``
    ist das konkrete Album, es gibt KEINE '%'-Semantik.

    Bewusst OHNE Pagination: der geloeschte Bestand je Album ist typisch
    klein (nur abgaengige Dateien zwischen zwei Rescans) und der Zugriff
    laeuft ueber das vorhandene Prefix des Verbundindex
    idx_images_album_path_rel (album = Gleichheit, path_rel = Sortier-
    folge) — ein Indexbereichs-Scan je Album, keine Temp-B-Sorts.
 EXPLAIN-Verifikation und Index-Entscheid: die vorhandene
    Indexform genuegt; ein dedizierter (album, deleted_at)-Index brächte
    bei Null-Gleichheit auf deleted_at (IS NOT NULL ist Range, keine
    Suche) keinen messbaren Vorteil gegenüber dem Prefix-Scan — darum
    KEIN neuer Index, Dokumentation hier statt Schema-Erweiterung.

 Notiert: Kombination mit der Quersicht (/api/images/all)
 ist dort nicht gefordert; die _quersicht_anfrage-
    Form koennte ein analoges geloeschte-Verhalten spaeter frei geben.
    """
    ensure_schema(conn)
    zeilen = conn.execute(
        "SELECT i.path_rel, i.album, i.deleted_at FROM images i"
        " WHERE i.album = ? AND i.deleted_at IS NOT NULL"
        " ORDER BY i.path_rel",
        (album,),
    ).fetchall()
    return [
        {"path_rel": p, "album": a, "deleted_at": d}
        for p, a, d in zeilen
    ]


#: Technikordner-Pseudoalbum (User-Entscheid): '#root' bleibt
#: aus jeder Quersicht draussen – der Stamm ist Technik (Logo.png), die
#: API-Einzelalbum-Adresse bleibt davon unangetastet. Semantik: PSEUDO-
#: ALBUM des Stammverzeichnisses (kein echtes Benutzer-Album).
ROOT_PSEUDOALBUM = "#root"

#: Filterfragment 'Nur private' — korrelierter EXISTS über
#: die Privat-Markierung. Bewusst OHNE marked_by-Einschränkung im
#: Fragment: Die Sichtbarkeitsregeln (ADR-0006, Admin +
#: aktueller Markierer; _sichtbarkeits_filter) bleiben VORGELAGERT und
#: unangetastet — der FILTER verengt nur die Sichtmenge. Da
#: private_marks PRIMARY KEY(image_id) hat (höchstens EINE Zeile je
#: Bild), ergibt die Schnittmenge strukturell: Admin → alle markierten
#: Bilder, Markierer → ausschließlich die EIGENEN Marks (Fremd-Marks
#: sind ihm ohnehin unsichtbar); niemals Bilder, die er nicht sähe.
#: Hausregel (EXPLAIN-Verifikation in tests/test_privat_filter.
#: py): der EXISTS nimmt den bestehenden Primary-Key — KEIN neuer Index.
PRIVAT_MARKIERT_FRAGMENT = (
    " AND EXISTS (SELECT 1 FROM private_marks pf"
    "     WHERE pf.image_id = i.id)"
)

#: Bausteine der Quersicht-Queries: EIN gemeinsames WHERE-Fragment
#: (aktiv, nicht '#root', Sichtbarkeit) + optionales image_views-JOIN —
#: alle vier Statements (Count, Page, Kandidaten anon/JOIN) leiten sich
#: aus EINER Form ab (dedupliziert).
_QUERSICHT_WHERE = " WHERE i.deleted_at IS NULL AND i.album != ?"
_QUERSICHT_VIEWS_JOIN = " LEFT JOIN image_views v ON v.image_id = i.id AND v.user_id = ?"


def _quersicht_anfrage(
    spalten: str,
    filter_sql: str,
    *,
    mit_views_join: bool = False,
    abschluss: str = "",
) -> str:
    """Baut ALLE Quersicht-Statements aus EINER Form (Finding: Dedupe).

    ``mit_views_join`` (ungegsehene Kandidaten/Kopfzahl pro Nutzer) haengt
    den image_views-JOIN an und nimmt 'nur ungegesehen'
    (``v.image_id IS NULL``) in die WHERE-Seite auf — damit fallen Bilder
    MIT Views-Zeile heraus, Bilder OHNE bleiben (gebrauchte Seiten der
    LEFT-JOIN-Semantik in der WHERE, nicht in der ON-Klausel). Ansonsten
    ist die Form IDENTISCH bis auf Spalten, Sichtbarkeits-Fragment und
    Abschluss (ORDER BY/LIMIT/OFFSET): die anonyme Variante und die
    JOIN-Variante unterscheiden sich bis auf den Join nicht.
    """
    sql = f"SELECT {spalten} FROM images i"
    where = _QUERSICHT_WHERE
    if mit_views_join:
        sql += _QUERSICHT_VIEWS_JOIN
        where += " AND v.image_id IS NULL"
    return sql + where + filter_sql + abschluss


#: Deckel fuer ungegesehene Kandidaten der Quersicht (1:1 wie die
#: clientseitige 'ungesehen'-Bedeutung im Einzelalbum): Der Server uebergibt
#: vom Filter 'ungesehen' nur die ERSTEN 1000 ungegesehenen Kandidaten; die
#: Gesamtzahl steht daneben im Meta, der Zuschnitt wird dokumentiert.
UNGESEHEN_KANDIDATEN_DECKEL = 1000


def list_all_images_page(
    conn: sqlite3.Connection,
    page: int,
    page_size: int,
    *,
    betrachter_id: int | None = None,
    ist_admin: bool = False,
    nur_privat: bool = False,
) -> dict:
    """Eine Seite Bilder QUER ueber alle Alben (eigener Endpoint).

    Eigene Semantik statt '%'-Album-Konvention: alle aktiven, fuer den
    Betrachter sichtbaren Bilder, sortiert nach (album, path_rel), sauber
    paginiert – auch bei 20k+ Bildern kein 'alles laden'. '#root' taucht
    nicht auf. Privatbilder sind fuer Nicht-Berechtigte vollstaendig
    ausgeblendet (ADR-0006, Existenz weder im Body noch in der
    Kandidatenmenge ratbar).

    Response-Meta dokumentiert den 1000er-Deckel fuer ungegesehene
    Kandidaten: Der Clientfilter 'ungesehen' bleibt clientseitig (wie im
    Einzelalbum); damit er in der Quersicht Bedeutung behaelt, liefert
    der Server zusaetzlich nur die ersten 1000 ungegesehenen Kandidaten
    (gleiche Sichtbarkeits-/Sortierregeln) samt Gesamtzahl und Kuerzungs-
    vermerk. Für anonyme Betrachtung ist jedes sichtbare Bild ungegesehen
    (kein Nutzerzustand existiert).

    ``nur_privat`` verengt die Sichtmenge BACKEND-seitig
    auf privat markierte Bilder (PRIVAT_MARKIERT_FRAGMENT) — dieselbe
    Semantik wie im Einzelalbum-Endpoint, Sichtbarkeit vorgelagert.
    """
    ensure_schema(conn)
    ensure_views_schema(conn)
    filter_sql, filter_params = _sichtbarkeits_filter(betrachter_id, ist_admin)
    if nur_privat:
        filter_sql += PRIVAT_MARKIERT_FRAGMENT

    gesamt = conn.execute(
        _quersicht_anfrage("COUNT(*)", filter_sql),
        (ROOT_PSEUDOALBUM, *filter_params),
    ).fetchone()[0]

    offset = (page - 1) * page_size
    zeilen = conn.execute(
        _quersicht_anfrage(
            "i.path_rel, i.album, i.taken_at, i.aufgenommen,"
            " i.has_jpg_zwilling, i.datum_synchro, i.beschreibung",
            filter_sql,
            abschluss=" ORDER BY i.album, i.path_rel LIMIT ? OFFSET ?",
        ),
        (ROOT_PSEUDOALBUM, *filter_params, page_size, offset),
    ).fetchall()

    # 1000er-Deckel: ungegesehene Kandidaten serverseitig begrenzt liefern.
    if betrachter_id is None:
        # Kein Nutzerzustand => alles Sichtbare ist ungegesehen.
        ungegesehen_gesamt = gesamt
        kandidaten_zeilen = conn.execute(
            _quersicht_anfrage(
                "i.path_rel",
                filter_sql,
                abschluss=" ORDER BY i.album, i.path_rel LIMIT ?",
            ),
            (ROOT_PSEUDOALBUM, *filter_params, UNGESEHEN_KANDIDATEN_DECKEL),
        ).fetchall()
    else:
        join_param: tuple = (betrachter_id,)
        ungegesehen_gesamt = conn.execute(
            _quersicht_anfrage("COUNT(*)", filter_sql, mit_views_join=True),
            (*join_param, ROOT_PSEUDOALBUM, *filter_params),
        ).fetchone()[0]
        kandidaten_zeilen = conn.execute(
            _quersicht_anfrage(
                "i.path_rel",
                filter_sql,
                mit_views_join=True,
                abschluss=" ORDER BY i.album, i.path_rel LIMIT ?",
            ),
            (*join_param, ROOT_PSEUDOALBUM, *filter_params,
             UNGESEHEN_KANDIDATEN_DECKEL),
        ).fetchall()
    kandidaten = [zeile[0] for zeile in kandidaten_zeilen]

    return {
        "page": page,
        "page_size": page_size,
        "total": gesamt,
        "items": [
            {"path_rel": p, "album": a, "taken_at": t, "aufgenommen": auf,
             "has_jpg_zwilling": zwilling, "datum_synchro": synchro,
             "beschreibung": beschreibung}
            for p, a, t, auf, zwilling, synchro, beschreibung in zeilen
        ],
        "meta": {
            "modus": "quersicht",
            "root_ausgeschlossen": True,
            "ungesehen": {
                "deckel": UNGESEHEN_KANDIDATEN_DECKEL,
                "gesamt": ungegesehen_gesamt,
                "gekuerzt": ungegesehen_gesamt > len(kandidaten),
                "kandidaten": kandidaten,
                "hinweis": (
                    "Filter 'ungesehen' bleibt clientseitig (wie im "
                    "Einzelalbum); der Server uebergibt nur die ersten "
                    f"{UNGESEHEN_KANDIDATEN_DECKEL} ungegesehenen Kandidaten "
                    "der Quersicht (sortiert nach album, path_rel) – "
                    "'gesamt' zaehlt weiter ehrlich."
                ),
            },
        },
    }
