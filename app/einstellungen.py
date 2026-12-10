"""Einstellungs-Speicher (Spec-6c/T7, T7-Ausführungsentwürfe 10.12.).

Schlüssel-Wert-Ablage für die Panel-Einstellungen in der Tabelle
``einstellungen``. DIE DB ist die EINZIGE Konfigquelle — es gibt
bewusst KEINEN ENV-Fallback (User-Entscheid: eine Quelle; die
ENV-Zeilen des Drop-ins wurden entfernt, SIGNAL_ACCOUNT bleibt ENV).

Verträge (Muster ``melden.reise_ein``): ``setzen`` ist Micro-DML OHNE
Eigen-Commit — der aufrufende Panel-Endpunkt bleibt Transaktionsherr
und committet seine eigene Sache samt Einstellung atomar. ``lesen``
stiehlt nichts und legt nichts an: unbekannte Schlüssel liefern den
Default, ohne eine Zeile zu erzeugen. Werte werden VERBATIM gehalten
(leerer Wert ist legal — z. B. bewusste Leerung).
"""

import sqlite3
from typing import Final

#: Spec-Feldnamen wortgleich (Tippfehler-Drift-Schutz zwischen Panel,
#: Worker-Naht und der T8-Lesung).
JELLYFIN_URL: Final[str] = "jellyfin_url"
JELLYFIN_API_KEY: Final[str] = "jellyfin_api_key"
INVITE_GUELTIGKEIT_TAGE: Final[str] = "invite_gueltigkeit_tage"


def lesen(conn: sqlite3.Connection, schluessel: str,
          standard: str | None = None) -> str | None:
    """Liest einen Einstellungswert; unbekannt → ``standard`` (Default
    None). Legt KEINE Zeile an (rein lesend)."""
    zeile = conn.execute(
        "SELECT wert FROM einstellungen WHERE key = ?", (schluessel,)
    ).fetchone()
    if zeile is None:
        return standard
    return zeile[0]


def setzen(conn: sqlite3.Connection, schluessel: str, wert: str) -> None:
    """Schreibt/upsertet eine Einstellung als Micro-DML OHNE Eigen-Commit.

    Genau EINE Zeile je Schlüssel (UPSERT via ON CONFLICT); KEIN
    Transform (Trim/Normalisierung) — der Wert kommt vom Endpunkt
    vertragsgemäß vorbereitet und wird verbatim gehalten; der leere
    String ist ein legaler Wert (bewusste Leerung)."""
    conn.execute(
        "INSERT INTO einstellungen (key, wert) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET wert = excluded.wert",
        (schluessel, wert),
    )
