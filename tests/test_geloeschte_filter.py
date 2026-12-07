"""Admin-Filter 'Nur Geloeschte' Backend + Serve-deleted_at-Guard (#30, TB-26a).

Abgedeckte Nahtstellen:
(S1) Serve-Guard: Bild-Serve auf soft-geloeschtem Katalogeintrag -> 404;
     aktive Bilder -> 200 (Verhalten unveraendert). LAGENORDNUNG: das
     503-Medienstamm-Gate bleibt vorgelagert, der Guard prueft NUR die
     Rekord-Ebene (deleted_at) NACH der Stamm-Verify-Datei, VOR dem
     File-Access — demonstriert daran, dass die Datei PHYSISCH
     wieder vorhanden ist und allein der Katalogzustand den 404 liefert.
(S2) GET /api/albums/{name}/images?geloeschte=1 als Admin -> Liste der
     soft-geloeschten Bilder DES Albums (path_rel + deleted_at + album),
     sortiert nach path_rel. name ist das konkrete Album (keine
     '%'-Semantik); Kombinierbarkeit mit /api/images/all ist bewusst
     NICHT Teil von #30 (Notiz fuer #31).
(S3) geloeschte=1 als Nicht-Admin/anonym -> 404 (ADR-0006: Existenz
     nicht ratbar — dieselbe Konvention wie beim Privat-Serve).
(S4) Liste ohne geloeschte-Param bleibt unverändert: nur aktive
     Eintraege, keine deleted_at-Felder in den Items.

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs,
echte Temp-SQLite, Weichloeschung ueber den EINEN echten Ingest-Pfad
(Datei entfernen + Rescan) — kein Mocking (ADR-0006).
"""

import pathlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.schema import FLAG_COLUMNS
from app.security import hash_token
from tests.catalog_testutil import JPG_BYTES, make_jpg

WEB_DIR = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"

TOKEN_ADMIN = "tb26-token-admin"
TOKEN_NORMAL = "tb26-token-normal"


def baue_app(verzeichnis: Path) -> TestClient:
    """App mit injizierten Test-Settings (isolierter Stamm, isolierte DB)."""
    settings = Settings_fabrik(verzeichnis)
    return TestClient(create_app(settings=settings))


def Settings_fabrik(verzeichnis: Path):
    from app.config import Settings

    return Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="tb26-admin-token",
        cookie_secure=False,
    )


