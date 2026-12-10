"""Nutzerzustand „gesehen“ & „Favorit“ (TB-6, ADR-0006, SPEC 5).

Eigenes DDL-Modul nach dem Muster von app/schema.py bzw. app/catalog.py:
idempotente CREATE TABLE IF NOT EXISTS-Skripte, locker beim ersten Zugriff
angelegt (lazy ensure). Bewusst NICHT in app/schema.py verschoben, damit
parallele Tickets (TB-3/5/7) unangetastet bleiben.

Semantiken (ADR-0006): strikt pro Benutzer.
- image_views: UPSERT beim Anzeigen – nur der neueste Zeitpunkt bleibt.
- favorites: Toggle pro (user_id, image_id).
- Bild-Schlüssel ist path_rel (ADR-0006); intern wird auf images.id
  referenziert, JOIN über path_rel, weich gelöschte Bilder gelten
  nicht mehr als adressierbar.
"""

import sqlite3
from datetime import datetime, timezone
from typing import Sequence

#: Bulk-Deckel des State-Endpunkts (Ticket TB-6): max 500 Pfade.
BULK_LIMIT = 500

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS image_views (
    user_id   INTEGER NOT NULL REFERENCES users(id),
    image_id  INTEGER NOT NULL REFERENCES images(id),
    viewed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, image_id)
);

CREATE TABLE IF NOT EXISTS favorites (
    user_id    INTEGER NOT NULL REFERENCES users(id),
    image_id   INTEGER NOT NULL REFERENCES images(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, image_id)
);

-- #35 (Welle 6b, Block 2): kindseitige Indizes je BILD — Lookups auf der
-- Kinderseite ohne user_id-Front (Existenz-/Orphan-/Räumpfade und der
-- foreign_key_check-Ausblick) laufen sonst als Voll-SCAN; der PK
-- (user_id, image_id) hilft dort nicht.
CREATE INDEX IF NOT EXISTS idx_image_views_bild ON image_views(image_id);
CREATE INDEX IF NOT EXISTS idx_favorites_bild ON favorites(image_id);
"""


def ensure_views_schema(conn: sqlite3.Connection) -> None:
    """Legt image_views und favorites an (idempotent, CREATE IF NOT EXISTS)."""
    conn.executescript(_SCHEMA_SQL)


def _jetzt_iso() -> str:
    """Aktueller UTC-Zeitpunkt als ISO-String (sortier- und parsebar)."""
    return datetime.now(timezone.utc).isoformat()


def image_id_fuer_pfad(conn: sqlite3.Connection, path_rel: str) -> int | None:
    """Internes images.id eines aktiven (nicht weich gelöschten) Bildes."""
    zeile = conn.execute(
        "SELECT id FROM images WHERE path_rel = ? AND deleted_at IS NULL",
        (path_rel,),
    ).fetchone()
    return None if zeile is None else zeile[0]


def markiere_gesehen(
    conn: sqlite3.Connection, user_id: int, image_id: int
) -> None:
    """UPSERT in image_views: neu anlegen oder viewed_at fortschreiben.

    Der Primärschlüssel (user_id, image_id) garantiert, dass niemals eine
    zweite Zeile pro Nutzer+Bild entsteht (Seam 1 des Tickets).
    """
    ensure_views_schema(conn)
    conn.execute(
        "INSERT INTO image_views (user_id, image_id, viewed_at) VALUES (?, ?, ?)"
        " ON CONFLICT(user_id, image_id) DO UPDATE SET viewed_at = excluded.viewed_at",
        (user_id, image_id, _jetzt_iso()),
    )


def schalte_favorit_um(
    conn: sqlite3.Connection, user_id: int, image_id: int
) -> bool:
    """Favorite-Toggle: gesetzt → entfernen (False), sonst setzen (True)."""
    ensure_views_schema(conn)
    geloescht = conn.execute(
        "DELETE FROM favorites WHERE user_id = ? AND image_id = ?",
        (user_id, image_id),
    ).rowcount
    if geloescht:
        return False
    conn.execute(
        "INSERT INTO favorites (user_id, image_id, created_at) VALUES (?, ?, ?)",
        (user_id, image_id, _jetzt_iso()),
    )
    return True


def nutzerzustand_bulk(
    conn: sqlite3.Connection, user_id: int, paths: Sequence[str],
    *, ist_admin: bool = False,
) -> dict[str, dict]:
    """Zustands-Mapping für einen Nutzer über mehrere Pfade.

    Jeder angefragte Pfad kommt im Ergebnis vor; ohne eigene Zeilen mit
    neutralen Defaults (FE-Later kann direkt lesen). Daumenregel: Bilder,
    die nicht im aktiven Index sind, fallen ebenfalls auf die Defaults.

    ``privat`` wird nur WAHRHEITSGETREU gemeldet, wenn der Rufende Admin
    ist ODER der Bild-Markierer — für alle anderen bleibt er False,
    damit private Bilder nicht durch Errate-Proben über diesen Endpoint
    auffallen (ADR-0006: Existenz nicht ratbar; Serve liefert ihnen
    ohnehin 404).
    """
    if not paths:
        return {}
    platzhalter = ",".join("?" * len(paths))
    zeilen = conn.execute(
        "SELECT i.path_rel AS path_rel, v.viewed_at AS viewed_at,"
        " f.created_at AS favorited_at, pm.marked_by AS privat_durch"
        " FROM images i"
        " LEFT JOIN image_views v ON v.image_id = i.id AND v.user_id = ?"
        " LEFT JOIN favorites f ON f.image_id = i.id AND f.user_id = ?"
        " LEFT JOIN private_marks pm ON pm.image_id = i.id"
        f" WHERE i.deleted_at IS NULL AND i.path_rel IN ({platzhalter})"
        " ORDER BY i.path_rel",
        (user_id, user_id, *paths),
    ).fetchall()

    ergebnis: dict[str, dict] = {
        path: {"seen": False, "favorited": False, "privat": False,
               "viewed_at": None, "privat_von": None}
        for path in paths
    }
    # E-Mail-Auflösung des Markierers NUR für Admins (User-Befund
    # 10.12., F2): Admins sehen private Bilder ohnehin — die Frage
    # 'WER hat markiert' beantwortet dieser Zusatz. Nicht-Admins
    # erhalten STETS None (Existenz nicht ratbar, ADR-0006).
    adressen: dict[int, str] = {}
    if ist_admin:
        adressen = {
            zeile["id"]: zeile["email"]
            for zeile in conn.execute("SELECT id, email FROM users")
        }
    for zeile in zeilen:
        durch_id = zeile["privat_durch"]
        ergebnis[zeile["path_rel"]] = {
            "seen": zeile["viewed_at"] is not None,
            "favorited": zeile["favorited_at"] is not None,
            "privat": (
                (durch_id is not None) if ist_admin
                else durch_id == user_id
            ),
            "viewed_at": zeile["viewed_at"],
            "privat_von": (
                adressen.get(durch_id)
                if ist_admin and durch_id is not None else None
            ),
        }
    return ergebnis
