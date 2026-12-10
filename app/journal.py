"""Journal-Backend (Spec-6c/T7 S6b, T7-Ausführungsnachträge Grill-Runde 2).

Zentrale Schreib- und Lesenaht für die Panel-Tabelle ``journal``:

- Vier Quellenkategorien mit CHECK im DDL (``rescan``, ``outbox``,
  ``nachtlauf``, ``admin``); FREIER Text (einzeilig) plus OPTIONALER
  JSON-Anhang ``details`` — bewusst generisch, damit neue Ereignisarten
  KEINE Migration brauchen (Spec-Bindung, V1).
- Schreiber-Disziplin (User-Grundsatz schlicht-funktional): SUMMEN statt
  Pfadlisten beim Rescan (bewusst KEINE Verschiebungs-Erkennung im
  Scankern), Wer-Kontext bei Admin-Aktionen, NIEMALS Secrets im Text.
- Retention (Spec-Bindung): der Nachtlauf rotiert auf 30 Tage STANDARD;
  abweichend konfigurierbar über ``einstellungen`` (Key
  ``journal_retention_tage``) — unparsebare/unsinnige Werte (0, Negatives,
  Nichtzahlen) fallen ROBUST auf den Standard zurück, statt zu kippen.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Final

from app.einstellungen import lesen as einstellungen_lesen
from app.melden import jetzt_iso

#: Standard-Aufbewahrung in Tagen (Spec-Bindung V1).
STANDARD_RETENTION_TAGE: Final[int] = 30

#: Härtungsgrenze gegen Fehlkonfiguration (T8-Grenze analog invite_tage).
MIN_RETENTION_TAGE: Final[int] = 1

#: Erlaubte Quellenkategorien — MUSS wortgleich zum DDL-CHECK in
#: app/schema.py sein (dort nagelt die Constraint-Zwangsjacke das gleiche
#: Tupel; hier bildet es die.Parametervalidierung des Endpunkts ab).
QUELLEN: Final[tuple[str, ...]] = ("rescan", "outbox", "nachtlauf", "admin")


def journalisiere(
    conn: sqlite3.Connection,
    quelle: str,
    text: str,
    *,
    details: dict | None = None,
    moment: str | None = None,
) -> int:
    """Schreibt EINE Journalzeile und gibt ihre id zurück.

    ``moment`` ist ein ISO-Zeitstempel (UTC, mit Zeitzone) — wird er
    ausgelassen, stellt die Funktion die aktuelle Zeit. Der TEXT wird
    einzeilig getrimmt (Melden-Hausregel: Steuerzeichen sterben);
    ``details`` geht als JSON-Anhang in die Tabelle, ``None`` bleibt
    NULL. Der Caller commitet (gleiche Transaktionsphilosophie wie
    ``reise_ein``: die Zeile wandert mit der Aktion, die sie belegt).
    """
    if quelle not in QUELLEN:
        raise ValueError(f"Unbekannte Journal-Quelle: {quelle!r}")

    gereinigt = " ".join(str(text).split())
    stempel = moment or jetzt_iso()
    details_json = (
        json.dumps(details, ensure_ascii=False, sort_keys=True)
        if details is not None
        else None
    )

    cursor = conn.execute(
        "INSERT INTO journal (zeit_utc, quelle, text, details_json)"
        " VALUES (?, ?, ?, ?)",
        (stempel, quelle, gereinigt, details_json),
    )
    return int(cursor.lastrowid or 0)


def lese_journal(
    conn: sqlite3.Connection,
    *,
    quelle: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    """Liest Journalzeilen NEUESTE-ZUERST für den Panel-Endpunkt.

    ``limit`` wird oben auf 200 gestutzt (Endpoint-Deckel), ``offset``
    macht den Mehr-laden-Knopf zustandslos (ID-Grenze = Position). Der
    ``quelle``-Filter geht als PARAMETER in die Query (kein String-Einbau);
    ``details_json`` kommt PARSED zurück (defektes JSON → None, nie ein
    Halbwert).
    """
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))

    sql = "SELECT id, zeit_utc, quelle, text, details_json FROM journal"
    parameter: list = []
    if quelle is not None:
        if quelle not in QUELLEN:
            raise ValueError(f"Unbekannte Journal-Quelle: {quelle!r}")
        sql += " WHERE quelle = ?"
        parameter.append(quelle)
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    parameter.extend([limit, offset])

    eintraege: list[dict] = []
    for zeile in conn.execute(sql, parameter):
        details_roh = zeile["details_json"]
        details: dict | None = None
        if details_roh:
            try:
                gelesen = json.loads(details_roh)
            except ValueError:
                gelesen = None
            if isinstance(gelesen, dict):
                details = gelesen
        eintraege.append({
            "id": zeile["id"],
            "zeit_utc": zeile["zeit_utc"],
            "quelle": zeile["quelle"],
            "text": zeile["text"],
            "details": details,
        })

    return {"eintraege": eintraege, "limit": limit, "offset": offset}


def _lene_retention_tage(conn: sqlite3.Connection) -> int:
    """Liest journal_retention_tage aus der einstellungen-Tabelle;
    fehlende, unparsebare oder UNSINNIGE Werte (< 1) liefern den
    Standard — die Rotation kippt NIE auf Fehlkonfiguration."""
    wert = einstellungen_lesen(
        conn, "journal_retention_tage", str(STANDARD_RETENTION_TAGE))
    try:
        tage = int(str(wert).strip())
    except (TypeError, ValueError):
        return STANDARD_RETENTION_TAGE
    if tage < MIN_RETENTION_TAGE:
        return STANDARD_RETENTION_TAGE
    return tage


def rotiere_journal(
    conn: sqlite3.Connection,
    *,
    jetzt: str | None = None,
) -> int:
    """Löscht Journalzeilen älter als die konfigurierte Retention und
    gibt die Anzahl der gelöschten Zeilen zurück (Nachtlauf-Naht).

    ``jetzt`` ist der BEZUGSZEITPUNKT (ISO-UTC) — Tests stellen ihn;
    im Betrieb liefert ``jetzt_iso`` die aktuelle Zeit. Älter heißt:
    ``zeit_utc`` strikt VOR dem Grenzzeitpunkt (der Grenztag selbst
    bleibt stehen).
    """
    stempel = jetzt or jetzt_iso()
    bezug = datetime.fromisoformat(stempel)
    grenze = (bezug - timedelta(days=_lene_retention_tage(conn))).isoformat()

    cursor = conn.execute(
        "DELETE FROM journal WHERE zeit_utc < ?", (grenze,))
    conn.commit()
    return cursor.rowcount
