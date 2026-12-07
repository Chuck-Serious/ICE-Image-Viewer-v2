"""Logo-Verwaltung im Admin-Panel (TB-19g, Issue #25).

Abgedeckte Nahtstellen (Seams):

(A) Stamm-Resolution: MEDIA_PATH-Zugriff NUR über den Helfer in
    app.medienstamm (medien_root) — keine wilde Pfadverkettung in den
    Routen; fehlender Stamm → None (Routen antworten 503, Medienstamm-
    Konvention wie im Serve/Scan-Pfad).
(B) Magic-Byte-Verifikation: png/jpg/webp werden am INHALT erkannt,
    niemals an der Extension; alles andere (auch '.png'-benamste
    Textdateien) wird abgewiesen/ausgeblendet.
(C) Pool-Listing: Bilddateien DIREKT im MEDIA_PATH-Root (#root-Pool),
    Unterordner und Nicht-Bilder tauchen nicht auf; Name/Größe/Datum.
(D) Upload-Endpoint POST /api/admin/logos (multipart): Happy-Path mit
    serverseitiger Dateinamen-Normalisierung (safe charset +
    Kollisions-Suffix), Größen-limit ≤ 5 MB (413), Magic-Byte-Gate (415),
    Guards (401 ohne Session, 403 Nicht-Admin, Issue-AC).
(E) Delete-Endpoint DELETE /api/admin/logos/{name}: ECHTES Löschen
    (Trash-frei, tmpdir-Nachweis); inotify (ADR-0012) zieht die
    Änderung selbst in die App-Logik — KEIN Rescan-Aufruf hier.

Strategie: echter FastAPI-Server via TestClient, echte Temp-SQLite +
Temp-Mediastamm, echte Gerätetoken-Cookies (Muster test_betriebsbereich);
der Pool-Core wird in den Unit-Teilen ohne Client direkt geprüft.
"""

import base64
import pathlib
import re
import sqlite3
import tempfile

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import COOKIE_NAME, hash_token


# ───────────── Bilddaten-Fixtures (nur Magics nötig, keine Decoder) ─────────

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

def png_bytes(extra: bytes = b"\x00\x00\x00\rIHDRprobe") -> bytes:
    return PNG_MAGIC + extra


JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 10
WEBP_BYTES = b"RIFF" + (12 + 4).to_bytes(4, "little") + b"WEBP" + b"VP8 "

#: BLANK-Fallback des Selectors (1×1 transparent, hexkodiert in logo_pool)
BLANK_ERWARTET = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


# ─────────────────────── Client-/Session-Infrastruktur ──────────────────────

@pytest.fixture()
def client_factory():
    """App-Bauer mit injizierten Test-Settings (isolierter Stamm + DB)."""
    def baue(medienstamm_existiert: bool = True):
        wurzel = pathlib.Path(tempfile.mkdtemp())
        medien = wurzel / "images"
        if medienstamm_existiert:
            medien.mkdir(parents=True)
        settings = Settings(
            media_path=str(medien),
            db_path=str(wurzel / "viewer.sqlite3"),
            admin_token="test-admin-token",
            cookie_secure=False,
        )
        kunde = TestClient(create_app(settings=settings))
        # Schema anlegen (sync statt Lifespan-Kontext — Watcher-Threads
        # brauchen wir in dieser Suite nicht):
        from app.db import open_database
        from app.schema import init_database
        verbindung = open_database(str(wurzel / "viewer.sqlite3"))
        try:
            init_database(verbindung)
        finally:
            verbindung.close()
        return kunde, medien

    yield baue


def seed_nutzer(db_pfad, email: str, *, is_admin: bool = False) -> int:
    conn = sqlite3.connect(db_pfad)
    try:
        flags = {"download": 0, "upload": 0, "rotate": 0, "mark_private": 0,
                 "edit_description": 0, "edit_capture_date": 0}
        namen = ", ".join(["email", *flags.keys(), "is_admin", "created_at"])
        platzhalter = ", ".join(["?"] * (len(flags) + 3))
        cur = conn.execute(
            f"INSERT INTO users ({namen}) VALUES ({platzhalter})",
            [email, *flags.values(), int(is_admin),
             "2026-12-07T10:00:00+00:00"],
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def geraet_anlegen(db_pfad, user_id: int, token: str):
    conn = sqlite3.connect(db_pfad)
    try:
        moment = "2026-12-07T10:00:00+00:00"
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at,"
            " last_seen_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def als_angemeldet(client: TestClient, email: str, *, is_admin: bool,
                   token: str):
    uid = seed_nutzer(client.app.state.settings.db_path, email,
                      is_admin=is_admin)
    geraet_anlegen(client.app.state.settings.db_path, uid, token)
    client.cookies.set(COOKIE_NAME, token)


