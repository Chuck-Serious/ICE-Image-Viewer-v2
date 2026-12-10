"""API-Tests Gesehen/Favorit pro Benutzer (TB-6, ADR-0006, SPEC 5).

Abgedeckte Nahtstellen (Seams) des Tickets:
(1) seen-POST UPSERT: zweiter POST aktualisiert viewed_at, keine Duplikatzeile
(2) ohne Token → 401
(3) Favorite-Toggle: einmal ON, zweimal OFF
(4) State-Endpunkt liefert korrekte booleans pro Nutzer
(5) Nutzer-Trennung: A-seen erscheint nicht in B-state
(6) unbekannter Pfad → 404
(7) Bulk-Limit 500 → 422

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs und
echte Temp-SQLite (Konstruktor-Injektion wie TB-2-Tests); kein Mocking.
"""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import hash_token


SEEN_PFAD = "Urlaub/u00.jpg"
ANDERER_PFAD = "Urlaub/u01.jpg"


def baue_app(verzeichnis):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    settings = Settings(
        media_path=str(verzeichnis / "images"),
        db_path=str(verzeichnis / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def views(tmp_path):
    """Client mit gescanntem Bildindex, DB-Pfad und zwei eingeloggten Nutzern."""
    bilder = tmp_path / "images" / "Urlaub"
    bilder.mkdir(parents=True)
    for name in ("u00.jpg", "u01.jpg", "u02.jpg"):
        (bilder / name).write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 32)

    client = baue_app(tmp_path)
    with client:
        assert client.post("/api/admin/rescan").status_code == 200
        seed_nutzer(tmp_path / "viewer.sqlite3", "anna@example.org", "token-anna")
        seed_nutzer(tmp_path / "viewer.sqlite3", "ben@example.org", "token-ben")

        angemeldet = SimpleNamespace(client=client, db_pfad=tmp_path / "viewer.sqlite3")
        def als(nutzer: str) -> None:
            client.cookies.set("device_token", f"token-{nutzer}")
        angemeldet.als = als
        yield angemeldet


def seed_nutzer(db_pfad, email: str, token: str) -> None:
    """Legt Benutzer + Gerät direkt in der DB an (Cookie-Wert = Klartext-Token)."""
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-06T10:00:00+00:00"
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
    finally:
        conn.close()


def sehe_zeilen(db_pfad):
    """Alle image_views-Zeilen als Tupel (user_id, image_id, viewed_at)."""
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT user_id, image_id, viewed_at FROM image_views ORDER BY user_id"
        ).fetchall()
    finally:
        conn.close()


def favorit_zeilen(db_pfad):
    """Alle favorites-Zeilen als Tupel (user_id, image_id)."""
    conn = sqlite3.connect(db_pfad)
    try:
        return conn.execute(
            "SELECT user_id, image_id FROM favorites ORDER BY user_id"
        ).fetchall()
    finally:
        conn.close()


# ------------------------------- Seam 1: seen-POST UPSERT


def test_seen_post_legt_zeile_an_und_upsertet_bei_wiederholung(views):
    """Zweiter seen-POST aktualisiert viewed_at, es bleibt eine einzige Zeile (Seam 1)."""
    views.als("anna")
    assert views.client.post(f"/api/images/{SEEN_PFAD}/seen").status_code == 200

    zeilen = sehe_zeilen(views.db_pfad)
    assert len(zeilen) == 1
    erster_zeitpunkt = zeilen[0][2]

    zweiter = views.client.post(f"/api/images/{SEEN_PFAD}/seen")
    assert zweiter.status_code == 200
    zeilen = sehe_zeilen(views.db_pfad)
    assert len(zeilen) == 1  # UPSERT, keine Duplikatzeile
    assert zeilen[0][2] > erster_zeitpunkt  # neuer Zeitpunkt geschrieben


# ------------------------------- Seam 2: 401 ohne Token


def test_seen_und_favorite_ohne_token_liefert_401(views):
    """POST seen/favorite ohne gültiges Gerätetoken → 401 (Seam 2)."""
    for ziel in ("/seen", "/favorite"):
        resp = views.client.post(f"/api/images/{SEEN_PFAD}{ziel}")
        assert resp.status_code == 401, ziel
    assert sehe_zeilen(views.db_pfad) == []
    assert favorit_zeilen(views.db_pfad) == []


