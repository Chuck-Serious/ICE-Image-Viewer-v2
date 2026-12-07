"""Ansichts-Filter 'Nur private' Backend (#34, TB-28).

Abgedeckte Nahtstellen:

(P1) GET /api/albums/{name}/images?filter=privat — BACKEND-gefiltert:
     nur Bilder mit EXISTS (SELECT 1 FROM private_marks pm WHERE
     pm.image_id = i.id), Visibility-Regeln der TB-5-Welt bleiben
     VORGELAGERT (Admin: alle Marks; Markierer: NUR die eigenen Marks —
     Fremd-Marks sind ihm nach ADR-0006 ohnehin unsichtbar, der Filter
     verengt die Sichtmenge nur und zeigt NIE Bilder, die er nicht
     ohnehin sähe).
(P2) GET /api/images/all?filter=privat — dieselbe Semantik auf der
     Quersicht ('#root' ausgenommen, sortiert nach (album, path_rel)).
(P3) Validierte Enum: unbekannter Filterwert → sauberes 422 an BEIDEN
     Endpoints (nicht stiller Ignore).
(P4) Ohne Parameter bleiben BEIDE Endpoints bytefür-ethisch unverändert
     (Normalliste, kein Creep-Feld).
(P5) EXPLAIN-Verifikation (Hausregel TB-26a: kein blinder Neuer-Index):
     der EXISTS-Pfad nimmt den bestehenden Primary-Key
     private_marks.image_id (INTEGER PRIMARY KEY/rowid) — bewiesen am
     aus Produktionsteilen komponierten Statement beider Queryformen.

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs,
echte Temp-SQLite; Marks über den ECHTEN Markierpfad
POST /api/images/{path}/private (kein DB-Gebrauchs-Mocking).
"""

import pathlib
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.security import hash_token
from tests.catalog_testutil import make_jpg

TOKEN_ADMIN = "tb28-token-admin"
TOKEN_MARKERIN = "tb28-token-markerin"
TOKEN_FREMD = "tb28-token-fremd"
TOKEN_NORMAL = "tb28-token-normal"


