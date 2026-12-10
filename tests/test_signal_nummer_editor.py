"""T7/S3 — Signal-Nummern-Editor pro Admin-Zeile (Spec-6c,
T7-Ausführungsentwürfe 10.12., Grill-Runde bindend):

- PUT /admin/users/{benutzer_id}/signalnummer hinter dem Panel-
  Session-Gate; ADR-0006-Ratbarkeit: 404 'Not Found' ohne Session UND
  für Nicht-Admins (Panel-AJAX-Konvention, kein Existenz-Verrat).
- Prüfung LAX: trim, nicht-leer — KEINE Plus/Ziffern-Formatpolitik;
  nach Trim leer gespeichert = bewusste „keine Meldungen"-Abmeldung
  (Spalte users.signal_nummer → NULL; das Empfänger-Kriterium
  melden.NUMMER_BELIEFERBAR_SQL bleibt unberührt — im Test zitieren,
  nie SQL-seitig neu hardcoden).
- GET /admin/users trägt je Zeile signal_nummer (Anzeige-Contract-
  Erweiterung; Bestand ohne Nummer → None).
- Falscheingaben entdeckt der Live-Test (Testknopf/Rundruf, S4),
  NICHT das Panel — daher gibt es hier keinen 422-Formatriegel.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from app.melden import NUMMER_BELIEFERBAR_SQL
from app.schema import init_database

from test_admin_panel import als_angemeldet, baue_app

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def _seed_admin_und_normal(client):
    """Seedet normalen Nutzer + Admin (Admin ZULETZT — der Client-Cookie
    muss die Admin-Session tragen, Muster test_meldungen_panel)."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-normal")
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    return EMAIL_ADMIN, EMAIL_NORMAL


def _lese_spalte(db_pfad: str, email: str):
    conn = sqlite3.connect(db_pfad)
    zeile = conn.execute(
        "SELECT signal_nummer FROM users WHERE email = ?", (email,)
    ).fetchone()
    conn.close()
    return None if zeile is None else zeile[0]


# ── Gate-Konvention (404 wie eine unbekannte Route) ──────────────────────


def test_nummer_put_ohne_session_und_nicht_admin_404(client):
    """Ohne Cookie UND mit Nicht-Admin-Cookie: 404 'Not Found' —
    Panel-AJAX-Konvention (erfordere_panel_admin), kein Infoleak."""
    antwort_leer = client.put("/admin/users/1/signalnummer",
                              json={"signal_nummer": "+41 79"})
    assert antwort_leer.status_code == 404
    assert antwort_leer.json() == {"detail": "Not Found"}

    from test_admin_panel import EMAIL_NORMAL

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-normal")
    antwort_normal = client.put("/admin/users/1/signalnummer",
                                json={"signal_nummer": "+41 79"})
    assert antwort_normal.status_code == 404
    assert antwort_normal.json() == {"detail": "Not Found"}


def test_nummer_unbekannte_benutzer_id_404(client):
    """Unbekannte Benutzer-ID: 404 'Not Found' (Muster /admin/sperren)."""
    _seed_admin_und_normal(client)
    antwort = client.put("/admin/users/999999/signalnummer",
                         json={"signal_nummer": "+41 79"})
    assert antwort.status_code == 404
    assert antwort.json() == {"detail": "Not Found"}


# ── Lax-Semantik (trim, nicht-leer; leer = Abmeldung) ────────────────────


def test_nummer_trimmt_und_speichert_verbatim(client):
    """Randweiße wird abgeschnitten, der Rest reist VERBATIM (kein Trim
    ins Innere, KEINE Plus/Ziffern-Prüfung): auch ein krummer nicht-
    numerischer Wert wird akzeptiert — Formatpolitik ist Sache des
    Live-Tests (S4), nicht des Panels."""
    from test_admin_panel import EMAIL_ADMIN

    _seed_admin_und_normal(client)
    db_pfad = client.app.state.settings.db_path

    antwort = client.put(
        "/admin/users/%d/signalnummer" % _id_von(db_pfad, EMAIL_ADMIN),
        json={"signal_nummer": "  +41 79 123 45 67  "})
    assert antwort.status_code == 200
    assert antwort.json()["signal_nummer"] == "+41 79 123 45 67"
    assert _lese_spalte(db_pfad, EMAIL_ADMIN) == "+41 79 123 45 67"

    krume = "Signal über Rufnummer hinter der Türmatte"
    antwort2 = client.put(
        "/admin/users/%d/signalnummer" % _id_von(db_pfad, EMAIL_ADMIN),
        json={"signal_nummer": krume})
    assert antwort2.status_code == 200
    assert _lese_spalte(db_pfad, EMAIL_ADMIN) == krume