def test_seen_mit_ungueltigem_token_liefert_401(views):
    """Auch ein erfundenes Token wird über den Hash-Vergleich abgewiesen (Seam 2)."""
    views.client.cookies.set("device_token", "faselsuperkalifragilistisch")
    assert views.client.post(f"/api/images/{SEEN_PFAD}/seen").status_code == 401


# ------------------------------- Seam 3: Favorite-Toggle


def test_favorite_toggle_once_on_twice_off(views):
    """Erster POST → favorited true, zweiter → false, genau eine Zeile (Seam 3)."""
    views.als("anna")
    erstens = views.client.post(f"/api/images/{SEEN_PFAD}/favorite")
    assert erstens.status_code == 200
    assert erstens.json() == {"favorited": True}
    assert len(favorit_zeilen(views.db_pfad)) == 1

    zweitens = views.client.post(f"/api/images/{SEEN_PFAD}/favorite")
    assert zweitens.status_code == 200
    assert zweitens.json() == {"favorited": False}
    assert favorit_zeilen(views.db_pfad) == []

    drittens = views.client.post(f"/api/images/{SEEN_PFAD}/favorite")
    assert drittens.json() == {"favorited": True}


# ------------------------------- Seam 4: State-Endpunkt


def test_state_liefert_korrekte_booleans_pro_nutzer(views):
    """GET /api/views/state: seen/favorited/viewed_at exakt pro Nutzer (Seam 4)."""
    views.als("anna")
    views.client.post(f"/api/images/{SEEN_PFAD}/seen")
    views.client.post(f"/api/images/{ANDERER_PFAD}/favorite")

    zustand = views.client.get(
        "/api/views/state",
        params={"paths": f"{SEEN_PFAD},{ANDERER_PFAD},Urlaub/u02.jpg"},
    )
    assert zustand.status_code == 200
    koerper = zustand.json()
    assert koerper[SEEN_PFAD]["seen"] is True
    assert koerper[SEEN_PFAD]["favorited"] is False
    assert koerper[SEEN_PFAD]["viewed_at"]
    assert koerper[ANDERER_PFAD]["seen"] is False
    assert koerper[ANDERER_PFAD]["favorited"] is True
    assert koerper[ANDERER_PFAD]["viewed_at"] is None

    # Unberührtes Bild: alles Default-Werte.
    assert koerper["Urlaub/u02.jpg"] == {
        "seen": False,
        "favorited": False,
        "privat": False,
        "viewed_at": None,
        "privat_von": None,
    }


def test_state_via_post_bulk(views):
    """POST /api/views/state mit JSON-Body liefern dasselbe Mapping (FE-Later)."""
    views.als("anna")
    views.client.post(f"/api/images/{SEEN_PFAD}/seen")

    resp = views.client.post(
        "/api/views/state", json={"paths": [SEEN_PFAD, ANDERER_PFAD]}
    )
    assert resp.status_code == 200
    assert resp.json()[SEEN_PFAD]["seen"] is True
    assert resp.json()[ANDERER_PFAD]["seen"] is False


# ------------------------------- Seam 5: Nutzer-Trennung


def test_nutzertrennung_annas_seen_taucht_nicht_in_bens_state_auf(views):
    """A-seen erscheint nicht im State von B (ADR-0006: strikt pro Benutzer)."""
    views.als("anna")
    views.client.post(f"/api/images/{SEEN_PFAD}/seen")
    views.client.post(f"/api/images/{SEEN_PFAD}/favorite")

    views.als("ben")
    zustand = views.client.get("/api/views/state", params={"paths": SEEN_PFAD})
    assert zustand.json()[SEEN_PFAD] == {
        "seen": False,
        "favorited": False,
        "privat": False,
        "viewed_at": None,
        "privat_von": None,
    }

    # Und Bens eigener seen-POST erzeugt eine getrennte Zeile.
    views.client.post(f"/api/images/{SEEN_PFAD}/seen")
    zeilen = sehe_zeilen(views.db_pfad)
    assert len(zeilen) == 2
    assert len({(u, i) for u, i, _ in zeilen}) == 2  # unterschiedliche (user,image)


# ------------------------------- Seam 6: unbekannter Pfad


def test_seen_und_favorite_unbekannter_pfad_liefert_404(views):
    """Pfad nicht im aktiven Index → 404, keine Zustandszeile entsteht (Seam 6)."""
    views.als("anna")
    for ziel in ("/seen", "/favorite"):
        resp = views.client.post(f"/api/images/Urlaub/fehlt.jpg{ziel}")
        assert resp.status_code == 404, ziel
    assert sehe_zeilen(views.db_pfad) == []
    assert favorit_zeilen(views.db_pfad) == []


