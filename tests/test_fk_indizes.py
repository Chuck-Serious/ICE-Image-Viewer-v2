"""#35 (Welle 6b, Block 2): kindseitige FK-Indizes + Redundanz-Drop.

Premisse (am Dauerstand 2026-12-09 geprüft, Welle-6b-Spec): image_views /
favorites / devices tragen NUR PK-Autoindizes — Zugriffe auf der KIND-
seite (je Bild, je Nutzer-Beziehung ohne Schlüsselfront) laufen als SCAN.

Maßnahmen (bindend, Welle-6b-Spec Block 2):
- idx_image_views_bild ON image_views(image_id)   [views_state.py]
- idx_favorites_bild    ON favorites(image_id)    [views_state.py]
- idx_devices_user      ON devices(user_id)       [schema.py]
- Redundanz-Drop: idx_images_album (Präfix von idx_images_album_path_rel)
  — dreifache Schreibkosten beim Ingest entfallen; die Quersicht/das
  Einzelalbum behalten den zusammengesetzten Index.

Beweise hier: EXPLAIN QUERY PLAN je heißem Zugriffspfad fordert
SEARCH … USING INDEX (NIEMALS SCAN); Migrationstest auf IDEMPOTENZ
(Zweitanlauf ohne Delta), bewusst KEIN Index-/Spalten-Zahlenpinning
(Serienregel — Parallellanen rüsten legitim nach).
"""

import sqlite3

from app.catalog import ensure_schema
from app.schema import init_database
from app.views_state import ensure_views_schema

#: Ordentliche Datenmenge: der Planner entscheidet über Kosten — bei
#: Miniaturen wäre SCAN plan-ok und der Beweis wäre wertlos.
N_IMAGES = 2000
N_DEVICES = 3000
N_DEVICE_USER = 60


def _aufgebaute_verbindung() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    init_database(conn)
    ensure_schema(conn)
    ensure_views_schema(conn)
    conn.executemany(
        "INSERT INTO images (path_rel, album, scanned_at) VALUES (?, ?, 'x')",
        [(f"A{a}/f{n:05d}.png", f"A{a}")
         for n in range(N_IMAGES) for a in (n % 8,)],
    )
    conn.executemany(
        "INSERT INTO devices (user_id, token_hash, label, created_at,"
        " last_seen_at) VALUES (?, ?, 'Gerät', 'x', 'y')",
        [(1 + (n % N_DEVICE_USER), f"token-hash-{n}")
         for n in range(N_DEVICES)],
    )
    return conn


def _plan_details(conn: sqlite3.Connection, sql: str, parameter: tuple) -> list[str]:
    """EXPLAIN QUERY PLAN in ihre Detail-Zeilen zerlegt (Hausregel TB-26a)."""
    return [
        zeile[-1]
        for zeile in conn.execute(
            "EXPLAIN QUERY PLAN " + sql, parameter
        ).fetchall()
    ]


# ───────────────────────── Indizes existieren (idempotent) ────────────────


def test_kindseitige_indizes_entstehen_beim_ensure():
    conn = _aufgebaute_verbindung()
    try:
        namen = {
            zeile[0]
            for zeile in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
                " AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "idx_image_views_bild" in namen
        assert "idx_favorites_bild" in namen
        assert "idx_devices_user" in namen
    finally:
        conn.close()


def test_migration_ist_idempotent_zweitanlauf_ohne_delta():
    """Zweiter Ensure-Lauf: Indexnamen-Set bleibt IDENTISCH (keine
    Dublikate, kein Delta) — bewusst KEIN Zahlenpinning (Serienregel)."""
    conn = _aufgebaute_verbindung()
    try:
        def _index_menge() -> set[str]:
            return {
                zeile[0]
                for zeile in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                    " AND name NOT LIKE 'sqlite_%'"
                )
            }

        erster = _index_menge()
        ensure_views_schema(conn)
        ensure_schema(conn)
        init_database(conn)
        zweiter = _index_menge()

        assert zweiter == erster
        # Kein Namensduplikat (stummer Ensure-Doppelinstall erkannte
        # sich sonst nicht):
        zahl = conn.execute(
            "SELECT COUNT(*) FROM (SELECT name, COUNT(*) n FROM"
            " sqlite_master WHERE type='index' AND name NOT LIKE"
            " 'sqlite_%' GROUP BY name HAVING n > 1)"
        ).fetchone()[0]
        assert zahl == 0
    finally:
        conn.close()