def _id_von(db_pfad: str, email: str) -> int:
    conn = sqlite3.connect(db_pfad)
    zeile = conn.execute(
        "SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()
    assert zeile is not None, f"Seed fehlt: {email}"
    return zeile[0]


def test_nummer_leer_gespeichert_hebt_abmeldung_aus(client):
    """Nach Trim LEER (Whitespace oder Empty) → Spalte NULL: die bewusste
    „keine Meldungen"-Abmeldung. Das-belieferbar-Kriterium
    melden.NUMMER_BELIEFERBAR_SQL selektiert die Zeile danach nicht mehr
    (nur zitieren, nicht neu ausschreiben)."""
    from test_admin_panel import EMAIL_ADMIN

    _seed_admin_und_normal(client)
    db_pfad = client.app.state.settings.db_path
    nutzer_id = _id_von(db_pfad, EMAIL_ADMIN)

    # Erst befüllen (Vorbesetzung nachweislich da):
    assert client.put(f"/admin/users/{nutzer_id}/signalnummer",
                      json={"signal_nummer": "+41 79"}).status_code == 200
    assert _lese_spalte(db_pfad, EMAIL_ADMIN) == "+41 79"

    # Whitespace-only → NULL:
    antwort = client.put(f"/admin/users/{nutzer_id}/signalnummer",
                         json={"signal_nummer": "   "})
    assert antwort.status_code == 200
    assert antwort.json()["signal_nummer"] is None
    assert _lese_spalte(db_pfad, EMAIL_ADMIN) is None

    # Explizit leere Zeichenkette → ebenfalls NULL:
    antwort2 = client.put(f"/admin/users/{nutzer_id}/signalnummer",
                          json={"signal_nummer": ""})
    assert antwort2.status_code == 200
    assert _lese_spalte(db_pfad, EMAIL_ADMIN) is None

    # und das Kriterium (zitierend) selektiert nicht mehr:
    conn = sqlite3.connect(db_pfad)
    getroffen = conn.execute(
        f"SELECT COUNT(*) FROM users WHERE is_admin = 1 "
        f"AND {NUMMER_BELIEFERBAR_SQL}").fetchone()[0]
    conn.close()
    assert getroffen == 0


# ── Anzeige-Contract: GET /admin/users trägt signal_nummer ───────────────


def test_benutzerliste_traegt_signal_nummer_pro_zeile(client):
    """GET /admin/users: je Zeile signal_nummer (None als Bestands-Wert);
    eine gesetzte Nummer erscheint wortgleich in der Liste."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL

    _seed_admin_und_normal(client)
    db_pfad = client.app.state.settings.db_path

    nutzer_id = _id_von(db_pfad, EMAIL_ADMIN)
    client.put(f"/admin/users/{nutzer_id}/signalnummer",
               json={"signal_nummer": "+41 79 222 33 44"})

    zeilen = {n["email"]: n for n in client.get("/admin/users").json()["nutzer"]}
    assert zeilen[EMAIL_NORMAL]["signal_nummer"] is None
    assert zeilen[EMAIL_ADMIN]["signal_nummer"] == "+41 79 222 33 44"


# ── Template- + i18n-Nagel (Muster test_meldungen_panel) ─────────────────


def test_template_traegt_signal_spalte_und_fallbacks():
    """admin.html: Signal-Spalte in der Benutzerliste — SEIT S3b binär
    (ja/–) und die Erfassung im fliegenden Bearbeiten-Dialog
    (editor-signal-feld); Rückmeldung über i18n-Schlüssel
    admin.users.signal.{erfolg,geleert,fehler} (knopf-Text lebt im
    Editor-Speichern weiter)."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    for marke in ('id="benutzer-spalte-signal"',
                  '"editor-signal-feld"',
                  '"admin.users.signal.erfolg"',
                  '"admin.users.signal.geleert"',
                  '"admin.users.signal.fehler"'):
        assert marke in html, f"Template-Marke fehlt: {marke}"
    # F4/F5: der INLINE-Editor (input je Tabellenzeile) ist Geschichte:
    assert "speichereSignal" not in html


def test_i18n_keyspace_signal_in_allen_vier_sprachdateien():
    """admin.users.signal.{knopf,erfolg,geleert,fehler} existiert in
    de/en/fr/de-ch (Runtime-Texte der Rueckmeldung; Parität via
    bestehenden Paritätstest). de-ch bleibt Erstfassung — verbatim-
    Politur am Scheibenabschluss (User-Abweichung 10.12.)."""
    basis = REPO / "app" / "static" / "i18n"
    schluesselprobe = ("knopf", "erfolg", "geleert", "fehler")
    for sprache in ("de", "en", "fr", "de-ch"):
        datei = basis / f"{sprache}.json"
        texte = json.loads(datei.read_text(encoding="utf-8"))
        fuer_sprache = texte.get("admin", {}).get("users", {}).get(
            "signal", {})
        for schluessel in schluesselprobe:
            assert schluessel in fuer_sprache, (
                f"{datei.name}: admin.users.signal.{schluessel} fehlt")


def test_alte_key_set_nagel_extends_signal_nummer():
    """Der Bestands-Nagel in test_benutzer_verwaltung (exakte
    Schlüsselmenge der Benutzerliste) IST mitgezogen: die Contract-
    Erweiterung um signal_nummer gehört zur Scheibe, keine still
    rote Restfläche."""
    quelle = (REPO / "tests" / "test_benutzer_verwaltung.py").read_text(
        encoding="utf-8")
    assert '"id", "email", "flags", "is_admin", "gesperrt", "pending"}' \
        not in quelle, (
        "Alte exakte Schlüsselmenge OHNE signal_nummer noch präsent — "
        "Contract-Nagel mitziehen!")