def test_seen_bei_soft_deleted_bild_liefert_404(views):
    """Weich gelöschtes Bild gilt nicht mehr als 'anzeigbar' → 404."""
    views.als("anna")
    pfad = views.db_pfad.parent
    (pfad / "images" / "Urlaub" / "u02.jpg").unlink()
    assert views.client.post("/api/admin/rescan").status_code == 200
    assert views.client.post("/api/images/Urlaub/u02.jpg/seen").status_code == 404


# ------------------------------- Seam 7: Bulk-Limit


def test_state_bulk_limit_500_paths(views):
    """Mehr als 500 Pfade im Bulk → 422; genau 500 → 200 (Seam 7)."""
    views.als("anna")
    viele = [f"Urlaub/p{i:03d}.jpg" for i in range(500)]
    ok = views.client.post("/api/views/state", json={"paths": viele})
    assert ok.status_code == 200
    assert len(ok.json()) == 500
    assert ok.json()[SEEN_PFAD.replace("u00", "p000")] == {
        "seen": False,
        "favorited": False,
        "privat": False,
        "viewed_at": None,
        "privat_von": None,
    }  # nicht im Index → neutrale Defaults, kein 404 im Bulk

    zu_viele = [f"Urlaub/p{i:03d}.jpg" for i in range(501)]
    zu_gross = views.client.post("/api/views/state", json={"paths": zu_viele})
    assert zu_gross.status_code == 422


def test_state_get_ueber_query_limiter_auch_500(views):
    """Auch die GET-Variante (Komma-Liste) kappt bei 500 → 422."""
    views.als("anna")
    komma = ",".join(f"Urlaub/p{i:03d}.jpg" for i in range(500))
    assert views.client.get("/api/views/state", params={"paths": komma}).status_code == 200
    zu_lang = ",".join(f"Urlaub/p{i:03d}.jpg" for i in range(501))
    assert views.client.get("/api/views/state", params={"paths": zu_lang}).status_code == 422


def test_privat_bulk_wahrheitsgetreu_fuer_admin_und_marker(views):
    """Regression (Admin-Bulk-Bug): 'privat' meldet den TATSÄCHlichen
    Markierungszustand — für Admin UND Markierer. Ein Admin bekommt für
    UNBELEGTE Bilder False (nicht pauschal True); Rollfremde bekommen
    uneingeschränkt False (ADR-0006-Ratbarkeit)."""
    db = views.db_pfad
    seed_nutzer(db, "carla@example.org", "token-carla")
    # Carla wird Admin; Anna erhält das Markierer-Flag:
    for sql in (
        "UPDATE users SET is_admin = 1 WHERE email = 'carla@example.org'",
        "UPDATE users SET mark_private = 1 WHERE email = 'anna@example.org'",
    ):
        c = sqlite3.connect(db); c.execute(sql); c.commit(); c.close()

    # Anna markiert u00 als privat (Marker-Weg, Flag-berechtigt):
    views.als("anna")
    assert views.client.post(f"/api/images/{SEEN_PFAD}/private").status_code == 200

    views.als("anna")
    anna = views.client.get("/api/views/state",
                            params={"paths": f"{SEEN_PFAD},{ANDERER_PFAD}"}).json()
    assert anna[SEEN_PFAD]["privat"] is True   # eigene Markierung → wahr
    assert anna[ANDERER_PFAD]["privat"] is False

    views.als("carla")
    carla = views.client.get("/api/views/state",
                             params={"paths": f"{SEEN_PFAD},{ANDERER_PFAD}"}).json()
    assert carla[SEEN_PFAD]["privat"] is True    # Admin sieht die Wahrheit
    assert carla[ANDERER_PFAD]["privat"] is False, (
        "Admin-Bulk-Lüge: unbelegtes Bild darf NICHT privat=True melden"
    )

    views.als("ben")
    ben = views.client.get("/api/views/state",
                           params={"paths": f"{SEEN_PFAD},{ANDERER_PFAD}"}).json()
    assert ben[SEEN_PFAD]["privat"] is False   # rollfremd: nie aufschlussreich
    assert ben[ANDERER_PFAD]["privat"] is False
