"""SQLite-Schema des Benutzerportals (TB-2, ADR-0003/0006).

Eine Tabellenfamilie, klein gehaltene Migration: Initiales DDL per
CREATE TABLE IF NOT EXISTS, idempotent bei jedem Start. Spalten, die
Tickets später nachrüsten, kommen als ISOLIERTE ALTER-Blöcke (siehe
unten) — datenerhaltend und idempotent per PRAGMA table_info.
"""

from typing import Final

#: Flag-Spalten der users-Tabelle – pro Benutzer, kein Rollensystem (ADR-0003).
FLAG_COLUMNS: Final[tuple[str, ...]] = (
    "download",
    "upload",
    "rotate",
    "mark_private",
    "edit_description",
    "edit_capture_date",
)

_PORTAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    download INTEGER NOT NULL DEFAULT 0,
    upload INTEGER NOT NULL DEFAULT 0,
    rotate INTEGER NOT NULL DEFAULT 0,
    mark_private INTEGER NOT NULL DEFAULT 0,
    edit_description INTEGER NOT NULL DEFAULT 0,
    edit_capture_date INTEGER NOT NULL DEFAULT 0,
    is_admin INTEGER NOT NULL DEFAULT 0,
    gesperrt INTEGER NOT NULL DEFAULT 0,
    signal_nummer TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    token_hash TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

-- #35 (Welle 6b, Block 2): kindseitiger Index je NUTZER — die user_id-
-- gelisteten Gerätepfade (Listung, Räumung im Hartlöschen TB-19d)
-- liefen ohne diesen Index als Voll-SCAN.
CREATE INDEX IF NOT EXISTS idx_devices_user ON devices(user_id);

CREATE TABLE IF NOT EXISTS pending_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_pending_requests_email_status
    ON pending_requests (email, status);

CREATE TABLE IF NOT EXISTS invite_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    user_id INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