def baue_app(verzeichnis: pathlib.Path) -> TestClient:
    from app.config import Settings

    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="tb28-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def seed_benutzer(db_pfad: pathlib.Path) -> None:
    """Vier Rollen: Admin, Markiererin (nur mark_private), Fremd-Markierer,
    rollfremder Nutzer (gar kein Flag)."""
    from app.schema import FLAG_COLUMNS

    jetzt = "2026-12-07T12:00:00+00:00"
    rollen = {
        "chef@example.org": (TOKEN_ADMIN, {}, 1),
        "clara@example.org": (TOKEN_MARKERIN, {"mark_private": 1}, 0),
        "bjarne@example.org": (TOKEN_FREMD, {"mark_private": 1}, 0),
        "lieschen@example.org": (TOKEN_NORMAL, {}, 0),
    }
    flags = ",".join(FLAG_COLUMNS)
    conn = sqlite3.connect(db_pfad)
    try:
        for email, (token, aktiv, admin) in rollen.items():
            belegung = ",".join(
                "1" if name in aktiv else "0" for name in FLAG_COLUMNS
            )
            cur = conn.execute(
                f"INSERT INTO users (email, {flags}, is_admin, created_at)"
                f" VALUES (?, {belegung}, ?, ?)",
                (email, admin, jetzt),
            )
            conn.execute(
                "INSERT INTO devices (user_id, token_hash, label,"
                " created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                (cur.lastrowid, hash_token(token), f"Gerät {email}", jetzt, jetzt),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def privat_welt(tmp_path):
    """Bestand: Urlaub/u00..u02 + Familie/f00. Marks über den ECHTEN
    Endpoint: u00 durch clara, u01 durch bjarne, f00 durch clara."""
    verzeichnis = tmp_path
    root = verzeichnis / "images"
    root.mkdir()
    for name in ("u00.jpg", "u01.jpg", "u02.jpg"):
        make_jpg(root / "Urlaub", name)
    make_jpg(root / "Familie", "f00.jpg")

    client = baue_app(verzeichnis)
    with client:
        seed_benutzer(verzeichnis / "viewer.sqlite3")
        assert client.post("/api/admin/rescan").status_code == 200

        def als(token: str) -> None:
            client.cookies.set("device_token", token)

        def markiere_privat(token: str, pfad: str) -> None:
            als(token)
            antwort = client.post(f"/api/images/{pfad}/private")
            assert antwort.status_code == 200, antwort.text

        markiere_privat(TOKEN_MARKERIN, "Urlaub/u00.jpg")
        markiere_privat(TOKEN_FREMD, "Urlaub/u01.jpg")
        markiere_privat(TOKEN_MARKERIN, "Familie/f00.jpg")
        als(TOKEN_ADMIN)

        yield SimpleNamespace(client=client, root=root)


def _pfade(koerper: dict) -> list[str]:
    return [eintrag["path_rel"] for eintrag in koerper["items"]]


# ------------------------- P1: Einzelalbum, backend-gefiltert (#34 AC)


def test_einzelalbum_filter_privat_als_admin(privat_welt):
    """Admin: genau die privat markierten Bilder DES Albums, sortiert;
    total zählt ehrlich nur die Gefilterten."""
    privat_welt.client.cookies.set("device_token", TOKEN_ADMIN)
    koerper = privat_welt.client.get(
        "/api/albums/Urlaub/images", params={"filter": "privat"}
    ).json()
    assert _pfade(koerper) == ["Urlaub/u00.jpg", "Urlaub/u01.jpg"]
    assert koerper["total"] == 2


def test_einzelalbum_filter_privat_markiererin_sieht_nur_eigene_marks(
    privat_welt,
):
    """ADR-0006 vorgelagert: clara (Markiererin) sieht ihre EIGENE Mark
    u00 — u01 (bjarne) bleibt unsichtbar, der Filter zeigt NIE Bilder,
    die sie ohnehin nicht sehen dürfte."""
    privat_welt.client.cookies.set("device_token", TOKEN_MARKERIN)
    koerper = privat_welt.client.get(
        "/api/albums/Urlaub/images", params={"filter": "privat"}
    ).json()
    assert _pfade(koerper) == ["Urlaub/u00.jpg"]

    koerper = privat_welt.client.get(
        "/api/albums/Familie/images", params={"filter": "privat"}
    ).json()
    assert _pfade(koerper) == ["Familie/f00.jpg"]


def test_einzelalbum_filter_privat_fremd_markierer_nur_own(privat_welt):
    privat_welt.client.cookies.set("device_token", TOKEN_FREMD)
    koerper = privat_welt.client.get(
        "/api/albums/Urlaub/images", params={"filter": "privat"}
    ).json()
    assert _pfade(koerper) == ["Urlaub/u01.jpg"]


def test_einzelalbum_filter_privat_rollfremd_leer(privat_welt):
    """Rollfremder Nutzer ohne mark_private: der Filter ist für ihn gar
    nicht erreichbar (Option); ruft er ihn dennoch, bleibt das Ergebnis
    die LEERE Schnittmenge — kein Leak, keine Errate-Probe."""
    privat_welt.client.cookies.set("device_token", TOKEN_NORMAL)
    koerper = privat_welt.client.get(
        "/api/albums/Urlaub/images", params={"filter": "privat"}
    ).json()
    assert koerper["items"] == []
    assert koerper["total"] == 0


# ------------------------------ P2: Quersicht, backend-gefiltert (#34 AC)


def test_quersicht_filter_privat_als_admin(privat_welt):
    privat_welt.client.cookies.set("device_token", TOKEN_ADMIN)
    koerper = privat_welt.client.get(
        "/api/images/all", params={"filter": "privat"}
    ).json()
    # Sortierung (album, path_rel); '#root' ausgenommen wie gehabt.
    assert _pfade(koerper) == [
        "Familie/f00.jpg",
        "Urlaub/u00.jpg",
        "Urlaub/u01.jpg",
    ]
    assert koerper["total"] == 3
    assert koerper["meta"]["modus"] == "quersicht"


def test_quersicht_filter_privat_markiererin_nur_eigene(privat_welt):
    privat_welt.client.cookies.set("device_token", TOKEN_MARKERIN)
    koerper = privat_welt.client.get(
        "/api/images/all", params={"filter": "privat"}
    ).json()
    assert _pfade(koerper) == ["Familie/f00.jpg", "Urlaub/u00.jpg"]


# ------------------------------------------ P3: validierte Enum → 422


@pytest.mark.parametrize("endpoint", [
    "/api/albums/Urlaub/images",
    "/api/images/all",
])
def test_unbekannter_filterwert_422_an_beiden_endpoints(privat_welt, endpoint):
    privat_welt.client.cookies.set("device_token", TOKEN_ADMIN)
    antwort = privat_welt.client.get(endpoint, params={"filter": "geheim"})
    assert antwort.status_code == 422


def test_filter_enum_ist_case_sensitive(privat_welt):
    """Enum exakt: 'Privat' (falsche Schreibweise) ist kein stiller
    Treffer, sondern ebenfalls 422."""
    privat_welt.client.cookies.set("device_token", TOKEN_ADMIN)
    antwort = privat_welt.client.get(
        "/api/albums/Urlaub/images", params={"filter": "Privat"}
    )
    assert antwort.status_code == 422


# --------------------------------- P4: Normallisten bleiben unverändert


def test_endpoints_ohne_filter_unveraendert(privat_welt):
    """Ohne filter-Param: volles (sichtbares) Album — kein Creep-Feld,
    keine schleichende Verengung durch den neuen Parameter."""
    privat_welt.client.cookies.set("device_token", TOKEN_ADMIN)
    koerper = privat_welt.client.get("/api/albums/Urlaub/images").json()
    assert _pfade(koerper) == ["Urlaub/u00.jpg", "Urlaub/u01.jpg", "Urlaub/u02.jpg"]
    for eintrag in koerper["items"]:
        assert "privat" not in eintrag
    koerper = privat_welt.client.get("/api/images/all").json()
    assert len(koerper["items"]) == 4


# ------- P5: EXPLAIN — EXISTS nimmt den PK private_marks.image_id (TB-26a)


def _plan_fuer(conn, where: str, params: tuple, abschluss: str):
    sql = (
        "SELECT i.path_rel, i.album FROM images i"
        " WHERE i.deleted_at IS NULL" + where + abschluss
    )
    return [
        zeile[-1]
        for zeile in conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    ]


def _privat_fragment():
    from app.catalog import PRIVAT_MARKIERT_FRAGMENT
    return PRIVAT_MARKIERT_FRAGMENT


def _beweise_pk_nutzung(details: list[str]) -> None:
    """EXPLAIN-Semantik: SQLite nennt korrelierte Unterabfragen nach ihrem
    ALIAS (pm/pf), nicht nach dem Tabellennamen — der Aliase-Mapping wird
    hier OFFENSICHTLICH gemacht (beide Fragmente in app/catalog.py befragen
    ausschließlich private_marks unter den Aliases pm/pf). Beweiskette:
    (1) JEDE korrelierte Skalar-Unterabfrage im Plan hat eine Zeile, die
    per INTEGER PRIMARY KEY (rowid=?) sucht; (2) private_marks.image_id
    IST der Rowid-Alias (INTEGER PRIMARY KEY) — dasselbe Pragma-Versprechen
    wie der bestehende Index, Hausregel TB-26a (kein neuer Index)."""
    subs = [i for i, d in enumerate(details) if "CORRELATED SCALAR SUBQUERY" in d]
    assert subs, f"EXPLAIN zeigt keine EXISTS-Unterabfragen: {details}"
    suchende = [
        d for d in details
        if d.startswith("SEARCH") and "USING INTEGER PRIMARY KEY (rowid=?)" in d
    ]
    assert len(suchende) >= len(subs), (
        f"Nicht jede EXISTS-Unterabfrage nimmt den Rowid-PK: {details}")


def _image_id_ist_rowid_alias(conn) -> None:
    sqlite_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='private_marks'"
    ).fetchone()[0]
    normalisiert = " ".join(sqlite_sql.split())
    assert "image_id INTEGER PRIMARY KEY" in normalisiert, sqlite_sql
    spalten = {
        name: pk for _, name, _, _, _, pk in conn.execute(
            "PRAGMA table_info(private_marks)").fetchall()
    }
    assert spalten["image_id"] == 1, (
        "private_marks.image_id ist kein Rowid-Alias — Plan-Schluss kippt")


