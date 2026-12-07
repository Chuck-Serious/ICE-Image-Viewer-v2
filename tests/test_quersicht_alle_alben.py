"""API-Tests Quersicht 'Alle Alben' (TB-17, ADR-0006-Privatsphäre).

Abgedeckte Nahtstellen (Seams) des Tickets:
(1) GET /api/images/all: Pagination, Sortierung (album, path_rel),
    '#root'-Ausschluss (Stamm = Technik)
(2) Paging-Grenzen: page_size > 200 wird gekappt, Seite hinter dem Ende
    -> leere Liste (kein 404), page < 1 -> 422
(3) Privatsphäre (ADR-0006, Existenz nicht ratbar): nichtberechtigte
    Nutzer sehen private Bilder weder im Body noch in der ungegsehnen
    Kandidatenmenge des Response-Metas; der aktuelle Markierer sieht sie
(4) 1000er-Deckel: Meta dokumentiert den Deckel, Kandidatenmenge ist
    serverseitig auf die ersten 1000 ungegesehenen begrenzt; 'gesamt'
    zaehlt ehrlich weiter
(5) Index (album, path_rel) existiert nach ensure_schema
(6) Medienstamm weg -> 503 mit Logzeile (Parität zum Einzelalbum)

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs, echte
Temp-SQLite via Settings-Injektion; kein Mocking (ADR-0006).
"""

import logging
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import hash_token


def baue_app(verzeichnis):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


def seed_jpg(ordner: str, name: str) -> bytes:
    return b"\xff\xd8\xff\xe0" + ordner.encode() + name.encode() + b"x" * 16


@pytest.fixture()
def quersicht(tmp_path):
    """Client mit drei echten Alben, Root-Datei und zwei Nutzern."""
    root = tmp_path / "images"
    (root / "Familie").mkdir(parents=True)
    (root / "Urlaub").mkdir()
    for i in range(2):
        (root / "Familie" / f"f{i:02d}.png").write_bytes(seed_jpg("Familie", f"f{i}"))
    for i in range(3):
        (root / "Urlaub" / f"u{i:02d}.jpg").write_bytes(seed_jpg("Urlaub", f"u{i}"))
    (root / "technik-root.gif").write_bytes(b"GIF89a" + b"x" * 8)  # -> '#root'

    client = baue_app(tmp_path)
    with client:
        assert client.post("/api/admin/rescan").status_code == 200
        db_pfad = tmp_path / "viewer.sqlite3"
        uid_anna = seed_nutzer(db_pfad, "anna@example.org", token="token-anna")
        seed_nutzer(db_pfad, "ben@example.org", token="token-ben")

        umgebung = SimpleNamespace(client=client, db_pfad=db_pfad, root=root)

        def als(token: str) -> None:
            client.cookies.set("device_token", token)

        umgebung.als = als
        umgebung.uid_anna = uid_anna
        yield umgebung