-- Ergaenzung 10.12. II (Missbrauch-Bremsen): Versuchsjournal der
-- Anmeldemaske je IP und Ziel ('anmelden'/'einloesen'/'anmeldestatus'/
-- 'antrag'), rolierende Stundensperre als COUNT ueber das Fenster.
CREATE TABLE IF NOT EXISTS maske_versuche (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    ziel TEXT NOT NULL,
    ts TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_maske_versuche_ip_ziel_ts
    ON maske_versuche (ip, ziel, ts);

-- Spec-6c/T2 (Ergaenzung 10.12. III): Postausgangstabelle des Meldewesens
-- (Signal). Das VERSAND-Postalium steht EINSTIG — der T3-Worker fuettert
-- nur (zustand/naechster_versuch_at/versandt_at/verworfen_at), es ruestet
-- NIE nach. empfaenger = JSON-Array user_ids, parameter = JSON der
-- Ereignisdaten; KEINE sprache-Spalte (Texte pauschal englisch, Literale
-- in app/melden.py). Index dient der Worker-Abrage wartender Zeilen.
CREATE TABLE IF NOT EXISTS melden_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ereignis TEXT NOT NULL,
    empfaenger TEXT NOT NULL DEFAULT '[]',
    parameter TEXT NOT NULL DEFAULT '{}',
    erstellt_at TEXT NOT NULL,
    zustand TEXT NOT NULL DEFAULT 'wartend'
        CHECK (zustand IN ('wartend', 'versandt', 'verworfen')),
    versuche INTEGER NOT NULL DEFAULT 0,
    naechster_versuch_at TEXT,
    versandt_at TEXT,
    verworfen_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_melden_outbox_zustand_naechster
    ON melden_outbox (zustand, naechster_versuch_at);

-- Spec-6c/T6: Poll-Position des Jellyfin-ActivityLog-Leses — EINE Zeile,
-- erzwingt der Singleton-Check (PRIMARY KEY CHECK(id=1)); BOOT-vacant:
-- Erstinitial = NOW-24h (kein Melde-Lawine nach First-Deploy).
CREATE TABLE IF NOT EXISTS jellyfin_poll (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    min_date TEXT NOT NULL
);

-- Spec-6c/T7 (T7-Ausführungsentwürfe 10.12.): Schlüssel-Wert-Ablage der
-- Panel-Einstellungen (jellyfin_url, jellyfin_api_key,
-- invite_gueltigkeit_tage) — DIE DB ist die einzige Konfigquelle
-- (KEIN ENV-Fallback); Zugriff nur via app/einstellungen.py.
CREATE TABLE IF NOT EXISTS einstellungen (
    key TEXT PRIMARY KEY,
    wert TEXT
);

-- Spec-6c/T7 S6b (T7-Ausführungsnachträge, bindend): Panel-Journal —
-- vier Quellenkategorien mit CHECK, freier Text + optionaler JSON-Anhang
-- (details). GENERISCH bewusst: neue Ereignisarten brauchen KEINE
-- Migration; die Schreiberdisziplin (Summen statt Pfadlisten etc.)
-- lebt in app/journal.py, nicht im DDL.
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zeit_utc TEXT NOT NULL,
    quelle TEXT NOT NULL
        CHECK (quelle IN ('rescan', 'outbox', 'nachtlauf', 'admin')),
    text TEXT NOT NULL,
    details_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_journal_zeit ON journal (zeit_utc);
CREATE INDEX IF NOT EXISTS idx_journal_quelle_id ON journal (quelle, id);
"""

# ── Spalten-Nachrüstung (ALTER-Blöcke) ────────────────────────────────────
#
# Stil-Rubrik: JE Ticket sein EIGENER, ISOLIERTER Block (Parallellanen
# rüsten ebenfalls Spalten nach, z.B. TB-19b) — bestehende Installationen
# werden datenerhaltend nachgerüstet, die CREATE-Tabelle bleibt unberührt.
# Idempotent per PRAGMA table_info: Vorhandenes wird nicht angefasst.


#: TB-23a (#26): Spalten der users-Tabelle, die hier nachgerüstet werden.
#: Format je Eintrag: (Spaltenname, SQL-Typdefinition).
_SPRACHE_SPALTEN_USERS: Final[tuple[tuple[str, str], ...]] = (
    ("sprache", "TEXT"),
)


def _rueste_users_spalten_nach(conn) -> None:
    """TB-23a (#26): users.sprache datenerhaltend nachrüsten (idempotent).

    NULL bedeutet 'keine eigene Wahl getroffen' — die Resolver-Kette
    (app/i18n.loese_sprache) fällt dann auf Accept-Language/Fallback.
    """
    vorhandene = {
        zeile[1] for zeile in conn.execute("PRAGMA table_info(users)")
    }
    for name, typdefinition in _SPRACHE_SPALTEN_USERS:
        if name not in vorhandene:
            conn.execute(
                f"ALTER TABLE users ADD COLUMN {name} {typdefinition}"
            )


#: Nachträglich eingeführte Spalten (Migration im Ensure-Stil): je Ziel-
#: tabelle eine Liste von Spaltendefinitionen, die per ALTER TABLE
#: nachgetragen werden, FALLS sie fehlen. Bindend seit TB-19b: ``gesperrt``
#: (Issue #20, Semantik „Sperren = neue Spalte“) — bestehende Datenbanken
#: vor dem Tick erhalten die Spalte mit DEFAULT 0 (Bestand gilt als nicht
#: gesperrt), frische Datenbanken tragen sie schon im DDL oben.
_NACHTRAEGLICHE_SPALTEN: Final[dict[str, tuple[str, ...]]] = {
    "users": (
        "gesperrt INTEGER NOT NULL DEFAULT 0",
        # Spec-6c/T2 (Ergaenzung 10.12. III): Signal-Empfangsnummer je
        # Benutzer; NULL = keine Nummer hinterlegt (erscheint in keinem
        # Meldungs-Empfaengerkreis). Bestand gilt als 'keine Nummer'.
        "signal_nummer TEXT",
    ),
}


def init_database(conn) -> None:
    """Legt das Portalschema an (idempotent), rüstet Spalten nach und
    schreibt die Transaktion fest.

    Teil der Idempotenz ist die Spalten-Migration: fehlende Spalten aus
    :data:`_NACHTRAEGLICHE_SPALTEN` werden per ALTER TABLE ergänzt
    (Existenzprüfung via PRAGMA table_info, kein scheiterndes Duplikat-ALTER);
    TB-23a (#26) rüstet users.sprache über denselben Mechanismus nach
    (:func:`_rueste_users_spalten_nach`).
    """
    conn.executescript(_PORTAL_SCHEMA)
    for tabelle, spalten in _NACHTRAEGLICHE_SPALTEN.items():
        vorhanden = {
            zeile[1]  # PRAGMA table_info: Index 1 = Spaltenname (fabrikunabhängig)
            for zeile in conn.execute(f"PRAGMA table_info({tabelle})")
        }
        for definition in spalten:
            spaltenname = definition.split(maxsplit=1)[0]
            if spaltenname in vorhanden:
                continue
            conn.execute(f"ALTER TABLE {tabelle} ADD COLUMN {definition}")
    _rueste_users_spalten_nach(conn)
    conn.commit()
