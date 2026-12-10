"""T7/S3b — Benutzerlisten-Revamp (Spec-6c bindend + Grill-Runde 3 F4/F5).

Umfang: Block „Offene Anmeldungen" GESTRICHEN; Freigabe-Knopf bleibt an
hängigen Zeilen; nach Freigabe SOFORT-Clipboard (Versagen → Code im
Anzeige-Editor, „manuell markieren"); Sortierung hängige zuerst (nach
Anfragezeit), dann alphabetisch; expires_at im Bearbeiten-Dialog;
Signal-Inline-Editor ENTFERNT → binäre Spalte (ja/–), Erfassung im
fliegenden Editor (PUT /admin/users/{id}/signalnummer unverändert).
"""

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    """Standard-Client mit isolierter DB (Hausmuster aus
    test_benutzer_verwaltung)."""
    from tests.test_admin_panel import baue_app

    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def _html() -> str:
    return (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")


# ════════ HTML-Nägel ════════


def test_anmeldungen_block_entfernt():
    """Der prominente Sammelblock „Offene Anmeldungen" samt Liste ist
    GESTRICHEN (T7-Vermerk 10.12. III) — die Freigabe wohnt vollständig
    in den Tabellenzeilen. DB-JSON-Contract (pending-Schlüssel) bleibt
    unangetastet (nur UI-Umzug)."""
    html = _html()
    for leiche in ("benutzer-pending-block", "benutzer-pending-liste",
                   "Offene Anmeldungen"):
        assert leiche not in html, f"S3b-Leiche: {leiche}"


def test_freigabe_button_bleibt_an_haengigen_zeilen():
    """Der Freigabe-Knopf erscheint weiter GENAU an pending-Zeilen
    (Baustelle baueNutzerzeile, Klickpfad data-aktion=freigabe)."""
    js = _html()
    zeilen_block = js[js.index("function baueNutzerzeile"):]
    zeilen_ende = zeilen_block.index("/* ═══ Flag-Editor")
    block = zeilen_block[:zeilen_ende]
    assert 'aktionsknopf("Freigabe", "freigabe", nutzer.email)' in block


def test_signalspalte_binary_inline_editor_entfernt():
    """F4/F5 (Grill-Runde 3): die INLINE-Erfassung (input.signal-feld +
    eigener Knopf je Zeile) ist ENTFERNT; die Spalte zeigt BINÄR „ja"
    bei erfasster Nummer, sonst „–" (Admin) bzw. „–" (Normalbenutzer,
    Zellenkonvention)."""
    html = _html()
    zeilen_block = html[html.index("function baueNutzerzeile"):]
    block = zeilen_block[:zeilen_block.index("/* ═══ Flag-Editor")]
    assert 'className = "signal-zelle"' in block
    ternar = 'nutzer.signal_nummer ? "ja" : '
    assert any(variant in block for variant in (
        ternar + '"\u2013"', ternar + '"\\u2013"')), (
        "Binäre Signal-Spalte (ja/–) fehlt")
    # kein INLINE-Feld (class="signal-feld") mehr — der Dialog trägt
    # editor-signal-feld:
    import re as _re
    assert _re.search(r'class\s*=\s*"signal-feld"', html) is None
    # kein Klickpfad mehr für den Inline-Speichern-Knopf:
    assert 'aktion === "signal"' not in html


def test_flag_editor_traegt_signal_feld_und_expires_at():
    """Erfassung im fliegenden Bearbeiten-Dialog: Admin-Zeile bekommt
    ein signal_nummer-Eingabefeld (Spec-bindend, nur Admins); der
    Dialog zeigt expires_at der offenen Einlösung (einloesung_expires_at,
    falls gesetzt)."""
    js = _html()
    editor_block = js[js.index("function baueFlagEditorZeile"):]
    editor_ende = editor_block.index("async function schickeAktion") \
        if "async function schickeAktion" in editor_block \
        else len(editor_block)
    block = editor_block[:editor_ende]
    assert "signal_nummer" in block, "Kein Signal-Feld im Editor"
    assert "einloesung_expires_at" in block, "expires_at fehlt im Editor"


def test_clipboard_sofortkopie_mit_fallback():
    """Nach Freigabe-Erfolg: SOFORT navigator.clipboard.writeText(code);
    Clipboard-Versagen → Code bleibt im Anzeige-Editor und die
    Rückfall-Botschaft „manuell markieren" erscheint (Stil
    Bearbeiten-Dialog; kein stiller Verlust)."""
    js = _html()
    aktions_block = js[js.index("async function schickeAktion"):]
    aktions_block = aktions_block[:aktions_block.index("function zeigeInviteCode")]
    assert "navigator.clipboard.writeText" in aktions_block
    assert "manuell markieren" in js  # Rückfall im Reveal-Pfad


# ════════ Backend-Contract ════════


def test_benutzerliste_traegt_anfrage_am_und_expires_at(client):
    """Zeilen der /admin/users-Antwort reisen mit `anfrage_am`
    (requested_at der OFFENEN Anfrage, sonst None) und
    `einloesung_expires_at` (frühestes offenes expires_at invitierter
    Codes, sonst None) — Grundlage für Sortierung und Editor-Anzeige."""
    import sqlite3

    from tests.test_admin_panel import als_angemeldet, seed_nutzer

    als_angemeldet(client, "chef@example.org", is_admin=True, token="t")
    db = client.app.state.settings.db_path
    uid = seed_nutzer(db, "wartet@example.org")

    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO pending_requests (email, requested_at, status)"
        " VALUES ('wartet@example.org', '2026-12-10T10:00:00+00:00',"
        " 'pending')")
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
        " used_at) VALUES ('KODE1', ?, '2026-12-10T10:01:00+00:00',"
        " '2026-12-17T10:01:00+00:00', NULL)", (uid,))
    conn.execute(
        "INSERT INTO invite_codes (code, user_id, created_at, expires_at,"
        " used_at) VALUES ('KODE2', ?, '2026-12-09T10:00:00+00:00',"
        " '2026-12-16T10:00:00+00:00', '2026-12-09T11:00:00+00:00')",
        (uid,))
    conn.commit()
    conn.close()

    antwort = client.get("/admin/users")
    assert antwort.status_code == 200
    zeile = next(n for n in antwort.json()["nutzer"]
                 if n["email"] == "wartet@example.org")
    assert zeile["anfrage_am"] == "2026-12-10T10:00:00+00:00"
    # Genutzt-Code ignoriert, offener Code trägt sein expires_at:
    assert zeile["einloesung_expires_at"] == "2026-12-17T10:01:00+00:00"