# ───────���───────── Seam (A): Stamm-Resolution über medienstamm ──────────────


def test_medien_root_liefert_pfad_bei_stamm_und_none_ohne(tmp_path):
    """Neuer Helfer app.medienstamm.medien_root: Path nur bei echtem
    Verzeichnis, sonst None — DIE Resolution-Stelle für MEDIA_PATH-
    Zugriffe der Logo-Verwaltung (keine Pfadverkettung in den Routen)."""
    from app.medienstamm import medien_root

    stamm = tmp_path / "bilder"
    assert medien_root(str(stamm)) is None  # existiert nicht
    stamm.mkdir()
    geloest = medien_root(str(stamm))
    assert geloest == stamm
    assert geloest.is_dir()
    # Datei statt Verzeichnis ist ebenfalls kein Stamm:
    datei = tmp_path / "anzeige"
    datei.write_text("x")
    assert medien_root(str(datei)) is None


# ─────────────────── Seam (B): Magic-Byte-Verifikation ──────────────────────


def test_bild_mime_erkennt_magics_nicht_extensions():
    """png/jpg/webp werden am INHALT (Magic Bytes) erkannt — ein '.png'
    genanntes Textfile ist KEIN Bild; Erweiterung spielt keine Rolle."""
    from app.logo_pool import bild_mime

    assert bild_mime(png_bytes()) == "image/png"
    assert bild_mime(JPG_BYTES) == "image/jpeg"
    assert bild_mime(WEBP_BYTES) == "image/webp"
    assert bild_mime(b"Gerne ist das kein Bild, hei\u00dft aber probe.png") is None
    assert bild_mime(b"") is None
    # Extension-getrieben wäre hier 'image/png' falsch:
    assert bild_mime(b"kein bild .jpg inhalt") is None


# ─────────────────── Seam (C): Pool-Listing (#root) ─────────────────────────


def _seed_pool(medien: pathlib.Path):
    medien.joinpath("logo-rot.png").write_bytes(png_bytes(b"a"))
    medien.joinpath("banner.jpg").write_bytes(JPG_BYTES)
    medien.joinpath("muster.webp").write_bytes(WEBP_BYTES)
    # Fake: png-Extension, aber Textinhalt → kein Bild:
    medien.joinpath("tuscheprobe.png").write_text("kein bild")
    # Nicht-Bild ohne Image-Extension:
    medien.joinpath("notizen.txt").write_text("Systemadmin-Datei")
    # Unterordner (Alben) sind nie Teil des Pools:
    alb = medien / "Urlaub"
    alb.mkdir()
    alb.joinpath("bild.png").write_bytes(png_bytes(b"tief"))
    # Systemdatei direkt im Root (macOS/Windows-Ordnerdatei):
    medien.joinpath(".DS_Store").write_bytes(b"\x00\x01junk")
    # Textfile MIT valider PNG-Magic — wird per INHALT aufgenommen:
    medien.joinpath("odd-name.txt").write_bytes(png_bytes(b"x"))


def test_pool_listing_enthaelt_nur_magic_bilder(client_factory):
    from app.logo_pool import pool_auflistung

    client, medien = client_factory(medienstamm_existiert=True)
    _seed_pool(medien)
    eintraege = pool_auflistung(str(medien))
    namen = {e["name"] for e in eintraege}
    assert namen == {"logo-rot.png", "banner.jpg", "muster.webp",
                     "odd-name.txt"}
    # Vertrag je Eintrag: Name, Größe (Bytes), Datum (ISO-Zeichenkette):
    rot = next(e for e in eintraege if e["name"] == "logo-rot.png")
    assert rot["groesse"] == medien.joinpath("logo-rot.png").stat().st_size
    assert isinstance(rot["geaendert"], str) and "T" in rot["geaendert"]
    # Sortierung deterministisch nach Name:
    assert [e["name"] for e in eintraege] == sorted(e["name"] for e in eintraege)


# ───────────────────── Seam (D): Upload-Endpoint ────────────────────────────


