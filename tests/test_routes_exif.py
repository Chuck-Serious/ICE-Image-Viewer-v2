"""API-Tests EXIF-Mutation (TB-7, ADR-0004): Rotation + Aufnahmedatum.

Nahtstellen laut Ticket (Routenlogik via TestClient + Temp-DB + gefuellter
Bildindex; gemockt werden AUSSCHLIESSLICH die exif_ops-Wrapper-Stellen
set_orientation / set_datetime_original / get_orientation, nie subprocess):

(3) rotate: gueltiger Cookie + Flag 'rotate' → 200 mit ok/cache_buster/
    new_orientation, korrektes Mapping der Richtung auf exiftool-Werte,
    images-mtime aktualisiert.
(4) rotate ohne Flag → 403; ohne Cookie → 401.
(5) capture-date ruft den Wrapper mit BEIDEN Tags (per aufgefangenem Aufruf,
    ADR-0004) und antwortet applied:'YYYY:MM:dd HH:MM:SS'.
(6) invalide ISO-Zeit → 422.
(7)/(8) Pfad nicht im Index bzw. mit '..' → 404 (Index-Lookup = Schutz).
(9) optional echter Live-Roundtrip (skip, wenn exiftool fehlt).

Zusaetzlich: exiftool-Fehler werden UI-sichtbar als 500 gemeldet (ADR-0004).
"""

import os
import shutil
import sqlite3
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import exif_ops
from app.catalog import ingest, ensure_schema
from app.config import Settings
from app.main import create_app
from app.media_scan import scan_images
from app.schema import FLAG_COLUMNS, init_database
from app.security import hash_token
from tests.catalog_testutil import make_jpg

#: Maschinen-Check (wie im Unit-Teil, Ticketvorgabe).
EXIFTOOL_DA = shutil.which("exiftool") is not None

echtes_exiftool = pytest.mark.skipif(
    not EXIFTOOL_DA,
    reason="exiftool nicht installiert – Live-Roundtrip geskippt (Skip-Pfad TB-7)",
)

GERAETE_TOKEN = "tb7-geraet-token-abcdef"


# ------------------------------------------------------------- Hilfsbau