def test_explain_einzelalbum_form_nimmt_primary_key(privat_welt):
    """Hausregel TB-26a bewiesen, nicht behauptet: der korrelierte EXISTS
    greift über den BESTEHENDEN Primary-Key private_marks.image_id —
    kein neuer Index eingezogen."""
    from app.catalog import _sichtbarkeits_filter

    conn = sqlite3.connect(privat_welt.root.parent / "viewer.sqlite3")
    try:
        vis_sql, vis_params = _sichtbarkeits_filter(None, False)  # Nicht-Admin
        details = _plan_fuer(
            conn,
            " AND i.album = ?" + vis_sql + _privat_fragment(),
            ("Urlaub", *vis_params, 50, 0),
            " ORDER BY i.path_rel LIMIT ? OFFSET ?",
        )
        _image_id_ist_rowid_alias(conn)
    finally:
        conn.close()
    _beweise_pk_nutzung(details)


def test_explain_quersicht_form_nimmt_primary_key(privat_welt):
    from app.catalog import _sichtbarkeits_filter

    conn = sqlite3.connect(privat_welt.root.parent / "viewer.sqlite3")
    try:
        vis_sql, vis_params = _sichtbarkeits_filter(None, False)
        details = _plan_fuer(
            conn,
            " AND i.album != ?" + vis_sql + _privat_fragment(),
            ("#root", *vis_params, 50, 0),
            " ORDER BY i.album, i.path_rel LIMIT ? OFFSET ?",
        )
        _image_id_ist_rowid_alias(conn)
    finally:
        conn.close()
    _beweise_pk_nutzung(details)


def test_kein_zusaetzlicher_index_auf_private_marks(privat_welt):
    """Schema-Invariante: private_marks behält GENAU den Primary-Key —
    die Hausregel 'kein blinder Neuer-Index' wird auch materiell
    eingehalten (KOSTEN: keine Schema-Erweiterung)."""
    conn = sqlite3.connect(privat_welt.root.parent / "viewer.sqlite3")
    try:
        indizes = conn.execute(
            "SELECT name, sql FROM sqlite_master"
            " WHERE type = 'index' AND tbl_name = 'private_marks'"
        ).fetchall()
    finally:
        conn.close()
    namen = {name for name, _ in indizes}
    # Nur der implizite PK-Index — kein zusätzlicher Explizit-Index.
    assert namen <= {
        "sqlite_autoindex_private_marks_1",
    }, f"Unerwartete Indizes auf private_marks: {namen}"