def seed_nutzer(db_pfad, email: str, token: str) -> int:
    """Benutzer + Gerät direkt in der DB anlegen; gibt die user_id zurück."""
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-07T09:00:00+00:00"
        cur = conn.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, moment),
        )
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (cur.lastrowid, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def markiere_privat(db_pfad, image_id: int, marked_by: int) -> None:
    """Privat-Markierung direkt setzen (Semantik wie POST /private)."""
    conn = sqlite3.connect(db_pfad)
    try:
        conn.execute(
            "INSERT INTO private_marks (image_id, marked_by, marked_at)"
            " VALUES (?, ?, ?)",
            (image_id, marked_by, "2026-12-07T09:05:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()


def image_id_von(conn: sqlite3.Connection, path_rel: str) -> int:
    return conn.execute(
        "SELECT id FROM images WHERE path_rel = ?", (path_rel,)
    ).fetchone()[0]


# ------------------------------------ Seam (1): Liste, Sortierung, #root


def test_quersicht_paginiert_sortiert_ohne_root(quersicht):
    """GET /api/images/all: quer über alle Alben, sortiert nach
    (album, path_rel); '#root' (Technikstamm) taucht nirgends auf."""
    client = quersicht.client
    resp = client.get("/api/images/all")
    assert resp.status_code == 200
    koerper = resp.json()
    assert koerper["page"] == 1 and koerper["page_size"] == 50
    assert koerper["total"] == 5  # 2 + 3, OHNE top-level '#root'-Datei
    assert [i["path_rel"] for i in koerper["items"]] == [
        "Familie/f00.png", "Familie/f01.png",
        "Urlaub/u00.jpg", "Urlaub/u01.jpg", "Urlaub/u02.jpg",
    ]
    assert [i["album"] for i in koerper["items"]] == \
        ["Familie", "Familie", "Urlaub", "Urlaub", "Urlaub"]
    assert koerper["meta"]["modus"] == "quersicht"
    assert koerper["meta"]["root_ausgeschlossen"] is True
    # Das '#'root'-Pseudoalbum bleibt separat adressierbar (API unangetastet)
    einzeln = client.get("/api/albums/%23root/images")
    assert [i["path_rel"] for i in einzeln.json()["items"]] == ["technik-root.gif"]


def test_quersicht_pagination_durchblaettern_und_randfaelle(quersicht):
    """page_size > 200 -> gekappt; hinter dem Ende -> leere Liste; page<1 -> 422."""
    client = quersicht.client
    s1 = client.get("/api/images/all", params={"page_size": 2}).json()
    s2 = client.get("/api/images/all", params={"page": 2, "page_size": 2}).json()
    s3 = client.get("/api/images/all", params={"page": 3, "page_size": 2}).json()
    assert [i["path_rel"] for i in s1["items"]] == ["Familie/f00.png", "Familie/f01.png"]
    assert [i["path_rel"] for i in s2["items"]] == ["Urlaub/u00.jpg", "Urlaub/u01.jpg"]
    assert [i["path_rel"] for i in s3["items"]] == ["Urlaub/u02.jpg"]
    s99 = client.get("/api/images/all", params={"page": 99}).json()
    assert s99["items"] == [] and s99["total"] == 5
    gekappt = client.get("/api/images/all", params={"page_size": 999}).json()
    assert gekappt["page_size"] == 200
    assert client.get("/api/images/all", params={"page": 0}).status_code == 422


def test_quersicht_ist_eigener_endpoint_vor_catchall_registriert(quersicht):
    """'/api/images/all' darf nicht von der {path_rel:path}-Bildroute
    verschluckt werden ('all' wäre sonst ein Server-404-Rätsel); die
    echte Bildauslieferung funktioniert daneben unverändert."""
    client = quersicht.client
    assert client.get("/api/images/all").status_code == 200
    assert client.get("/api/images/Familie/f00.png").status_code == 200


# ------------------------- Seam (3): Privatsphäre (Body + Meta-Ratbarkeit)


def test_quersicht_privatsphaere_ausgeblendet_in_body_und_meta(quersicht):
    """Anna markiert Urlaub/u01.jpg privat (ADR-0006): Ben sieht das Bild
    WEDER im Body NOCH in der ungegesehenen Kandidatenmenge des Metas —
    die Existenz bleibt unausratbar (kleinere Gesamt-/Kandidatenzahlen
    verraten keine Bild-Ids). Anna (Markiererin) sieht es weiterhin."""
    client, db_pfad = quersicht.client, quersicht.db_pfad
    anna_verbindung = sqlite3.connect(db_pfad)
    try:
        bid = image_id_von(anna_verbindung, "Urlaub/u01.jpg")
    finally:
        anna_verbindung.close()
    markiere_privat(db_pfad, bid, quersicht.uid_anna)

    # Fremder Nutzer: nirgends sichtbar
    quersicht.als("token-ben")
    koerper = client.get("/api/images/all").json()
    pfade = [i["path_rel"] for i in koerper["items"]]
    assert "Urlaub/u01.jpg" not in pfade
    ungesehen = koerper["meta"]["ungesehen"]
    assert "Urlaub/u01.jpg" not in ungesehen["kandidaten"]
    assert ungesehen["gesamt"] == 4
    assert koerper["total"] == 4

    # Markiererin selbst: sieht es (Body, Kandidaten, Zahlen)
    quersicht.als("token-anna")
    koerper_anna = client.get("/api/images/all").json()
    assert "Urlaub/u01.jpg" in [i["path_rel"] for i in koerper_anna["items"]]
    assert koerper_anna["meta"]["ungesehen"]["gesamt"] == 5
    assert koerper_anna["total"] == 5


def test_quersicht_orthogonal_zu_einzelalbum_listen(quersicht):
    """Quersicht-Zaehlung zahlt die gleichen Bilder wie die Albumsumme
    der Einzelalben (ohne '#root') — dieselbe ADR-0006-Filterregel."""
    client, db_pfad = quersicht.client, quersicht.db_pfad
    verbindung = sqlite3.connect(db_pfad)
    try:
        bid = image_id_von(verbindung, "Familie/f00.png")
    finally:
        verbindung.close()
    markiere_privat(db_pfad, bid, quersicht.uid_anna)

    quersicht.als("token-ben")
    quer_total = client.get("/api/images/all").json()["total"]
    familie = client.get("/api/albums/Familie/images").json()["total"]
    urlaub = client.get("/api/albums/Urlaub/images").json()["total"]
    assert quer_total == familie + urlaub == 4


# --------------------------------- Seam (4): 1000er-Deckel der Kandidaten


def test_quersicht_ungesehen_deckel_serverseitig_begrenzt(quersicht):
    """Mehr als 1000 ungegsehene Bilder: Meta dokumentiert den 1000er-
    Deckel, die Kandidatenmenge ist serverseitig auf die ersten 1000
    begrenzt (gekuerzt=True), 'gesamt' zaehlt ehrlich weiter. Sind alle
    gesehen, ist die Kandidatenmenge leer. Seen-Zustand gilt strikt pro
    Nutzer (Ben hat gesehen -> Anna sieht dieselben Bilder als ungegsehen)."""
    client, root, db_pfad = quersicht.client, quersicht.root, quersicht.db_pfad

    masse = root / "Masse"
    masse.mkdir()
    gesamt_extra = 1010
    for i in range(gesamt_extra):
        (masse / f"m{i:04d}.jpg").write_bytes(seed_jpg("Masse", f"m{i:04d}"))
    assert client.post("/api/admin/rescan").json()["added"] == gesamt_extra

    # Ben: nichts gesehen -> alle 1015 ungegsehen, Deckel greift
    quersicht.als("token-ben")
    koerper = client.get("/api/images/all").json()
    ungesehen = koerper["meta"]["ungesehen"]
    assert ungesehen["deckel"] == 1000
    assert ungesehen["gesamt"] == 5 + gesamt_extra == 1015
    assert len(ungesehen["kandidaten"]) == 1000
    assert ungesehen["gekuerzt"] is True
    # Kandidaten folgen der Quersicht-Sortierung (Familie < Masse < Urlaub);
    # Platz 1000 = Familie(2) + die ersten 998 Masse-Bilder:
    assert ungesehen["kandidaten"][0] == "Familie/f00.png"
    assert ungesehen["kandidaten"][2] == "Masse/m0000.jpg"
    assert ungesehen["kandidaten"][-1] == "Masse/m0997.jpg"

    # Ben sieht ALLES -> Kandidatenmenge leer, Deckel weiter dokumentiert
    verbindung = sqlite3.connect(db_pfad)
    try:
        ids = [zeile[0] for zeile in verbindung.execute(
            "SELECT id FROM images WHERE deleted_at IS NULL")]
        verbindung.executemany(
            "INSERT INTO image_views (user_id, image_id, viewed_at)"
            " VALUES (?, ?, ?)",
            [(2, bid, "2026-12-07T10:00:00+00:00") for bid in ids],
        )
        verbindung.commit()
    finally:
        verbindung.close()
    ben_gesehen = client.get("/api/images/all").json()["meta"]["ungesehen"]
    assert ben_gesehen["gesamt"] == 0
    assert ben_gesehen["kandidaten"] == []
    assert ben_gesehen["gekuerzt"] is False

    # Anna hat nichts gesehen: dieselben 1015 erscheinen ihr als ungegesehen
    quersicht.als("token-anna")
    anna_unterwegs = client.get("/api/images/all").json()["meta"]["ungesehen"]
    assert anna_unterwegs["gesamt"] == 1015
    assert len(anna_unterwegs["kandidaten"]) == 1000


def test_quersicht_meta_hinweis_erklärt_deckel(quersicht):
    """Das Meta-Feld erklärt die Deckel-Semantik in menschenlesbarem Deutsch."""
    hinweis = quersicht.client.get("/api/images/all").json()["meta"]["ungesehen"]["hinweis"]
    assert "ungesehen" in hinweis and "1000" in hinweis and "Kandidaten" in hinweis


# ------------------------------------------- Seam (5): Verbund-Index


def test_quersicht_index_album_path_rel_angelegt(quersicht):
    """ensure_schema (via Ingest gelaufen) hat den zusammengesetzten
    Index (album, path_rel) angelegt — LIKE-freies Paginieren ohne
    Album-Bound laeuft darueber als Indexbereichs-Scan."""
    conn = sqlite3.connect(quersicht.db_pfad)
    try:
        indizes = {zeile[1] for zeile in conn.execute("PRAGMA index_list('images')")}
        assert "idx_images_album_path_rel" in indizes
        spalten = [zeile[2] for zeile in
                   conn.execute("PRAGMA index_info('idx_images_album_path_rel')")]
        assert spalten == ["album", "path_rel"]

        # (Sanity) Der konkrete Quersicht-Plan greift auf den Index zu:
        plan = " ".join(
            zeile[3] for zeile in conn.execute(
                "EXPLAIN QUERY PLAN SELECT path_rel FROM images"
                " WHERE deleted_at IS NULL AND album != '#root'"
                " ORDER BY album, path_rel LIMIT 50 OFFSET 0")
        )
        assert "idx_images_album_path_rel" in plan
    finally:
        conn.close()


# ------------------------------------- Seam (6): Medienstamm weg -> 503


def test_quersicht_medienstamm_weg_503_mit_logzeile(quersicht, caplog):
    """Parität zum Einzelalbum: fehlt der Medienstamm, antwortet auch die
    Quersicht 503 (User-Entscheid 2026-12-07), mit ADMIN-findbarer Zeile."""
    client, root = quersicht.client, quersicht.root
    root.rename(root.parent / "_wartung_root")
    try:
        with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
            assert client.get("/api/images/all").status_code == 503
    finally:
        if (root.parent / "_wartung_root").is_dir():
            (root.parent / "_wartung_root").rename(root)
    assert "MEDINSTAMM_FEHLT" in caplog.text
    assert "alle_alben" in caplog.text  # Albumfeld trägt die Quersicht


# -------------------------------- Seam (7): page_size-Clamp (gemeinsam)

def test_clamp_page_size_shared_helper_obere_grenze():
    """Gemeinsamer Clamp-Helper fuer ALBE Listen-Endpoints (Album +
    Quersicht): nur OBERGRENZE kappen (Untergrenze >= 1 sichert die
    FastAPI-Query-Validation ge=1); Randwerte bleiben exakt erhalten."""
    from app.routes_catalog import PAGE_SIZE_MAX, clamp_page_size
    assert clamp_page_size(999) == 200
    assert clamp_page_size(PAGE_SIZE_MAX) == PAGE_SIZE_MAX
    assert clamp_page_size(PAGE_SIZE_MAX - 1) == PAGE_SIZE_MAX - 1
    assert clamp_page_size(50) == 50
    assert clamp_page_size(1) == 1