@pytest.fixture()
def exif_umgebung(tmp_path):
    """App mit Temp-Bildstamm/-DB; Index ist mit echtem Scan gefuellt."""
    wurzelpfad = tmp_path / "images"
    (wurzelpfad / "Urlaub").mkdir(parents=True)
    make_jpg(wurzelpfad / "Urlaub", "a.jpg")
    make_jpg(wurzelpfad / "Urlaub", "b.jpg")

    settings = Settings(
        media_path=str(wurzelpfad),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    client = TestClient(create_app(settings=settings))
    with client:
        conn = sqlite3.connect(settings.db_path)
        try:
            init_database(conn)          # Portal-Tabellen (users/devices)
            ensure_schema(conn)          # images-Tabelle
            ingest(scan_images(str(wurzelpfad)), conn, root=str(wurzelpfad))
            conn.commit()
        finally:
            conn.close()
    client.cookies.set("device_token", GERAETE_TOKEN)
    yield SimpleNamespace(client=client, wurzel=wurzelpfad, db_pfad=settings.db_path)


def seed_nutzer(db_pfad: str, *, flags: dict) -> None:
    """Nutzer + Geraet direkt in die DB (sofort eingeloggtes Geraetetoken)."""
    conn = sqlite3.connect(db_pfad)
    try:
        spalten = ", ".join(FLAG_COLUMNS)
        platzhalter = ", ".join("?" * len(FLAG_COLUMNS))
        werte = [1 if flags.get(flag) else 0 for flag in FLAG_COLUMNS]
        moment = datetime.now().isoformat()
        cursor = conn.execute(
            f"INSERT INTO users (email, {spalten}, created_at)"
            f" VALUES (?, {platzhalter}, ?)",
            ("rotator@example.org", *werte, moment),
        )
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (cursor.lastrowid, hash_token(GERAETE_TOKEN), "Test-Geraet", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def patche_wrapper(monkeypatch, *, neue_orientierung="Rotate 90 CW"):
    """Fängt die Wrapper-Stellen ab; gibt Aufzeichnungslisten zurueck.

    Genau die im Ticket erlaubte Mock-Stelle: exif_ops.set_orientation /
    set_datetime_original / get_orientation – nichts anderes.
    """
    drehungen: list = []
    datierungen: list = []

    def fake_set_orientation(pfad, wert):
        drehungen.append((pfad, wert))

    def fake_set_datetime_original(pfad, dt):
        datierungen.append((pfad, dt))

    monkeypatch.setattr(exif_ops, "set_orientation", fake_set_orientation)
    monkeypatch.setattr(exif_ops, "set_datetime_original", fake_set_datetime_original)
    monkeypatch.setattr(
        exif_ops, "get_orientation", lambda pfad: neue_orientierung
    )
    return SimpleNamespace(drehungen=drehungen, datierungen=datierungen)


# ----------------------------------------------------------- (3) rotate 200

def test_rotate_mit_flag_antwortet_200_mit_cache_buster_und_neuer_orientation(
    exif_umgebung, monkeypatch
):
    """CW90: 200, ok/cache_buster/new_orientation, Wrapper korrekt gerufen."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    geschaut = patche_wrapper(monkeypatch)

    vorher = time.time()
    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
    )

    assert antwort.status_code == 200
    koerper = antwort.json()
    assert koerper["ok"] is True
    assert koerper["new_orientation"] == "Rotate 90 CW"
    assert isinstance(koerper["cache_buster"], int)
    assert koerper["cache_buster"] >= int(vorher)

    zielpfad = str(exif_umgebung.wurzel / "Urlaub" / "a.jpg")
    assert geschaut.drehungen == [(zielpfad, "Rotate 90 CW")]

    # images-mtime wurde auf den Datei-Stand gehoben (Mutation → Frische):
    conn = sqlite3.connect(exif_umgebung.db_pfad)
    try:
        (mtime_spalte,) = conn.execute(
            "SELECT mtime FROM images WHERE path_rel = 'Urlaub/a.jpg'"
        ).fetchone()
    finally:
        conn.close()
    assert mtime_spalte == pytest.approx(os.stat(zielpfad).st_mtime, abs=1e-6)


@pytest.mark.parametrize(
    ("richtung", "erwartet"),
    [
        ("cw90", "Rotate 90 CW"),
        ("cw180", "Rotate 180"),
        ("cw270", "Rotate 270 CW"),
        ("normal", "Horizontal (normal)"),
    ],
)
def test_rotate_mapping_deckt_alle_richtungen_ab(exif_umgebung, monkeypatch,
                                                 richtung, erwartet):
    """Alle vier Richtungen mappen ADR-0004-konform auf exiftool-Werte."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    geschaut = patche_wrapper(monkeypatch, neue_orientierung=erwartet)

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/b.jpg/rotate", json={"direction": richtung}
    )

    assert antwort.status_code == 200
    assert geschaut.drehungen[-1][1] == erwartet
    assert antwort.json()["new_orientation"] == erwartet


# ------------------------------------------------------------ (4) Rechte

def test_rotate_ohne_flag_liefert_403(exif_umgebung, monkeypatch):
    """Nutzer ohne 'rotate'-Flag → 403, Wrapper unangerührt."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"edit_capture_date": True})
    geschaut = patche_wrapper(monkeypatch)

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
    )

    assert antwort.status_code == 403
    assert geschaut.drehungen == []


def test_mutieren_ohne_cookie_liefert_401(exif_umgebung, monkeypatch):
    """Ohne Geraetetoken-Cookie → 401, bevor irgendetwas geprueft/written wird."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    geschaut = patche_wrapper(monkeypatch)
    exif_umgebung.client.cookies.clear()

    for url, koerper in (
        ("/api/images/Urlaub/a.jpg/rotate", {"direction": "cw90"}),
        ("/api/images/Urlaub/a.jpg/capture-date", {"datetime": "2024-01-01T10:00:00"}),
    ):
        assert exif_umgebung.client.post(url, json=koerper).status_code == 401
    assert geschaut.drehungen == [] and geschaut.datierungen == []


def test_rotate_mit_ungueltigem_cookie_liefert_401(exif_umgebung, monkeypatch):
    """Faelschbares Token → 401 (Cookie-Aufloesung wie TB-2)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    patche_wrapper(monkeypatch)
    exif_umgebung.client.cookies.set("device_token", "faelschung-" + GERAETE_TOKEN)
    assert exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
    ).status_code == 401


# ---------------------------------------------------- (5) capture-date 200

def test_capture_date_setzt_beide_tags_via_wrapper(exif_umgebung, monkeypatch):
    """200, applied im exiftool-Format, Wrapper bekommt naive datetime."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"edit_capture_date": True})
    geschaut = patche_wrapper(monkeypatch)

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/capture-date",
        json={"datetime": "2024-03-05T12:34:56"},
    )

    assert antwort.status_code == 200
    koerper = antwort.json()
    assert koerper["ok"] is True
    assert koerper["applied"] == "2024:03:05 12:34:56"
    assert isinstance(koerper["cache_buster"], int)

    zielpfad = str(exif_umgebung.wurzel / "Urlaub" / "a.jpg")
    assert geschaut.datierungen == [(zielpfad, datetime(2024, 3, 5, 12, 34, 56))]

    # Auch die Datums-Mutation frischt images.mtime auf:
    conn = sqlite3.connect(exif_umgebung.db_pfad)
    try:
        (mtime_spalte,) = conn.execute(
            "SELECT mtime FROM images WHERE path_rel = 'Urlaub/a.jpg'"
        ).fetchone()
    finally:
        conn.close()
    assert mtime_spalte == pytest.approx(os.stat(zielpfad).st_mtime, abs=1e-6)