def test_upload_happy_normalisiert_und_legt_real_ab(client_factory):
    """Happy-Path: Datei landet ECHT im Root, serverseitig normalisierter
    Name (safe charset); Antwort nennt den_finalen Namen."""
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")

    resp = client.post(
        "/api/admin/logos",
        files={"datei": ("Mein Sommer-Logo (final)!.png",
                         png_bytes(b"pic"), "image/png")},
    )
    assert resp.status_code == 201, resp.text
    name = resp.json()["name"]
    assert name == "Mein_Sommer-Logo_final_.png"
    # ECHTE Datei im Stamm-Root mit normalem Inhalt:
    datei = medien / name
    assert datei.is_file()
    assert datei.read_bytes() == png_bytes(b"pic")
    # und sie erscheint im Listing:
    namen = {e["name"] for e in client.get("/api/admin/logos").json()["items"]}
    assert name in namen


def test_upload_collision_erhaelt_suffix(client_factory):
    """Gleicher Zieldateiname → Kollisions-Suffix statt Überschreiben."""
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    dateien = {"datei": ("logo.png", png_bytes(b"eins"), "image/png")}
    erste = client.post("/api/admin/logos", files=dateien).json()["name"]
    zweite = client.post("/api/admin/logos", files=dict(
        dateien, datei=("logo.png", png_bytes(b"zwei"), "image/png"))
    ).json()["name"]
    assert erste == "logo.png"
    assert zweite != erste and zweite.startswith("logo") \
        and zweite.endswith(".png")
    # beide Dateien existieren unabhängig:
    assert (medien / erste).read_bytes() == png_bytes(b"eins")
    assert (medien / zweite).read_bytes() == png_bytes(b"zwei")


def test_upload_uebergross_abgewiesen_413_genau_5mb_ok(client_factory):
    """≤ 5 MB gilt; darüber hinaus 413 (Issue-AC 'oversized abgewiesen')."""
    from app.logo_pool import MAX_LOGO_GROESSE

    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")

    genau = client.post(
        "/api/admin/logos",
        files={"datei": ("grenze.png",
                         png_bytes(b"x" * (MAX_LOGO_GROESSE - len(PNG_MAGIC))),
                         "image/png")},
    )
    assert genau.status_code == 201

    drueber = client.post(
        "/api/admin/logos",
        files={"datei": ("zu-gross.png",
                         png_bytes(b"x" * MAX_LOGO_GROESSE), "image/png")},
    )
    assert drueber.status_code == 413
    assert not (medien / "zu-gross.png").exists()


def test_upload_falscher_mime_abgewiesen_415(client_factory):
    """Magic-Byte-Gate: Textdatei als '.png' getarnt → 415 (Issue-AC
    'MIME-abgewiesen');.Extension allein genügt nie."""
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    resp = client.post(
        "/api/admin/logos",
        files={"datei": ("tarnkappe.png", b"Hallo, ich bin Text!",
                          "image/png")},
    )
    assert resp.status_code == 415
    assert not (medien / "tarnkappe.png").exists()


def test_upload_ohne_session_401_nicht_admin_403(client_factory):
    client, medien = client_factory()
    ohne = client.post("/api/admin/logos",
                       files={"datei": ("l.png", png_bytes(), "image/png")})
    assert ohne.status_code == 401

    als_angemeldet(client, "nutzer@example.org", is_admin=False,
                   token="tok-nutzer")
    abgewiesen = client.post(
        "/api/admin/logos",
        files={"datei": ("l.png", png_bytes(), "image/png")})
    assert abgewiesen.status_code == 403
    assert "admin" in abgewiesen.json()["detail"]


def test_upload_bei_fehlendem_medienstamm_503(client_factory):
    """Medienstamm-Konvention: fehlender Stamm → 503 ohne jede Mutation
    (kein mkdir-Gegengift, kein Byte wird geschrieben)."""
    client, medien = client_factory(medienstamm_existiert=False)
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    resp = client.post(
        "/api/admin/logos",
        files={"datei": ("l.png", png_bytes(), "image/png")})
    assert resp.status_code == 503


def test_listing_endpoint_guard_und_form(client_factory):
    """GET /api/admin/logos: 401 ohne Session, 403 Nicht-Admin, 200 für
    Admins mit items-Liste (Name/Größe/Datum)."""
    client, medien = client_factory()
    assert client.get("/api/admin/logos").status_code == 401

    als_angemeldet(client, "nutzer@example.org", is_admin=False,
                   token="tok-nutzer")
    assert client.get("/api/admin/logos").status_code == 403

    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    medien.joinpath("einz.png").write_bytes(png_bytes())
    koerper = client.get("/api/admin/logos").json()
    assert set(koerper.keys()) == {"items"}
    assert koerper["items"][0]["name"] == "einz.png"


# ───────────────────── Seam (E): Delete-Endpoint ────────────────────────────


