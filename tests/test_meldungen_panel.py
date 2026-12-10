"""T7/S2 — Panel-READ „Meldungen" + Worker-Naht Env→DB (Spec-6c,
T7-Ausführungsentwürfe 10.12.): DIE DB ist die EINZIGE Konfigquelle
(KEIN ENV-Fallback — ENV-Zeilen fliegen aus dem Drop-in).

Naegel:
- Panel-API GET/POST /admin/meldungen hinter dem Panel-Session-Gate;
  ADR-0006-Ratbarkeit: 404 'Not Found' ohne Session UND für Nicht-Admins
  (die Panel-AJAX-Konvention — kein Verrat der Existenz).
- GET liefert Defaults (leere URL/Key, tage '7'); POST persistiert
  VERBATIM (url/key, kein Trim — leere Werte legal), UPSERT via
  einstellungen.setzen im Endpunkt-Commit; tage defensiv 422 außerhalb
  1–30 (Spec Q12-Bereich).
- Worker-Naht ``_default_jellyfin_konfig`` liest EINZIG die DB
  (eigener Anschluss je Lesung, Beat-Vertrag); gesetzte ENV-Werte sind
  WIRKUNGSLOS (Ein-Quellen-Nachweis).
- Template-Nagel: vierter Nav-Slot + Section + Feld-IDs + i18n-
  Keyspace admin.meldungen.* in allen vier Sprachdateien.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from app.schema import init_database

from test_admin_panel import als_angemeldet, baue_app

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def _seed_admin_und_normal(client):
    """Seedet normalen Nutzer + Admin (Reihenfolge: Admin zuletzt —
    der Cookie des Clients muss die Admin-Session tragen)."""
    from test_admin_panel import EMAIL_ADMIN, EMAIL_NORMAL

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-normal")
    als_angemeldet(client, EMAIL_ADMIN, is_admin=True, token="tok-admin")
    return EMAIL_ADMIN, EMAIL_NORMAL


# ── Gate-Konvention (404 wie eine unbekannte Route) ──────────────────────


def test_meldungen_ohne_session_und_nicht_admin_404(client):
    """Ohne Cookie UND mit Nicht-Admin-Cookie: 404 'Not Found' —
    Panel-AJAX-Konvention (erfordere_panel_admin), kein Infoleak."""
    response_leer = client.get("/admin/meldungen")
    assert response_leer.status_code == 404
    assert response_leer.json() == {"detail": "Not Found"}

    from test_admin_panel import EMAIL_NORMAL

    als_angemeldet(client, EMAIL_NORMAL, is_admin=False, token="tok-n")
    response_normal = client.get("/admin/meldungen")
    assert response_normal.status_code == 404
    assert response_normal.json() == {"detail": "Not Found"}


# ── GET: Defaults + POST: Persistenz ─────────────────────────────────────


def test_get_liefert_defaults_ohne_seed(client):
    """Frische DB: leere URL/Key, tage '7' (Spec-Default Q12, nichts hinzugefügt)."""
    _seed_admin_und_normal(client)
    payload = client.get("/admin/meldungen").json()
    assert payload == {"jellyfin_url": "", "jellyfin_api_key": "",
                       "invite_gueltigkeit_tage": "7"}


def test_post_persistiert_verbatim_und_get_spiegelt(client):
    """POST speichert url/key VERBATIM (kein Trim — leere Werte legal,
   Spaces zählen), tage als Normalform; GET spiegelt; erneutes POST
    überschreibt (genau eine Zeile je Schlüssel)."""
    _seed_admin_und_normal(client)
    response = client.post("/admin/meldungen", json={
        "jellyfin_url": " http://localhost:8096 ",
        "jellyfin_api_key": "schl123",
        "invite_gueltigkeit_tage": "14",
    })
    assert response.status_code == 200

    gespiegelt = client.get("/admin/meldungen").json()
    assert gespiegelt["jellyfin_url"] == " http://localhost:8096 ", (
        "verbatim — die Naht trimmt beim LESEN, nicht die Ablage")
    assert gespiegelt["jellyfin_api_key"] == "schl123"
    assert gespiegelt["invite_gueltigkeit_tage"] == "14"

    # Überschreiben + Leeren (legaler Leerwert):
    client.post("/admin/meldungen", json={
        "jellyfin_url": "http://127.0.0.1:8096",
        "jellyfin_api_key": "",
        "invite_gueltigkeit_tage": "7",
    })
    geleert = client.get("/admin/meldungen").json()
    assert geleert["jellyfin_url"] == "http://127.0.0.1:8096"
    assert geleert["jellyfin_api_key"] == ""

    # Ablage-Prüfung: genau eine Zeile je Schlüssel (UPSERT, kein append).
    conn = sqlite3.connect(client.app.state.settings.db_path)
    try:
        anzahl = conn.execute(
            "SELECT COUNT(*) FROM einstellungen WHERE key LIKE 'jellyfin%'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert anzahl == 2


def test_post_dreht_grenzen_und_muell_auf_422(client):
    """tage außerhalb 1–30 (Spec Q12-Bereich) und Nichtzahl → 422, mit
    den Randwerten 1 und 30 selbst legal."""
    _seed_admin_und_normal(client)
    for schlecht in ("0", "31", "-5", "abc", ""):
        response = client.post("/admin/meldungen", json={
            "jellyfin_url": "http://x", "jellyfin_api_key": "k",
            "invite_gueltigkeit_tage": schlecht,
        })
        assert response.status_code == 422, f"'{schlecht}' muss 422 geben"
    for rand in ("1", "30"):
        response = client.post("/admin/meldungen", json={
            "jellyfin_url": "http://x", "jellyfin_api_key": "k",
            "invite_gueltigkeit_tage": rand,
        })
        assert response.status_code == 200, f"'{rand}' ist legal"


# ── Worker-Naht: DB EINZIGE Quelle (ENV tot) ─────────────────────────────


def test_worker_naht_liest_db_und_ignoriert_env(tmp_path, monkeypatch):
    """Die Default-Konfigleserin des Workers öffnet ihren eigenen
    Anschluss auf die Settings-Tabelle; gesetzte JELLYFIN_*-ENV-Werte
    werden IGNORIERT (Ein-Quelle-Entscheid 10.12.)."""
    from app.einstellungen import JELLYFIN_API_KEY, JELLYFIN_URL, setzen
    from app.melden_worker import MeldenWorker

    db_pfad = str(tmp_path / "viewer.sqlite3")
    conn = sqlite3.connect(db_pfad)
    init_database(conn)
    setzen(conn, JELLYFIN_URL, "http://localhost:8096")
    setzen(conn, JELLYFIN_API_KEY, "db-schluessel")
    conn.commit()
    conn.close()

    # ENV gesetzt — darf die Lesung NICHT mehr interessieren:
    monkeypatch.setenv("JELLYFIN_URL", "http://env.example")
    monkeypatch.setenv("JELLYFIN_API_KEY", "env-key")

    worker = MeldenWorker(db_pfad)
    konfig = worker._lies_jellyfin_konfig()
    assert konfig == ("http://localhost:8096", "db-schluessel"), (
        "DB gewinnt; ENV ist nach S2 wirkungslos (KEIN Fallback)")

    # Leere Tabelle → Disabled-Vertrag (zwei Leerstrings):
    conn = sqlite3.connect(db_pfad)
    conn.execute("DELETE FROM einstellungen")
    conn.commit()
    conn.close()
    assert worker._lies_jellyfin_konfig() == ("", "")


# ── Template- + i18n-Nagel ───────────────────────────────────────────────


def test_template_traegt_nav_section_felder_und_fallbacks():
    """admin.html: vierter Nav-Slot nach Betrieb, Section mit den drei
    Feldern + Speichern + Rueckmeldung, deutsches FALLBACK-Objekt für
    admin.meldungen.* (Muster admin.users.loeschen)."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    for marke in ('href="#slot-meldungen"', 'id="nav-meldungen"',
                  'id="slot-meldungen"', 'id="meldungen-url"',
                  'id="meldungen-api-key"', 'id="meldungen-tage"',
                  'id="meldungen-speichern"', 'id="meldungen-rueckmeldung"',
                  "admin.meldungen.url.label", "admin.meldungen.speichern"):
        assert marke in html, f"Template-Marke fehlt: {marke}"
    # Der Nav-Eintrag steht NACH Betrieb (vierter Slot, Spec-Default).
    assert html.index("nav-betrieb") < html.index("nav-meldungen") \
        < html.index("nav-logo")


def test_i18n_keyspace_in_allen_vier_sprachdateien():
    """admin.meldungen.* existiert in de/en/fr/de-ch (Parität via
    bestehenden Paritätstest; hier: Schlüsselbasis probeweise)."""
    basis = REPO / "app" / "static" / "i18n"
    schluesselprobe = ("admin.meldungen.nav", "admin.meldungen.url.label",
                       "admin.meldungen.key.label",
                       "admin.meldungen.tage.label",
                       "admin.meldungen.speichern",
                       "admin.meldungen.rueckmeldung.ok",
                       "admin.meldungen.rueckmeldung.fehler")
    for sprache in ("de", "en", "fr", "de-ch"):
        datei = basis / f"{sprache}.json"
        texte = json.loads(datei.read_text(encoding="utf-8"))
        fuer_sprache = texte.get("admin", {}).get("meldungen", {})
        for schluessel in schluesselprobe:
            kurz = schluessel.split(".", 2)[2]
            assert kurz in fuer_sprache, (
                f"{datei.name}: {schluessel} fehlt")
