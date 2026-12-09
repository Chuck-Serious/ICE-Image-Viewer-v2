"""Ticket #40, Teil 2: Zwilling-Anzeige, Download-Endpoint, Share-Logik (Welle 6b).

Zwei Nahtgruppen an EINEM Nagelort (wie TB-23d/test_slideshow_logik-Hausstil):

A) ANZEIGE mappt auf den JPG-Zwilling: Bei has_jpg_zwilling=1 serviert
   GET /api/images/<pfad> die JPG-ZwillingsBYTES (Filmstreifen und
   Großansicht ziehen dieselbe URL — das FE bleibt unangetastet), das
   Original-HEIC bleibt Datei-Source-of-Truth (DB- und Plattenseite
   unangetastet; Download-Träger ist der B-Pfad).
B) DOWNLOAD: GET /api/images/<pfad>/download hinter guards.require_download
   (401 ohne Token, 403 rollfremd, Admin-Bypass) streamt die GEWÄHLTE
   Variante (variante=jpg|heic; ohne Zwilling die einzige Datei) als
   Attachment mit korrektem Dateinamen — über DENSELben FileResponse-
   Mechanismus wie der Medien-Serve (Content-Length + Range-Verhalten
   geerbt, KEIN zweiter Streaming-Mechanismus).

Strategie wie test_flags_guards/test_catalog_api: echter FastAPI-Server
via TestClient, echte Temp-Dirs/Temp-SQLite, Marker-Bytes (der Index und
beide Endpunkte lesen nur Extension + Stat, keine Pixel).
"""

from types import SimpleNamespace
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.catalog import ensure_schema
from app.config import Settings
from app.main import create_app
from app.security import hash_token
from tests.catalog_testutil import JPG_BYTES, make_png

#: Marker-Bytes: HEIC-Boxkopf (ftyp) reicht — Serve/Download führen nur
#: Dateisystem-/Byte-Vergleiche, keine Dekodierung.
HEIC_A_BYTES = b"\x00\x00\x00\x18ftypheic" + b"a" * 40
HEIC_B_BYTES = b"\x00\x00\x00\x18ftypheic" + b"b" * 40
#: Zwillings-JPG bewusst ANDERS als catalog_testutil.JPG_BYTES, damit der
#: Bytevergleich beweist, dass tatsächlich die ZWILLINGSDATEI serviert wird.
ZWILLING_JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"z" * 48

TOKEN_CHEF = "test-token-admin-nutzer"
TOKEN_LIESCHEN = "test-token-normaler-nutzer"
TOKEN_KARL = "test-token-flagloser-nutzer"


def seed_benutzer(db_pfad: Path) -> dict[str, int]:
    """Chef (Admin, Bypass), Lieschen (download=1), Karl (download=0)."""
    jetzt = "2026-12-09T12:00:00+00:00"
    flag_spalten = (
        "download", "upload", "rotate", "mark_private",
        "edit_description", "edit_capture_date",
    )
    conn = sqlite3.connect(str(db_pfad))
    try:
        ids = {}
        platzhalter = ",".join("?" * len(flag_spalten))
        for email, flags, admin in (
            ("chef@example.org", {f: False for f in flag_spalten}, 1),
            ("lieschen@example.org", {"download": True}, 0),
            ("karl@example.org", {}, 0),
        ):
            spaltenwerte = [int(bool(flags.get(f))) for f in flag_spalten]
            cur = conn.execute(
                f"INSERT INTO users (email, {','.join(flag_spalten)},"
                f" is_admin, created_at) VALUES (?, {platzhalter}, ?, ?)",
                (email, *spaltenwerte, admin, jetzt),
            )
            ids[email] = cur.lastrowid
        for user_id, token in (
            (ids["chef@example.org"], TOKEN_CHEF),
            (ids["lieschen@example.org"], TOKEN_LIESCHEN),
            (ids["karl@example.org"], TOKEN_KARL),
        ):
            conn.execute(
                "INSERT INTO devices (user_id, token_hash, label,"
                " created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, hash_token(token), f"Gerät {user_id}", jetzt, jetzt),
            )
        conn.commit()
    finally:
        conn.close()
    return ids


