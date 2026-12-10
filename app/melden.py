"""Melden-Fundament: Outbox-Einreihung (Spec-6c/T2, Ergänzung 10.12. III).

Dieses Modul ist die EINZIGE Schreibstelle in die Meldews-Postausgangs-
tabelle ``melden_outbox``. Es erledigt NUR das Einreihen — als synchrones
Micro-DML IN der bestehenden Endpunkt-Transaktion des Aufrufers (KEIN
Eigen-Commit, KEIN Thread: der T3-Worker versendet später aus der
Tabelle). Versand-Spalten (zustand/versuche/…) trägt die Migration
EINSTIG; der Worker füttert sie, dieses Modul setzt die Defaults.

Meldungstexte: PAUSCHAL ENGLISCH (User-Entscheid 10.12.) — sie leben
hier als Literale (melde_text), NICHT als i18n-Keys (bewusste Hausregel-
Ausnahme, vier Locale-Dateien mit identischem englischen Text wären
reine Duplikatpflege). Nüchtern und informativ: einzeilig, ASCII, kein
Emoji, keine Signaturzeile (Schmuckfrage, User-Entscheid 10.12.).

Das EINREIHEN bleibt hier beheimatet; der VERSAND-Zustand ('wartend' →
'versandt'/'verworfen', Versuche) wird vom T3-Worker gefüttert
(app/melden_worker.py, Daemon-Thread im Serverprozess).
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Final

#: Dedupe-Fenster: derselbe Anlass (Ereignis + Parameterinhalt) erzeugt
#: binnen 60 Sekunden KEINE zweite Meldung — der Feuert doppelte Hooks
#: (Einlösen + direkt danach Autologin) bleibt stumm; nach Ablauf des
#: Fensters ist derselbe Anlass wieder einreihbar (zweites Gerät).
DEDUPE_FENSTER_SEKUNDEN: Final[int] = 60

#: Ereigniskatalog (Spec 10.12. III). 'testmeldung' (T7) umgeht die
#: Outbox bewusst und gehört NICHT in diesen Katalog.
EREIGNIS_ANFRAGE_NEU: Final[str] = "anfrage_neu"
EREIGNIS_FREIGABE: Final[str] = "freigabe"
EREIGNIS_EINLOESUNG: Final[str] = "einloesung"
#: Spec-6c/T6: Jellyfin-ActivityLog-SessionStarted (Poll, kein Hook).
EREIGNIS_JELLYFIN: Final[str] = "jellyfin_anmeldung"


def jetzt_iso() -> str:
    """UTC-ISO-Zeitstempel (Zwillingsform zu routes_auth.jetzt_iso — hier
    lokal gehalten, weil T4/T5 routes_auth imports in DIESES Modul ziehen
    und ein Zurückimport Kreise schlagen würde)."""
    return datetime.now(timezone.utc).isoformat()


def _kanonisieren(parameter: dict) -> str:
    """Stabiler Parameterinhalt als Dedupe-Schlüsselhälfte: sortierte
    Schlüssel, Unicode unverändert."""
    return json.dumps(parameter, sort_keys=True, ensure_ascii=False)


def _normalisiere_email(email: str | None) -> str:
    """Trim + Kleinbuch — derselbe Schnitt wie routes_auth.normalisiere_email
    (ohne dessen Validierungsanteil; hier bleibt das Modul schlicht)."""
    return (email or "").strip().lower()


#: Das „belieferbare Nummer“-Kriterium EINMAL benannt — melden und der
#: Melden-Worker zitieren dieses Fragment (Empfängerkreis ändert sich
#: nur hier). Siehe Spec-6c, Empfängerkreis-Abschnitt.
NUMMER_BELIEFERBAR_SQL: Final[str] = (
    "signal_nummer IS NOT NULL AND TRIM(signal_nummer) <> ''")


def _empfaenger_ids(conn, ereignis: str, parameter: dict) -> list[int]:
    """Empfänger der Zeile (Spec 10.12. III): alle Admins mit
    signal_nummer; bei 'einloesung' ZUSÄTZLICH der Gerätebesitzer —
    nur wenn ER eine Nummer hat (sonst still übersprungen, kein
    Fehlerfall). Admin-Besitzer erscheinen genau einmal."""
    ids: list[int] = [
        zeile[0] for zeile in conn.execute(
            "SELECT id FROM users"
            f" WHERE is_admin = 1 AND {NUMMER_BELIEFERBAR_SQL}"
            " ORDER BY id"
        )
    ]
    if ereignis == EREIGNIS_EINLOESUNG:
        email = _normalisiere_email(parameter.get("email"))
        if email:
            zeile = conn.execute(
                "SELECT id FROM users"
                f" WHERE email = ? AND {NUMMER_BELIEFERBAR_SQL}",
                (email,),
            ).fetchone()
            if zeile and zeile[0] not in ids:
                ids.append(zeile[0])
    return ids


def _anlass_schluessel(ereignis: str, parameter: dict) -> str:
    """Dedupe-Identität eines Anlasses (T4-Auslegung, Spec): das
    EREIGNIS plus der Parameter-KERN — `geraet` ist METRIK (nicht jeder
    Geräteintritt binnen 60 s ist ein neuer Anlass; der Cross-Hook
    redeem→autologin soll stumm bleiben), `code`/`email` u. a. zählen
    voll (anderer Code = andere Freigabe)."""
    kern = {k: v for k, v in parameter.items() if k != "geraet"}
    return ereignis + "\x1f" + _kanonisieren(kern)


def _reinige_text(wert) -> str:
    """Freie Eingaben (Geraetelabel!) bleiben in der EINzeiligen
    ASCII-Meldung: Zeilenumbrüche kollabieren zum Leerzeichen,
    Steuerzeichen raus (Weiteres: Spec-6c Meldungsvertrag)."""
    text = str(wert)
    text = "".join(z if z.isprintable() or z == " " else " " for z in text)
    return " ".join(text.split()).strip()


def reise_ein(conn, ereignis: str, parameter: dict) -> int | None:
    """Reiht eine Meldung in die Outbox ein (Micro-DML, kein Commit).

    Contract (Spec 10.12. III + T4-Auslegung): innerhalb des Dedupe-
    Fensters (EREIGNIS + Parameter-KERN ohne geraet) gibt ein zweiter
    Aufruf None zurück und schreibt NICHTS; sonst trägt die neue Zeile
    zustand='wartend', versuche=0 und den ermittelten Empfänger-JSON-
    Array, und die Outbox-Id kehrt zurück. Das VOLLSTÄNDIGE Parameter-
    dict (inkl. geraet) wandert in die Zeile — der Worker rendert daraus.
    Der Aufrufer besitzt die Transaktion (KEIN commit hier — der
    Endpunkt committet seine Sacheinstellung samt Meldung atomar).
    """
    parameter_normalisiert = dict(parameter)
    if "email" in parameter_normalisiert:
        parameter_normalisiert["email"] = _normalisiere_email(
            parameter_normalisiert["email"])
    for schluessel, wert in parameter_normalisiert.items():
        if isinstance(wert, str):
            parameter_normalisiert[schluessel] = _reinige_text(wert)
    parameter_json = _kanonisieren(parameter_normalisiert)
    anlass = _anlass_schluessel(ereignis, parameter_normalisiert)

    grenze = (datetime.now(timezone.utc)
              - timedelta(seconds=DEDUPE_FENSTER_SEKUNDEN)).isoformat()
    for zeile in conn.execute(
            "SELECT ereignis, parameter FROM melden_outbox"
            " WHERE erstellt_at >= ?",
            (grenze,),
    ):
        # positionsweise: Testverbindungen liefern Tupel, keine Row-objekte
        try:
            bestands_parameter = json.loads(zeile[1])
        except (ValueError, TypeError):
            # Handverletzte Bestandszeile im Fenster: still überspringen
            # statt Hook-Transaktionen zu sprengen (wie beim Worker).
            continue
        if _anlass_schluessel(zeile[0],
                              bestands_parameter) == anlass:
            return None

    empfaenger = _empfaenger_ids(conn, ereignis, parameter_normalisiert)
    cursor = conn.execute(
        "INSERT INTO melden_outbox"
        " (ereignis, empfaenger, parameter, erstellt_at, zustand, versuche)"
        " VALUES (?, ?, ?, ?, 'wartend', 0)",
        (ereignis,
         json.dumps(empfaenger, ensure_ascii=False),
         parameter_json,
         jetzt_iso()),
    )
    # Spec-6c/T7 S6b Schreiber B: eingereihte Meldungen journalisieren
    # (ohne Empfaengerzahlen-Wiedergabe im Text — zustandsorientiert).
    from app.journal import journalisiere

    kreis = f"{len(empfaenger)} Empfänger" if empfaenger \
        else "kein Empfänger-Ergebnis"
    journalisiere(conn, "outbox",
                  f"Meldung eingereiht: {ereignis} ({kreis})")
    return cursor.lastrowid


# ── Meldungstexte (T3): englische Literale, einzeilig, ASCII ─────────────

#: Katalog der Texte (Spec T3-Ausführungsverträge, Schmuckfrage
#: User-Entscheid 10.12.: nüchtern und informativ, kein Schmuck).
_MELDE_TEXTE: Final[dict[str, str]] = {
    EREIGNIS_ANFRAGE_NEU: "New access request: {email} ({uhrzeit}).",
    EREIGNIS_FREIGABE: "Access granted: {email}. Invitation code: {code}",
    EREIGNIS_EINLOESUNG: "Signed in: {email} via {geraet} ({uhrzeit}).",
    EREIGNIS_JELLYFIN: "Signed in: {benutzer} on Jellyfin ({uhrzeit}).",
}


def melde_text(ereignis: str, parameter: dict, uhrzeit: str) -> str:
    """Rendert den Text einer Meldung als EINZEiligen ASCII-String.

    Unbekanntes Ereignis ODER fehlender Platzhalter → KeyError (der
    Worker wirft die Zeile damit in den Verwerfen-Pfad — ein Text mit
    Lücke, etwa „Invitation code: -“, wäre bei den Admins irreführend;
    Review 10.12.). Die Hooks tragen ihre Parameter vertraglich
    (Spec Ergänzung 10.12. III)."""
    felder = dict(parameter)
    felder["uhrzeit"] = uhrzeit
    return _MELDE_TEXTE[ereignis].format(**felder)