def test_benutzerliste_sortiert_haengige_zuerst_nach_anfragezeit(client):
    """F3 (Grill-Runde 3): Sortierung hängige Anträge zuerst (innerhalb
    nach Anfragezeit aufsteigend), dann Rest alphabetisch — BEIDE
    Merkmale beachten: pendende Freigabe VOR noch-nicht-eingelösten
    VOR aktiven (hier: pending → admin/nutzer gemischt)."""
    import sqlite3

    from tests.test_admin_panel import als_angemeldet, seed_nutzer

    als_angemeldet(client, "chef@example.org", is_admin=True,
                   token="t")
    db = client.app.state.settings.db_path
    seed_nutzer(db, "beta@example.org")
    seed_nutzer(db, "alpha@example.org")
    seed_nutzer(db, "delta@example.org")
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO pending_requests (email, requested_at, status)"
        " VALUES ('delta@example.org', '2026-12-10T09:00:00+00:00',"
        " 'pending')")
    conn.execute(
        "INSERT INTO pending_requests (email, requested_at, status)"
        " VALUES ('alpha@example.org', '2026-12-10T08:00:00+00:00',"
        " 'pending')")
    conn.commit()
    conn.close()

    emails = [n["email"] for n in client.get("/admin/users")
              .json()["nutzer"]]
    assert emails == [
        "alpha@example.org", "delta@example.org",  # hängig, nach Zeit
        "beta@example.org",  # dann alphabetisch (chef liest mit)
        "chef@example.org",
    ]