def seed_benutzer(db_pfad: Path) -> None:
    """Admin + Normalbenutzer je mit Device-Token (Cookies im Test)."""
    jetzt = "2026-12-07T12:00:00+00:00"
    flags = ",".join(FLAG_COLUMNS)
    platzhalter = ",".join("?" * len(FLAG_COLUMNS))
    conn = sqlite3.connect(db_pfad)
    try:
        cur = conn.execute(
            f"INSERT INTO users (email, {flags}, is_admin, created_at)"
            f" VALUES (?, {platzhalter}, 0, ?)",
            ("lieschen@example.org", *((0,) * len(FLAG_COLUMNS)), jetzt),
        )
        normaler_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO users (email, created_at, is_admin) VALUES (?, ?, 1)",
            ("chef@example.org", jetzt),
        )
        admin_id = cur.lastrowid
        for user_id, token in ((admin_id, TOKEN_ADMIN), (normaler_id, TOKEN_NORMAL)):
            conn.execute(
                "INSERT INTO devices (user_id, token_hash, label,"
                " created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, hash_token(token), f"Gerät {user_id}", jetzt, jetzt),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def geloeschte_welt(tmp_path):
    """Client + Stamm; Index enthält WEICH GELÖSCHTE Einträge.

    Bestand: Urlaub/u00,u01,u02.jpg + Familie/f00.jpg; u00/u02 werden
    physisch entfernt und per Rescan weich gelöscht (der EINE echte
    Ingest-Pfad, guarded_rescan-Kontext seit Remediation).
    """
    verzeichnis = tmp_path
    root = verzeichnis / "images"
    root.mkdir()
    for name in ("u00.jpg", "u01.jpg", "u02.jpg"):
        make_jpg(root / "Urlaub", name)
    make_jpg(root / "Familie", "f00.jpg")

    client = baue_app(verzeichnis)
    with client:
        # Erst App-Start (Legt Portalschema an), dann Benutzer-Seeding:
        seed_benutzer(verzeichnis / "viewer.sqlite3")
        client.post("/api/admin/rescan")
        # Zwei Dateien wegziehen -> nächster Rescan stuft sie weich gelöscht:
        (root / "Urlaub" / "u00.jpg").unlink()
        (root / "Urlaub" / "u02.jpg").unlink()
        stat = client.post("/api/admin/rescan").json()
        assert stat["deleted_soft"] == 2
        yield SimpleNamespace(
            client=client,
            root=root,
            verzeichnis=verzeichnis,
        )


def _als(cookies_client: TestClient, token: str) -> None:
    cookies_client.cookies.set("device_token", token)


# ------------------------------------------------- S1: Serve-Guard (#30 AC)


def test_serve_aktives_bild_liefert_200(geloeschte_welt):
    """Unverändertes Verhalten für aktive Bilder."""
    resp = geloeschte_welt.client.get("/api/images/Urlaub/u01.jpg")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/")


def test_serve_soft_geloeschtes_bild_liefert_404_rekordguard(geloeschte_welt):
    """Soft-gelöschter Eintrag -> 404, OBWOHL die Datei physisch da ist.

    Der Diskriminator gegen einen blossen File-Check: die Datei wird
    vor dem Serve zurückgelegt. Versagt der Rekord-Guard (deleted_at),
    würde die Route 200 liefern. LAGENORDNUNG dokumentiert im
    Route-Docstring: 503-Gate vorgelagert, Guard auf Rekord-Ebene.
    """
    (geloeschte_welt.root / "Urlaub" / "u00.jpg").write_bytes(JPG_BYTES)
    resp = geloeschte_welt.client.get("/api/images/Urlaub/u00.jpg")
    assert resp.status_code == 404


# --------------------------- S2: geloeschte=1 als Admin (#30 AC, sortiert)


def test_geloeschte_filter_als_admin_listet_sortiert_mit_deleted_at(geloeschte_welt):
    """Admin: nur die weich gelöschten Einträge DES Albums, path_rel-sortiert."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    resp = client.get("/api/albums/Urlaub/images", params={"geloeschte": "1"})
    assert resp.status_code == 200
    koerper = resp.json()
    items = koerper["items"]
    assert [i["path_rel"] for i in items] == [
        "Urlaub/u00.jpg",
        "Urlaub/u02.jpg",
    ]
    for eintrag in items:
        assert eintrag["album"] == "Urlaub"
        assert isinstance(eintrag["deleted_at"], str) and eintrag["deleted_at"]


def test_geloeschte_filter_ist_albumgebunden(geloeschte_welt):
    """Parameter bezieht sich auf EIN Album — andere Alben liefern deren
    eigenen (leeren) Satz, niemals ein Quer-Resultat."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    koerper = client.get(
        "/api/albums/Familie/images", params={"geloeschte": "1"}
    ).json()
    assert koerper["items"] == []


# ------------------------------------- S3: Nicht-Admin -> 404 (ADR-0006)


def test_geloeschte_filter_als_normaler_nutzer_404(geloeschte_welt):
    client = geloeschte_welt.client
    _als(client, TOKEN_NORMAL)
    resp = client.get("/api/albums/Urlaub/images", params={"geloeschte": "1"})
    assert resp.status_code == 404


def test_geloeschte_filter_anonym_404(geloeschte_welt):
    resp = geloeschte_welt.client.get(
        "/api/albums/Urlaub/images", params={"geloeschte": "1"}
    )
    assert resp.status_code == 404


# --------------------------------- S4: Normalliste bleibt ohne Gelöschtes


