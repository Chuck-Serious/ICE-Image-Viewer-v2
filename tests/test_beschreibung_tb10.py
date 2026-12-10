"""TB-10 (#46-Vorläufer): Beschreibung erfassen (User-Finding 10.12., F1).

Der Metadaten-Dialog trug seit jeher Textarea + Speichern-Knopf — beide
bewusst disabled ('Backend folgt TB-10'). Diese Scheibe löst das ein:

Bindende Schnitte:
- Schema: images.beschreibung TEXT (NULL = keine), datenerhaltend
  nachgerüstet per ISOLIERTEM ALTER-Block (Stil-Rubrik app/schema.py,
  Muster _rueste_aufgenommen_nach).
- API: POST /api/images/{path_rel}/beschreibung  {text: str}
  - Guard require_edit_description (401/403 VOR Validierung, Admin
    hält den Flag von Amts wegen).
  - Trim; LEER nach Trim = Beschreibung LÖSCHEN (NULL — gleiches
    'leer = Abmeldung'-Muster wie PUT .../signalnummer).
  - Deckel 2000 Zeichen (sonst 422, bevor geschrieben wird).
  - Unbekanntes/weich gelöschtes Bild → 404.
  - Antwort {ok, beschreibung} — der persistierte (getrimmte) Wert.
- Lesekette: beschreibung reist mit — list_images_page, Quersicht
  (list_all_images_page) und get_active_image (Download/Stream-Naht).
- FE: Textarea wird BEFÜLLT (darstelleMetadaten), Knopf SPEICHERT
  (POST /beschreibung, bodyJson {text}), Toast
  beschreibung.gespeichert; disabled/TODO-Relikte sind NAGEL-pflichtig
  ENTFERNT.
"""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.catalog import ensure_schema
from app.config import Settings
from app.main import create_app
from app.security import hash_token

PFAD = "Urlaub/p00.jpg"