def seed_bilder(db_pfad: Path, ids: dict[str, int]) -> None:
    """Index: Paar (Flag=1), HEIC ohne Zwilling, PNG — plus ein Privatmark."""
    conn = sqlite3.connect(str(db_pfad))
    try:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO images (path_rel, album, mtime, scanned_at,"
            " has_jpg_zwilling) VALUES (?, ?, ?, ?, ?)",
            ("Urlaub/IMG_0001.heic", "Urlaub", 0.0, "2026-12-09T12:00:00", 1),
        )
        for pfad in ("Urlaub/IMG_0002.heic", "Familie/bild.png"):
            conn.execute(
                "INSERT INTO images (path_rel, album, mtime, scanned_at)"
                " VALUES (?, ?, ?, ?)",
                (pfad, pfad.split("/")[0], 0.0, "2026-12-09T12:00:00"),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def ui(tmp_path):
    """Client + Requisiten: Medienstamm mit Paar/Singletons, Seed-Users."""
    root = tmp_path / "images"
    (root / "Urlaub").mkdir(parents=True)
    (root / "Urlaub" / "IMG_0001.heic").write_bytes(HEIC_A_BYTES)
    (root / "Urlaub" / "IMG_0001.jpg").write_bytes(ZWILLING_JPG_BYTES)
    (root / "Urlaub" / "IMG_0002.heic").write_bytes(HEIC_B_BYTES)
    make_png(root / "Familie", "bild.png")

    db_pfad = tmp_path / "viewer.sqlite3"
    settings = Settings(
        media_path=str(root),
        db_path=str(db_pfad),
        admin_token="test-admin-token",
        cookie_secure=False,
    )
    client = TestClient(create_app(settings=settings))
    with client:
        ids = seed_benutzer(db_pfad)
        seed_bilder(db_pfad, ids)
    yield SimpleNamespace(
        client=client, root=root, db_pfad=db_pfad, ids=ids,
    )


def _als(ui, token: str | None) -> None:
    """Cookie-Spur setzen (None = anonym wegwerfen)."""
    ui.client.cookies.clear()
    if token is not None:
        ui.client.cookies.set("device_token", token)


# ══════════════════════════════════ A) Anzeige mappt auf den Zwilling ════


def test_anzeige_mit_zwilling_serviert_jpg_bytes(ui):
    """has_jpg_zwilling=1 → GET /api/images serviert die ZWILLINGSDATEI
    (bytegleich, image/jpeg): Filmstreifen + Großansicht nutzen dieselbe
    URL, das FE braucht keine Änderung."""
    resp = ui.client.get("/api/images/Urlaub/IMG_0001.heic")
    assert resp.status_code == 200
    assert resp.content == ZWILLING_JPG_BYTES
    assert resp.headers["content-type"].startswith("image/jpeg")


def test_anzeige_ohne_zwilling_serviert_original(ui):
    """Flag=0 → unverändert das Original (HEIC, octet-stream)."""
    resp = ui.client.get("/api/images/Urlaub/IMG_0002.heic")
    assert resp.status_code == 200
    assert resp.content == HEIC_B_BYTES
    assert resp.headers["content-type"].startswith("application/octet-stream")


def test_anzeige_flag_ohne_zwillingsdatei_rueckfall_original(ui):
    """Flag=1, aber Zwillingsdatei von der Platte geweht → ehrlicher
    Rückfall auf das Original statt 500/Stille (Platte = Wahrheit)."""
    (ui.root / "Urlaub" / "IMG_0001.jpg").unlink()
    resp = ui.client.get("/api/images/Urlaub/IMG_0001.heic")
    assert resp.status_code == 200
    assert resp.content == HEIC_A_BYTES


def test_anzeige_findet_zwilling_case_insensitive(ui):
    """Registrierungsvertrag (case-insensitive Basisnamen) gilt auch beim
    Serve: 'alt_0004.HEIC' → 'ALT_0004.JPG' wird als Zwilling erkannt."""
    (ui.root / "Scans").mkdir()
    (ui.root / "Scans" / "alt_0004.heic").write_bytes(HEIC_A_BYTES)
    (ui.root / "Scans" / "ALT_0004.JPG").write_bytes(ZWILLING_JPG_BYTES)
    conn = sqlite3.connect(str(ui.db_pfad))
    try:
        conn.execute(
            "INSERT INTO images (path_rel, album, mtime, scanned_at,"
            " has_jpg_zwilling) VALUES ('Scans/alt_0004.heic', 'Scans',"
            " 0.0, '2026-12-09T12:00:00', 1)"
        )
        conn.commit()
    finally:
        conn.close()
    resp = ui.client.get("/api/images/Scans/alt_0004.heic")
    assert resp.status_code == 200
    assert resp.content == ZWILLING_JPG_BYTES


def test_listen_liefert_has_jpg_zwilling_am_item(ui):
    """Albumliste (und Quersicht) tragen den Flag am Item — Entscheidungs-
    grundlage des FE-Varianten-Dialogs ('JPG oder HEIC?')."""
    items = ui.client.get("/api/albums/Urlaub/images").json()["items"]
    flags = {i["path_rel"]: i["has_jpg_zwilling"] for i in items}
    assert flags == {"Urlaub/IMG_0001.heic": 1, "Urlaub/IMG_0002.heic": 0}

    quer = ui.client.get("/api/images/all").json()["items"]
    quer_flags = {i["path_rel"]: i["has_jpg_zwilling"] for i in quer}
    assert quer_flags["Urlaub/IMG_0001.heic"] == 1
    assert quer_flags["Familie/bild.png"] == 0


# ════════════════════════════════════════ B) Download-Endpoint/Guards ════


def test_download_ohne_token_401(ui):
    """Erste Guard-Lage: ohne gültigen Gerätetoken → 401 (nicht 403)."""
    _als(ui, None)
    resp = ui.client.get("/api/images/Urlaub/IMG_0001.jpg/download")
    assert resp.status_code == 401


def test_download_ungueltiger_token_401(ui):
    _als(ui, "fasel-" + TOKEN_LIESCHEN)
    assert ui.client.get(
        "/api/images/Urlaub/IMG_0001.jpg/download").status_code == 401


def test_download_rollfremd_403(ui):
    """download-Flag = 0 → 403 mit deutschem Detail (ADR-0003-Form)."""
    _als(ui, TOKEN_KARL)
    resp = ui.client.get("/api/images/Familie/bild.png/download")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Keine Berechtigung: download"


def test_download_admin_bypass(ui):
    """Admin ohne download-Spalte kommt durch (ADR-0003-Bypass)."""
    _als(ui, TOKEN_CHEF)
    assert ui.client.get(
        "/api/images/Familie/bild.png/download").status_code == 200


def test_download_jpg_variante_streams_zwilling_als_attachment(ui):
    """variante=jpg: die ZWILLINGSDATEI, Content-Disposition attachment
    mit deren Dateinamen, Bytes bytegleich."""
    _als(ui, TOKEN_LIESCHEN)
    resp = ui.client.get("/api/images/Urlaub/IMG_0001.heic/download"
                         "?variante=jpg")
    assert resp.status_code == 200
    assert resp.content == ZWILLING_JPG_BYTES
    assert resp.headers["content-type"].startswith("image/jpeg")
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert "IMG_0001.jpg" in disposition


def test_download_heic_variante_streamt_original(ui):
    """variante=heic: das ORIGINAL-HEIC (Source-of-Truth) als Attachment —
    der AC 'Original-HEIC via Download-Pfad erreichbar'."""
    _als(ui, TOKEN_LIESCHEN)
    resp = ui.client.get("/api/images/Urlaub/IMG_0001.heic/download"
                         "?variante=heic")
    assert resp.status_code == 200
    assert resp.content == HEIC_A_BYTES
    disposition = resp.headers["content-disposition"]
    assert "IMG_0001.heic" in disposition
    # Echtes MIME für iOS-Web-Share (octet-stream würde navigator.share
    # jederzeit ablehnen); die ANZEIGE serviert weiter octet-stream.
    assert resp.headers["content-type"].startswith("image/heic")


def test_download_ohne_variante_liefert_die_einzige_datei(ui):
    """Ohne Zwilling gibt es keine Wahl: jede Variantenadresse (oder keine)
    streamt DIE eine Datei — der Dialog taucht im FE dann gar nicht erst auf
    (varianteFuer: dialog=false); der Endpunkt sei ehrlich tolerant."""
    _als(ui, TOKEN_LIESCHEN)
    png = ui.client.get("/api/images/Familie/bild.png/download")
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert "bild.png" in png.headers["content-disposition"]

    png_mit_wunsch = ui.client.get(
        "/api/images/Familie/bild.png/download?variante=jpg")
    assert png_mit_wunsch.status_code == 200
    assert png_mit_wunsch.content == png.content

    heic = ui.client.get("/api/images/Urlaub/IMG_0002.heic/download")
    assert heic.status_code == 200
    assert heic.content == HEIC_B_BYTES


def test_download_unbekannte_variante_422(ui):
    """Freie Strings lehnt die Query-Validation sauber mit 422 ab
    (AnsichtsFilter-Muster, TB-28-Konvention)."""
    _als(ui, TOKEN_LIESCHEN)
    resp = ui.client.get(
        "/api/images/Urlaub/IMG_0001.heic/download?variante=tiff")
    assert resp.status_code == 422


def test_download_nicht_im_index_404(ui):
    """Unbekannter/unsicherer Pfad → 404 (Existenz nicht ratbar)."""
    _als(ui, TOKEN_LIESCHEN)
    assert ui.client.get(
        "/api/images/Urlaub/fehlt.jpg/download").status_code == 404
    assert ui.client.get(
        "/api/images/../geheim.jpg/download").status_code == 404


def test_download_privates_bild_404_fuer_fremde(ui):
    """Sichtbarkeit bleibt vorgeloggt: Privatmark des Chef → Lieschen (mit
    download-Flag!) erhält 404, nicht die Bytes (ADR-0006-Form wie Serve)."""
    conn = sqlite3.connect(str(ui.db_pfad))
    try:
        bild_id, chef_id = conn.execute(
            "SELECT i.id, (SELECT id FROM users WHERE email ="
            " 'chef@example.org') FROM images i WHERE path_rel ="
            " 'Urlaub/IMG_0001.heic'"
        ).fetchone()
        conn.execute(
            "INSERT INTO private_marks (image_id, marked_by, marked_at)"
            " VALUES (?, ?, '2026-12-09T12:00:00+00:00')",
            (bild_id, chef_id),
        )
        conn.commit()
    finally:
        conn.close()
    _als(ui, TOKEN_LIESCHEN)
    assert ui.client.get(
        "/api/images/Urlaub/IMG_0001.heic/download").status_code == 404
    # Der Markierer selbst (Chef = Admin-Bypass, ohnehin alles sichtbar):
    _als(ui, TOKEN_CHEF)
    assert ui.client.get(
        "/api/images/Urlaub/IMG_0001.heic/download").status_code == 200


def test_download_content_length_und_range_wie_medien_serve(ui):
    """Derselbe FileResponse-Mechanismus: Content-Length exakt, Range-
    Anforderungen mit 206 + Content-Range beantwortet — kein zweiter
    Streaming-Mechanismus neben dem Medien-Serve."""
    _als(ui, TOKEN_LIESCHEN)
    voll = ui.client.get("/api/images/Urlaub/IMG_0001.heic/download"
                         "?variante=jpg")
    assert voll.headers["content-length"] == str(len(ZWILLING_JPG_BYTES))

    teil = ui.client.get(
        "/api/images/Urlaub/IMG_0001.heic/download?variante=jpg",
        headers={"Range": "bytes=0-3"},
    )
    assert teil.status_code == 206
    assert teil.content == ZWILLING_JPG_BYTES[:4]
    assert teil.headers["content-range"].startswith("bytes 0-3/")