# ---------------------------------------------------------- (6) ISO valide

def test_capture_date_invalide_iso_liefert_422(exif_umgebung, monkeypatch):
    """Quatsch-Zeit → 422; der Schreib-Wrapper wird nie angerufen."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"edit_capture_date": True})
    geschaut = patche_wrapper(monkeypatch)

    for falsch in ("05.03.2024 12:00", "gestern", ""):
        antwort = exif_umgebung.client.post(
            "/api/images/Urlaub/a.jpg/capture-date", json={"datetime": falsch}
        )
        assert antwort.status_code == 422, falsch
    assert geschaut.datierungen == []


# --------------------------------------------------- (7)/(8) Pfadschutz

def test_pfad_nicht_im_index_liefert_404(exif_umgebung, monkeypatch):
    """Nur im images-Index bekannte path_rel-Werte sind adressierbar."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    geschaut = patche_wrapper(monkeypatch)

    for fremd in ("Urlaub/fehlt.jpg", "Geheim/eskap.jpg"):
        antwort = exif_umgebung.client.post(
            f"/api/images/{fremd}/rotate", json={"direction": "cw90"}
        )
        assert antwort.status_code == 404, fremd
    assert geschaut.drehungen == []


def test_pfad_mit_traversierung_liefert_404(exif_umgebung, monkeypatch):
    """'..' im path_rel findet KEINEN Index-Treffer → 404 (Traversal-Schutz)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    geschaut = patche_wrapper(monkeypatch)

    externe_datei = exif_umgebung.wurzel.parent / "klau.jpg"
    externe_datei.write_bytes(b"\xff\xd8 Traversal-Opfer")

    for traversierend in ("%2e%2e/klau.jpg", "..%2Fklau.jpg"):
        antwort = exif_umgebung.client.post(
            f"/api/images/{traversierend}/rotate", json={"direction": "cw90"}
        )
        assert antwort.status_code == 404, traversierend
    assert geschaut.drehungen == []


# -------------------------------------------- exiftool-Fehler UI-sichtbar

def test_exiftool_fehler_wird_zu_500_gemeldet(exif_umgebung, monkeypatch):
    """RuntimeError aus dem Wrapper → 500 mit stderr-Auszug im Detail (ADR-0004)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})

    def explodiert(pfad, wert):
        raise RuntimeError("exiftool fehlgeschlagen: Permission denied")

    monkeypatch.setattr(exif_ops, "set_orientation", explodiert)

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw180"}
    )
    assert antwort.status_code == 500
    assert "Permission denied" in antwort.json()["detail"]


# ------------------------------------------------- (9) echter Live-Roundtrip

@echtes_exiftool
def test_live_roundtrip_rotate_endpoint(exif_umgebung):
    """Ohne Mocks: echte JPEG-Datei dreht echt, Wrapper schreibt in die Datei."""
    pytest.importorskip("PIL", reason="Pillow fehlt – Live-Mini-JPEG nicht erzeugbar")
    from PIL import Image

    bild = exif_umgebung.wurzel / "Urlaub" / "echt.jpg"
    Image.new("RGB", (12, 12), (0, 90, 255)).save(bild)

    conn = sqlite3.connect(exif_umgebung.db_pfad)
    try:
        conn.execute(
            "INSERT INTO images (path_rel, album, mtime, scanned_at)"
            " VALUES ('Urlaub/echt.jpg', 'Urlaub', ?, ?)",
            (bild.stat().st_mtime, datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()

    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/echt.jpg/rotate", json={"direction": "cw270"}
    )
    assert antwort.status_code == 200
    assert antwort.json()["new_orientation"] == "Rotate 270 CW"
    assert exif_ops.get_orientation(str(bild)) == "Rotate 270 CW"

    zurueck = exif_umgebung.client.post(
        "/api/images/Urlaub/echt.jpg/rotate", json={"direction": "normal"}
    )
    assert zurueck.status_code == 200
    assert exif_ops.get_orientation(str(bild)) == "Horizontal (normal)"