def test_delete_loescht_real_tmpdir_nachweis(client_factory):
    """Delete löscht die Datei ECHT von der Platte (Trash-frei,
    tmpdir-Nachweis); keine Datei-Restaution, kein Papierkorb."""
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    medien.joinpath("weg-damit.jpg").write_bytes(JPG_BYTES)
    ziel = medien / "weg-damit.jpg"

    resp = client.delete("/api/admin/logos/weg-damit.jpg")
    assert resp.status_code == 200
    assert resp.json()["geloescht"] is True
    assert not ziel.exists(), "Datei wurde nicht real gelöscht"
    assert not list(medien.glob("**/*weg-damit*")), "Papierkorb-Rest?"
    # Listing ist ohne Zwangs-Rescan aktuell (einfacher Re-Fetch genügt):
    namen = {e["name"] for e in client.get("/api/admin/logos").json()["items"]}
    assert "weg-damit.jpg" not in namen


def test_delete_unbekannt_404_und_traversal_sicher(client_factory):
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    alb = medien / "Urlaub"
    alb.mkdir()
    alb.joinpath("geheim.png").write_bytes(png_bytes())

    assert client.delete("/api/admin/logos/nirvana.png").status_code == 404
    # Pfad-Traversal darf nicht in Unterordner greifen:
    resp = client.delete("/api/admin/logos/..%2FUrlaub%2Fgeheim.png")
    assert resp.status_code in (404, 400)
    assert alb.joinpath("geheim.png").is_file()


def test_delete_nicht_admin_403(client_factory):
    client, medien = client_factory()
    medien.joinpath("x.png").write_bytes(png_bytes())
    als_angemeldet(client, "nutzer@example.org", is_admin=False,
                   token="tok-nutzer")
    assert client.delete("/api/admin/logos/x.png").status_code == 403
    assert medien.joinpath("x.png").is_file()


# ───────────── Panel-Nachweis: kein Rescan-Zwang (ADR-0012) ─────────────────


def test_upload_delete_rief_keinen_rescan(client_factory, monkeypatch):
    """Inotify (ADR-0012) bringt FS-Änderungen in die App-Logik — die
    Logo-Endpoints dürfen KEINEN zusätzlichen Direktscan anstoßen."""
    import app.medienstamm as medienstamm_mod

    aufgerufen = []
    monkeypatch.setattr(
        medienstamm_mod, "guarded_rescan",
        lambda ziele, herkunft: aufgerufen.append(herkunft))

    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    client.post("/api/admin/logos",
                files={"datei": ("k.png", png_bytes(), "image/png")})
    client.delete("/api/admin/logos/k.png")
    client.get("/api/admin/logos")
    assert aufgerufen == [], "Logo-Endpoints dürfen nicht selbst rescannen"


# ─────── Seam (F): ÖFFENTLICHER Selector GET /media/login-logo ──────────────


def test_selector_pickt_pool_bild_mit_etag_und_no_cache(client_factory):
    """Public Endpoint (vorm Login, wie /media/logo.png zuvor): liefert
    ein Pool-Bild mit starkem ETag und Cache-Control no-cache — Rotation
    serverseitig, OHNE Cache-Buster-Query (bindender Entscheide)."""
    client, medien = client_factory()
    medien.joinpath("einz-logo.png").write_bytes(png_bytes(b"einz"))

    resp = client.get("/media/login-logo")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/")
    assert resp.headers["cache-control"] == "no-cache"
    etag = resp.headers.get("etag")
    assert etag and etag.startswith('"logo-')
    assert resp.content == png_bytes(b"einz")


def test_selector_conditional_get_304(client_factory):
    """If-None-Match mit dem bekannten ETag → 304 (ohne Bildtransfer),
    ebenfalls no-cache; ein ANDERER ETag → wieder volles 200."""
    client, medien = client_factory()
    medien.joinpath("einz-logo.png").write_bytes(JPG_BYTES)

    erst = client.get("/media/login-logo")
    etag = erst.headers["etag"]

    bedingt = client.get("/media/login-logo",
                         headers={"If-None-Match": etag})
    assert bedingt.status_code == 304
    assert bedingt.headers["cache-control"] == "no-cache"

    anders = client.get("/media/login-logo",
                        headers={"If-None-Match": '"logo-anders"'})
    assert anders.status_code == 200
    assert anders.content == JPG_BYTES


def test_selector_leerer_pool_blank_fallback_public(client_factory):
    """Leerer Pool (und auch fehlender Stamm): BLANK-Fallback — 200 mit
    1×1-transparentem PNG, kein 404, kein zerbrochenes Icon. Ohne
    Session-Cookie erreichbar (öffentlich vorm Login)."""
    from app.logo_pool import BLANK_PNG

    client, medien = client_factory()
    resp = client.get("/media/login-logo")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.content == BLANK_PNG

    fehlend, _ = client_factory(medienstamm_existiert=False)
    assert fehlend.get("/media/login-logo").content == BLANK_PNG