def test_normale_liste_ohne_geloeschte_eintraege_und_ohne_deleted_at_field(
    geloeschte_welt,
):
    """Ohne geloeschte-Param: nur aktive Bilder, Items führen kein
    deleted_at-Feld — die Friss-oder-Lass-Konvention derlisten bleibt
    unangetastet (auch als Admin)."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    koerper = client.get("/api/albums/Urlaub/images").json()
    assert [i["path_rel"] for i in koerper["items"]] == ["Urlaub/u01.jpg"]
    for eintrag in koerper["items"]:
        assert "deleted_at" not in eintrag


# ------------- S5: datei_vorhanden-Flag im Geloeschte-Listing (#31, TB-26b)


def test_geloeschte_listing_traegt_datei_vorhanden(geloeschte_welt):
    """Grundlage für den FE-Restore-Knopf (#31): Enable-Entscheid braucht
    die REALE Datei-Existenz. Bewusst als Listing-Flag statt HEAD-Probe
    gegen /api/images — deren deleted_at-Rekord-Guard (#30) antwortet für
    soft-gelöschte Einträge IMMER 404 (siehe S1), die Existenz der Datei
    ist dort also nicht unterscheidbar (Serve-Guard als Bedrohung)."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    # u00 physisch zurücklegen (real vorhanden), u02 bleibt weg:
    (geloeschte_welt.root / "Urlaub" / "u00.jpg").write_bytes(JPG_BYTES)
    koerper = client.get(
        "/api/albums/Urlaub/images", params={"geloeschte": "1"}
    ).json()
    flag_map = {
        eintrag["path_rel"]: eintrag["datei_vorhanden"]
        for eintrag in koerper["items"]
    }
    assert flag_map["Urlaub/u00.jpg"] is True
    assert flag_map["Urlaub/u02.jpg"] is False


def test_datei_vorhanden_flag_fehlt_in_der_normalliste(geloeschte_welt):
    """Das Flag gehört NUR zum Geloeschte-Modus — kein Creep-Feld in den
    aktiven Listen (Friss-oder-Lass-Konvention von S4 bleibt unverändert)."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    koerper = client.get("/api/albums/Urlaub/images").json()
    for eintrag in koerper["items"]:
        assert "datei_vorhanden" not in eintrag


# ---------------------- S6: Restore-Endpoint, ID-erhaltend (#31, TB-26b)


def _db_conn(geloeschte_welt):
    conn = sqlite3.connect(geloeschte_welt.verzeichnis / "viewer.sqlite3")
    conn.row_factory = sqlite3.Row
    return conn


def test_restore_als_admin_id_erhaltend_marks_intakt(geloeschte_welt):
    """Restore-Kern (#31 AC): deleted_at=NULL auf DERSELBEN Zeile (UPDATE,
    kein Neuinsert) — images.id bleibt identisch und die an id gebundenen
    Marks (favorites/private_marks/image_views) überleben den Restore."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    (geloeschte_welt.root / "Urlaub" / "u00.jpg").write_bytes(JPG_BYTES)

    conn = _db_conn(geloeschte_welt)
    try:
        zeile = conn.execute(
            "SELECT id, deleted_at FROM images WHERE path_rel = 'Urlaub/u00.jpg'"
        ).fetchone()
        bild_id, deleted_vorher = zeile["id"], zeile["deleted_at"]
        assert deleted_vorher is not None  # Voraussetzung: weich gelöscht
        nutzer_id = conn.execute(
            "SELECT id FROM users WHERE email = 'lieschen@example.org'"
        ).fetchone()["id"]
        # Marks-Tabellen werden lazy angelegt (views_state.ensure_views_
        # schema); der Test simuliert Nutzer Gebrauch (Favorit + Privat):
        from app.views_state import ensure_views_schema
        ensure_views_schema(conn)
        conn.execute(
            "INSERT INTO favorites (user_id, image_id, created_at)"
            " VALUES (?, ?, '2026-12-07T09:00:00+00:00')",
            (nutzer_id, bild_id),
        )
        conn.execute(
            "INSERT INTO private_marks (image_id, marked_by, marked_at)"
            " VALUES (?, ?, '2026-12-07T09:00:00+00:00')",
            (bild_id, nutzer_id),
        )
        conn.commit()
    finally:
        conn.close()

    antwort = client.post("/api/albums/Urlaub/restore/Urlaub/u00.jpg")
    assert antwort.status_code == 200
    koerper = antwort.json()
    assert koerper["restored"] is True
    assert koerper["id"] == bild_id  # ID-ERHALT: dieselbe Zeile
    assert koerper["path_rel"] == "Urlaub/u00.jpg"

    conn = _db_conn(geloeschte_welt)
    try:
        zeile = conn.execute(
            "SELECT id, deleted_at FROM images WHERE path_rel = 'Urlaub/u00.jpg'"
        ).fetchone()
        assert zeile["id"] == bild_id  # weiterhin dieselbe ID
        assert zeile["deleted_at"] is None  # Kern: UPDATE, kein Neuinsert
        assert conn.execute(
            "SELECT COUNT(*) FROM favorites WHERE image_id = ?", (bild_id,)
        ).fetchone()[0] == 1  # Favorit-Mark überlebt
        assert conn.execute(
            "SELECT COUNT(*) FROM private_marks WHERE image_id = ?", (bild_id,)
        ).fetchone()[0] == 1  # Privat-Mark überlebt
    finally:
        conn.close()


def test_restore_ueberlebt_serve_404_und_verlaesst_geloeschte_sicht(geloeschte_welt):
    """#31 AC: nach Restore serviert das Bild wieder (Serve-Guard sieht
    aktiven Eintrag) und die Geloeschte-Liste zeigt es nicht mehr."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    (geloeschte_welt.root / "Urlaub" / "u00.jpg").write_bytes(JPG_BYTES)
    assert client.get("/api/images/Urlaub/u00.jpg").status_code == 404  # Guard
    assert client.post(
        "/api/albums/Urlaub/restore/Urlaub/u00.jpg"
    ).status_code == 200
    assert client.get("/api/images/Urlaub/u00.jpg").status_code == 200
    koerper = client.get(
        "/api/albums/Urlaub/images", params={"geloeschte": "1"}
    ).json()
    assert [i["path_rel"] for i in koerper["items"]] == ["Urlaub/u02.jpg"]


def test_restore_als_normaler_nutzer_404(geloeschte_welt):
    """Wie geloeschte=1 (S3): Existenz nicht ratbar, 404 statt 403."""
    client = geloeschte_welt.client
    _als(client, TOKEN_NORMAL)
    (geloeschte_welt.root / "Urlaub" / "u00.jpg").write_bytes(JPG_BYTES)
    assert client.post(
        "/api/albums/Urlaub/restore/Urlaub/u00.jpg"
    ).status_code == 404


def test_restore_anonym_404(geloeschte_welt):
    assert geloeschte_welt.client.post(
        "/api/albums/Urlaub/restore/Urlaub/u00.jpg"
    ).status_code == 404


def test_restore_aktiven_eintrags_und_unbekannten_pfads_404(geloeschte_welt):
    """Restore zielt NUR auf weich gelöschte Zeilen: Aktive Einträge und
    unbekannte Pfade sind 404 (idempotent-rein, kein Upsert-by-accident)."""
    client = geloeschte_welt.client
    _als(client, TOKEN_ADMIN)
    assert client.post(
        "/api/albums/Urlaub/restore/Urlaub/u01.jpg"  # aktiv, nie gelöscht
    ).status_code == 404
    assert client.post(
        "/api/albums/Urlaub/restore/Urlaub/niemanda.jpg"
    ).status_code == 404
    assert client.post(
        "/api/albums/Urlaub/restore/../etc/passwd"  # Pfadsicherheit
    ).status_code == 404


# ---------- S7: Ansicht-Dropdown-Option 'Nur Geloeschte', admin-conditional
#            (serverseitiges Conditional-Render, TB-19a-panel_verfuegbar-
#            Muster: kein FE-Leak, Nicht-Admins/anonym sehen die Option gar
#            nicht erst im HTML).


def _html_fuer(cookies_client, token):
    cookies_client.cookies.set("device_token", token)
    return cookies_client.get("/").text


def test_ansichtsoption_geloeschte_nur_im_admin_html(geloeschte_welt):
    html = _html_fuer(geloeschte_welt.client, TOKEN_ADMIN)
    assert 'value="geloeschte"' in html


def test_ansichtsoption_geloeschte_fehlt_beim_normalen_nutzer(geloeschte_welt):
    html = _html_fuer(geloeschte_welt.client, TOKEN_NORMAL)
    assert 'value="geloeschte"' not in html


def test_ansichtsoption_geloeschte_fehlt_anonym(geloeschte_welt):
    assert 'value="geloeschte"' not in geloeschte_welt.client.get("/").text


def test_optionslabel_wird_per_i18n_zeichenkette_gesetzt():
    """TB-23a-Mechanik: das Label ist KEIN hardcoded-DE-Literal im Template —
    es wird nach dem i18n-Bootstrap aus TEXTE gesetzt (de.json-Key)."""
    js = pathlib.Path(WEB_DIR / "js" / "viewer.js").read_text(encoding="utf-8")
    assert 'option[value="geloeschte"]' in js
    assert "TEXTE.filter_geloeschte" in js