def baue_app(verzeichnis):
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def seed_benutzer(db_pfad: str, email: str, token: str, *,
                  edit_description: bool = False) -> None:
    moment = "2026-12-10T10:00:00+00:00"
    conn = sqlite3.connect(db_pfad)
    try:
        cur = conn.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, moment),
        )
        if edit_description:
            conn.execute(
                "UPDATE users SET edit_description = 1 WHERE email = ?",
                (email,),
            )
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at,"
            " last_seen_at) VALUES (?, ?, ?, ?, ?)",
            (cur.lastrowid, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def welt(tmp_path):
    bilder = tmp_path / "images" / "Urlaub"
    bilder.mkdir(parents=True)
    (bilder / "p00.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 32)

    client = baue_app(tmp_path)
    with client:
        assert client.post("/api/admin/rescan").status_code == 200
        db = str(tmp_path / "viewer.sqlite3")
        seed_benutzer(db, "nutzer@example.org", "tok-1")
        seed_benutzer(db, "autor@example.org", "tok-desc", edit_description=True)
        yield SimpleNamespace(client=client, db=db)


def _als(welt, token: str) -> None:
    welt.client.cookies.set("device_token", token)


def _beschreibung_setzen(welt, text: str) -> None:
    _als(welt, "tok-desc")
    antwort = welt.client.post(
        f"/api/images/{PFAD}/beschreibung", json={"text": text}
    )
    assert antwort.status_code == 200


# ── Schema ───────────────────────────────────────────────────────────────

def test_beschreibung_spalte_nachgeruestet(tmp_path):
    """BESTANDS-DB ohne beschreibung-Spalte: ensure_schema rüstet
    datenerhaltend nach (ALTER-Block); Wert von Nachbarfeldern bleibt."""
    db = tmp_path / "viewer.sqlite3"
    db2 = str(db)
    alt = sqlite3.connect(db2)
    try:
        # Urbild OHNE die Spalte (wie vor TB-10 ausgeliefert):
        alt.executescript("""
            CREATE TABLE images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path_rel TEXT UNIQUE NOT NULL,
                album TEXT NOT NULL,
                mtime REAL, taken_at TEXT, aufgenommen TEXT,
                has_jpg_zwilling INTEGER NOT NULL DEFAULT 0,
                datum_synchro INTEGER, scanned_at TEXT, deleted_at TEXT
            );
            INSERT INTO images (path_rel, album, aufgenommen)
                VALUES ('Alt/a.jpg', 'Alt', '2020-01-01T00:00:00');
        """)
        alt.commit()
    finally:
        alt.close()

    alt2 = sqlite3.connect(db2)
    try:
        ensure_schema(alt2)
        spalten = {zeile[1] for zeile in
                   alt2.execute("PRAGMA table_info(images)")}
        assert "beschreibung" in spalten
        assert alt2.execute(
            "SELECT aufgenommen FROM images WHERE path_rel='Alt/a.jpg'"
        ).fetchone()[0] == "2020-01-01T00:00:00"
    finally:
        alt2.close()


# ── API-Vertrag ──────────────────────────────────────────────────────────

def test_setzen_und_lesen(welt):
    """Freudpfad: setzen (trim!), in der Lesekette (List-Endpoint)
    wiederfinden."""
    _beschreibung_setzen(welt, "  Sonnenuntergang hinter dem Hafen.  ")
    _als(welt, "tok-1")
    liste = welt.client.get(
        "/api/albums/Urlaub/images?page=1&page_size=10")
    assert liste.status_code == 200
    eintrag = liste.json()["items"][0]
    assert eintrag["path_rel"] == PFAD
    assert eintrag["beschreibung"] == "Sonnenuntergang hinter dem Hafen."


def test_leer_loescht(welt):
    """Nur Weißraum → NULL (löschen), Antwort beschreibung=None."""
    _beschreibung_setzen(welt, "Vorher vorhanden.")
    _beschreibung_setzen(welt, "   ")
    _als(welt, "tok-1")
    liste = welt.client.get("/api/albums/Urlaub/images?page=1&page_size=10")
    assert liste.json()["items"][0]["beschreibung"] is None


def test_guard_ohne_flag_403(welt):
    """User OHNE edit_description → 403; anonym → 401 (Guard schlägt VOR
    jeder Validierung — Hausmuster der Metadata-Endpunkte)."""
    _als(welt, "tok-1")
    assert welt.client.post(
        f"/api/images/{PFAD}/beschreibung", json={"text": "x"}
    ).status_code == 403

    welt.client.cookies.clear()
    assert welt.client.post(
        f"/api/images/{PFAD}/beschreibung", json={"text": "x"}
    ).status_code == 401


def test_deckel_2000_zeichen(welt):
    """> 2000 Zeichen → 422, NICHTS geschrieben (Vorher = Nachher)."""
    grenzwert = "x" * 2000
    _beschreibung_setzen(welt, grenzwert)
    _als(welt, "tok-1")
    liste = welt.client.get("/api/albums/Urlaub/images?page=1&page_size=10")
    assert liste.json()["items"][0]["beschreibung"] == grenzwert

    _als(welt, "tok-desc")
    zu_lang = welt.client.post(
        f"/api/images/{PFAD}/beschreibung", json={"text": "x" * 2001})
    assert zu_lang.status_code == 422

    _als(welt, "tok-1")
    liste = welt.client.get("/api/albums/Urlaub/images?page=1&page_size=10")
    assert liste.json()["items"][0]["beschreibung"] == grenzwert  # unverändert


def test_unbekanntes_bild_404(welt):
    _als(welt, "tok-desc")
    assert welt.client.post(
        "/api/images/Nirgendwo/fehlt.jpg/beschreibung",
        json={"text": "x"},
    ).status_code == 404


# ── Frontend-Nägel (TB-10-Relikte weg, Verkabelung da) ───────────────────

def test_frontend_beschreibung_verkabelt():
    import json
    import pathlib

    basis = pathlib.Path(__file__).resolve().parents[1]
    html = (basis / "app" / "templates" / "viewer.html").read_text(
        encoding="utf-8")
    js = (basis / "app" / "static" / "js" / "viewer.js").read_text(
        encoding="utf-8")

    # Relikte entfernt: kein disabled-by-bootstrap, kein TODO-Title,
    # Knopf-Label ohne '(TODO TB-10)'.
    assert "Speichern (TODO TB-10)" not in html
    knopf = [z for z in html.splitlines()
             if 'id="md-beschreibung-speichern"' in z][0]
    assert "disabled" not in knopf

    # JS: bootstrap sperrt nicht mehr; Save-Handler postet
    # {text} an /beschreibung und füllt die Textarea aus dem item.
    assert "Backend-Speichern folgt mit Ticket TB-10" not in js
    assert '"/beschreibung"' in js
    assert "bodyJson: { text" in js  # Shorthand-Payload { text }
    assert 'ELEMENT["md-beschreibung"].value =' in js

    # i18n: Success-Toastschlüssel in ALLEN VIER Sprachen (Parität).
    for sprache in ("de", "en", "fr", "de-ch"):
        katalog = json.loads(
            (basis / "app" / "static" / "i18n" / f"{sprache}.json")
            .read_text(encoding="utf-8"))
        assert katalog.get("beschreibung", {}).get("gespeichert"), (
            f"i18n {sprache}: beschreibung.gespeichert fehlt")