def test_redundanz_index_idx_images_album_ist_gedroppt_verbundindex_bleibt():
    """DROP-Entscheid (#35): idx_images_album (Präfix von
    idx_images_album_path_rel) ist nach dem Ensure verschwunden; der
    zusammengesetzte Index der Quersicht/Einzelalben bleibt bestehen."""
    conn = _aufgebaute_verbindung()
    try:
        namen = {
            zeile[0]
            for zeile in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
                " AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "idx_images_album" not in namen
        assert "idx_images_album_path_rel" in namen
    finally:
        conn.close()


# ─────────────────── EXPLAIN je heißem Zugriffspfad ───────────────────────


def test_explain_bulk_zugriff_hat_keinen_scan():
    """Heißer Pfad 'nutzerzustand_bulk'-Joins (images ↞ image_views/
    favorites je Bild+Nutzer): JEDE Plan-Zeile sucht (SEARCH), keine
    tabellenweite SCAN-Zeile."""
    conn = _aufgebaute_verbindung()
    try:
        pfade = [f"A{a}/f{n:05d}.png" for n in range(0, 50) for a in (n % 8,)]
        platzhalter = ",".join("?" * len(pfade))
        sql = (
            "SELECT i.path_rel, v.viewed_at, f.created_at FROM images i"
            " LEFT JOIN image_views v ON v.image_id = i.id AND v.user_id = ?"
            " LEFT JOIN favorites f ON f.image_id = i.id AND f.user_id = ?"
            f" WHERE i.deleted_at IS NULL AND i.path_rel IN ({platzhalter})"
            " ORDER BY i.path_rel"
        )
        details = _plan_details(conn, sql, (5, 5, *pfade))
        assert details, "leerer EXPLAIN-Plan"
        for zeile in details:
            assert "SEARCH" in zeile, f"SCAN-Rest im Bulk-Plan: {zeile}"
    finally:
        conn.close()


def test_explain_kindseiten_lookup_benutzt_die_neuen_indizes():
    """Child-Seiten-Existenzlookups je BILD (ohne user_id-Front — Mimik
    Orphan-/Räum- und Prüfpfade, foreign_key_check-Ausblicke): sie
    laufen ÜBER die neuen kindseitigen Indizes, nicht als SCAN."""
    conn = _aufgebaute_verbindung()
    try:
        details_views = _plan_details(
            conn,
            "SELECT 1 FROM image_views WHERE image_id = ? LIMIT 1",
            (123,),
        )
        assert any(
            "USING INDEX idx_image_views_bild" in zeile for zeile in details_views
        ), f"idx_image_views_bild wird nicht benutzt: {details_views}"

        details_favoriten = _plan_details(
            conn,
            "SELECT 1 FROM favorites WHERE image_id = ? LIMIT 1",
            (123,),
        )
        assert any(
            "USING INDEX idx_favorites_bild" in zeile
            for zeile in details_favoriten
        ), f"idx_favorites_bild wird nicht benutzt: {details_favoriten}"
    finally:
        conn.close()


def test_explain_geraeteraeumung_je_nutzer_benutzt_idx_devices_user():
    """Heißer Pfad 'Geräte je Nutzer' (Räumung im Hartlöschen, Listung):
    der Scan-Befund (Premisse) kippt in SEARCH über idx_devices_user."""
    conn = _aufgebaute_verbindung()
    try:
        details = _plan_details(
            conn, "DELETE FROM devices WHERE user_id = ?", (7,)
        )
        assert any(
            "USING INDEX idx_devices_user" in zeile for zeile in details
        ), f"idx_devices_user wird nicht benutzt: {details}"
        for zeile in details:
            assert "SCAN devices" not in zeile
    finally:
        conn.close()


def test_explain_albumsortierung_behaelt_verbundindex_nach_drop():
    """Absicherung des Drops: die Einzelalbum-/Quersichtsortierung
    (album = Gleichheit, path_rel = Sortierfolge) nutzt den VERBUND-
    index unverändert — der Drop bringt keinen Plan-Rückschritt."""
    conn = _aufgebaute_verbindung()
    try:
        details = _plan_details(
            conn,
            "SELECT i.path_rel, i.album FROM images i"
            " WHERE i.album = ? AND i.deleted_at IS NULL"
            " ORDER BY i.path_rel",
            ("A3",),
        )
        assert any(
            "USING INDEX idx_images_album_path_rel" in zeile
            for zeile in details
        ), f"Verbundindex unverändert gefordert: {details}"
        for zeile in details:
            assert "SCAN" not in zeile
    finally:
        conn.close()