def test_selector_pick_bleibt_innerhalb_des_pools(client_factory):
    """Rotationseinheit: mehrfache Picks liefern ausschließlich Magick-
    valide Pool-Inhalte (niemals Nicht-Bilddateien oder Ordner)."""
    from app.logo_pool import bild_mime, waehle_login_logo_daten

    import tempfile
    stamm = pathlib.Path(tempfile.mkdtemp())
    _seed_pool(stamm)
    for _ in range(12):
        fund = waehle_login_logo_daten(str(stamm))
        assert fund is not None
        mime, daten = fund
        assert mime in ("image/png", "image/jpeg", "image/webp")
        assert bild_mime(daten) == mime  # Inhalt stimmt zum Typ


# ──────── Seam (G): FE-Verdrahtung (viewer.html + admin.html) ───────────────


TEMPLATES = pathlib.Path(__file__).resolve().parents[1] / "app" / "templates"


def test_viewer_anmeldemaske_nutzt_pool_selector_mit_blur():
    """Anmeldemaske (viewer.html, #leerzustand): Logo über dem Formular
    kommt vom Pool-Selector /media/login-logo (OHNE ?v= Cache-Buster);
    CSS-Blur DESSELBEN Bildes als Hintergrundsfläche; die /media/logo.png-
    Verwendung ist superseded (Template verweist nirgends mehr darauf)."""
    tpl = (TEMPLATES / "viewer.html").read_text(encoding="utf-8")
    img = tpl[tpl.index('id="anmeldung-logo"') - 200:]
    img = img[:img.index(">") + 400]
    assert 'src="/media/login-logo"' in tpl
    assert "media/logo.png" not in tpl.split('id="anmeldung-logo"')[1][:400], \
        "Alte /media/logo.png-Verwendung im Anmelde-Element ist superseded"
    assert "?v=" not in tpl.split('src="/media/login-logo"')[1][:30], \
        "Selector-Rotation darf keinen Cache-Buster tragen"
    # Blur-Hintergrund (dasselbe Bild): eigenes Element + JS-Sync der src
    assert 'id="anmeldung-logo-blur"' in tpl
    assert "filter" in tpl.split('id="anmeldung-logo-blur"')[1][:400]
    sync = tpl.split('id="anmeldung-logo"')[1][:600]
    assert "anmeldung-logo-blur" in sync, "Blur-Layer bekommt dasselbe Bild"


def test_admin_panel_rendert_logo_verwaltung_marker(client_factory):
    """admin.html: slot-logo gefüllt (TB-19a-Leerfall vorbei) — Upload-
    Input/Button, Listing-Tabelle (Name/Größe/Datum), Rückmeldezeile;
    EIGENES IIFE-Inline-Script: fetch GET /api/admin/logos, Upload per
    FormData/multipart, Delete mit Confirm, danach Re-Fetch des Listings;
    Nav-Item 'Logo' aktiviert."""
    client, medien = client_factory()
    als_angemeldet(client, "chefin@example.org", is_admin=True,
                   token="tok-admin")
    html = client.get("/admin").text

    for marker in (
        'id="logo-upload-datei"', 'id="logo-upload-button"',
        'id="logo-tabelle"', 'id="logo-tabellenkoerper"',
        'id="logo-rueckmeldung"',
    ):
        assert marker in html, f"Logo-Panel-Marker fehlt: {marker}"

    nav_tag = re.search(r'<a [^>]*id="nav-logo"[^>]*>', html)
    assert nav_tag, "Nav-Item 'Logo' fehlt"
    assert 'href="#slot-logo"' in nav_tag.group(0)
    assert "disabled" not in nav_tag.group(0) \
        and "aria-disabled" not in nav_tag.group(0)

    assert '"/api/admin/logos"' in html, "Listing-Endpoint wird benutzt"
    assert "FormData" in html, "Upload läuft als multipart/form-data-Fetch"
    assert "confirm(" in html, "Delete hat eine Bestimmungsabfrage"
    # Kein Platzhaltertext mehr (TB-19a-Leerfall gefüllt):
    assert "folgt mit TB-19g" not in html
    # Grenzen dem Panel sichtbar erklärt (5 MB, png/jpg/webp):
    assert "5 MB" in html and "png" in html.lower() and "webp" in html.lower()
