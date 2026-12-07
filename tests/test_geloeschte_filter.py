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

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.schema import FLAG_COLUMNS
from app.security import hash_token
from tests.catalog_testutil import JPG_BYTES, make_jpg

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
