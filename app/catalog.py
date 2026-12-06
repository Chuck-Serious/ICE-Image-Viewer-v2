"""Bildindex – Persistenz & Ingest (TB-4, ADR-0006).

Datenmodell laut ADR-0006: Bild-Schluessel = Pfad relativ zum
Bildstamm (path_rel, UNIQUE). Geloeschte Dateien werden nur weich
markiert (deleted_at), weil Jellyfin dieselben Ordner nutzt und wir
niemals physische Dateien anfassen.

Ingester ist idempotent: wiederholte Aufrufe mit gleichem Scan
veraendern nichts (Statistik faellt auf 0, keine Duplikatzeilen).
"""

import os
import sqlite3
from datetime import datetime, timezone

from app.media_scan import album_of

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path_rel    TEXT UNIQUE NOT NULL,
    album       TEXT NOT NULL,
    mtime       REAL,
    taken_at    TEXT,
    scanned_at  TEXT,
    deleted_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_images_album ON images(album);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Legt Tabellen/Indizes an (idempotent, CREATE IF NOT EXISTS)."""
    conn.executescript(SCHEMA_SQL)


def _jetzt_iso() -> str:
    """UTC-Zeitstempel im ISO-Format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ingest(
    scan_result: list[str],
    conn: sqlite3.Connection,
    root: str | None = None,
) -> dict[str, int]:
    """Idempotenter Upserter ueber die Scan-Ergebnisse.

    - Neue Pfade werden angelegt (added).
    - Bekannte Pfade werden aktualisiert, sobald mtime/Album/Loesch-
      zustand abweichen (updated); unveränderte bleiben unangetastet,
      dadurch ist der zweite Aufruf beobachtbar wirkungslos.
    - Bilder, die im Scan fehlen, bekommen deleted_at gesetzt
      (Soft-Delete, deleted_soft); ihre Zeile bleibt bestehen.
    - Wieder auftauchende Dateien werden reaktiviert.

    root (optional): Wenn gesetzt, wird mtime je Datei mitgeschrieben;
    ohne root bleibt mtime NULL (Scan-Signatur liefert nur Pfade).
    """
    ensure_schema(conn)
    jetzt = _jetzt_iso()

    bestaand: dict[str, tuple] = {
        zeile[0]: zeile[1:]
        for zeile in conn.execute(
            "SELECT path_rel, album, mtime, deleted_at FROM images"
        )
    }

    added = updated = 0
    gescannt: set[str] = set()
    for path_rel in scan_result:
        gescannt.add(path_rel)
        album = album_of(path_rel)
        mtime: float | None = None
        if root is not None:
            try:
                mtime = os.stat(os.path.join(root, *path_rel.split("/"))).st_mtime
            except OSError:
                mtime = None
        alt = bestaand.get(path_rel)
        if alt is None:
            conn.execute(
                "INSERT INTO images (path_rel, album, mtime, scanned_at)"
                " VALUES (?, ?, ?, ?)",
                (path_rel, album, mtime, jetzt),
            )
            added += 1
            continue
        album_alt, mtime_alt, deleted_alt = alt
        if album_alt != album or mtime != mtime_alt or deleted_alt is not None:
            conn.execute(
                "UPDATE images SET album = ?, mtime = ?, scanned_at = ?,"
                " deleted_at = NULL WHERE path_rel = ?",
                (album, mtime, jetzt, path_rel),
            )
            updated += 1

    # Soft-Delete: indizierte, aktive Bilder, die der Scan nicht mehr sieht.
    fehlend = [(p,) for p in bestaand if p not in gescannt and bestaand[p][2] is None]
    deleted_soft = len(fehlend)
    if fehlend:
        conn.executemany(
            "UPDATE images SET deleted_at = ? WHERE path_rel = ?",
            [(jetzt, p[0]) for p in fehlend],
        )
    return {"added": added, "updated": updated, "deleted_soft": deleted_soft}


def list_albums(conn: sqlite3.Connection) -> list[dict]:
    """Alle Alben mit Bildzahl; weich geloeschte Bilder zaehlen nicht mit."""
    ensure_schema(conn)
    zeilen = conn.execute(
        "SELECT album, COUNT(*) AS image_count FROM images"
        " WHERE deleted_at IS NULL GROUP BY album ORDER BY album"
    ).fetchall()
    return [{"album": album, "image_count": zahl} for album, zahl in zeilen]


def list_images_page(
    conn: sqlite3.Connection,
    album: str,
    page: int,
    page_size: int,
) -> dict:
    """Eine Seite von Bildern eines Albums, sortiert nach path_rel.

    Seite hinter dem Ende liefert eine leere items-Liste (kein 404).
    """
    ensure_schema(conn)
    gesamt = conn.execute(
        "SELECT COUNT(*) FROM images WHERE album = ? AND deleted_at IS NULL",
        (album,),
    ).fetchone()[0]
    offset = (page - 1) * page_size
    zeilen = conn.execute(
        "SELECT path_rel, album, taken_at FROM images"
        " WHERE album = ? AND deleted_at IS NULL"
        " ORDER BY path_rel LIMIT ? OFFSET ?",
        (album, page_size, offset),
    ).fetchall()
    return {
        "album": album,
        "page": page,
        "page_size": page_size,
        "total": gesamt,
        "items": [
            {"path_rel": p, "album": a, "taken_at": t}
            for p, a, t in zeilen
        ],
    }


def get_active_image(conn: sqlite3.Connection, path_rel: str) -> dict | None:
    """Index-Eintrag holen, wenn aktiv (nicht weich geloescht), sonst None."""
    zeile = conn.execute(
        "SELECT path_rel, album, taken_at FROM images"
        " WHERE path_rel = ? AND deleted_at IS NULL",
        (path_rel,),
    ).fetchone()
    if zeile is None:
        return None
    return {"path_rel": zeile[0], "album": zeile[1], "taken_at": zeile[2]}
