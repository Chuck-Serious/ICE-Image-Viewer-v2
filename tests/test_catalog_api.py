"""API-Tests Bildindex: Alben-, Paging- und Auslieferungs-Routen (TB-4).

Abgedeckte Seams:
(4) GET /api/albums Zaehlung korrekt
(5) Paging: page/page_size-Grenzen (Default 50 / Max 200 / hinter dem Ende -> leere Liste)
(6) GET /api/images/{path} serving + 404-Faelle
(7) Path-Traversal: path_rel mit '..' -> 404, nie Dateien ausserhalb des Stamms

Strategie: echter FastAPI-Server via TestClient, echte Temp-Dirs,
echte Temp-SQLite via Settings-Env-Override; kein Mocking (ADR-0006).
"""

import logging
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.catalog_testutil import JPG_BYTES, make_jpg


@pytest.fixture()
def api_env(monkeypatch):
    """Bildstamm + DB in Temp-Dirs, App/Client darueber; gibt (client, root)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "images"
        root.mkdir()
        # Drei Alben mit bekannter Verteilung + Root-Datei:
        for i in range(3):
            make_jpg(root / "Urlaub", f"u{i:02d}.jpg")
        for i in range(2):
            make_jpg(root / "Familie", f"f{i:02d}.png")
        (root / "top.gif").write_bytes(JPG_BYTES)

        monkeypatch.setenv("MEDIA_PATH", str(root))
        monkeypatch.setenv("DB_PATH", str(Path(tmp) / "viewer.sqlite3"))
        app = create_app()
        client = TestClient(app)
        yield client, root


def _initialisiere(client):
    """Fuehrt einmal den synchronen Rescan aus (Index befuellen)."""
    resp = client.post("/api/admin/rescan")
    assert resp.status_code == 200
    return resp.json()


# ------------------------------------------------- Seam 4: /api/albums


def test_albums_listet_alben_mit_bildzahl(api_env):
    """GET /api/albums: Anzahl korrekt, Root-Dateien unter '#root'."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums")
    assert resp.status_code == 200
    alben = {a["album"]: a["image_count"] for a in resp.json()}
    assert alben == {"#root": 1, "Familie": 2, "Urlaub": 3}


def test_albums_beruecksichtigt_soft_deletes(api_env):
    """Weich geloeschte Bilder zaehlen nicht mehr mit."""
    client, root = api_env
    _initialisiere(client)
    (root / "Urlaub" / "u00.jpg").unlink()
    client.post("/api/admin/rescan")
    alben = {a["album"]: a["image_count"] for a in client.get("/api/albums").json()}
    assert alben["Urlaub"] == 2


# --------------------------------------------- Seam 5: Paging-Endpunkt


def test_album_images_default_seite_liefert_meta_und_items(api_env):
    """Ohne Query-Parameter: Seite 1, Groesse 50, stabile Sortierung nach Pfad."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/Urlaub/images")
    assert resp.status_code == 200
    koerper = resp.json()
    assert koerper["page"] == 1
    assert koerper["page_size"] == 50
    assert koerper["total"] == 3
    assert [item["path_rel"] for item in koerper["items"]] == [
        "Urlaub/u00.jpg",
        "Urlaub/u01.jpg",
        "Urlaub/u02.jpg",
    ]
    erste = koerper["items"][0]
    assert erste["album"] == "Urlaub"
    assert "taken_at" in erste and erste["taken_at"] is None  # Erweiterung TB-7


def test_album_images_paging_durchblaettern(api_env):
    """page=2 mit kleiner page_size liefert den naechsten Chunk."""
    client, _ = api_env
    _initialisiere(client)
    seite1 = client.get("/api/albums/Urlaub/images", params={"page": 1, "page_size": 2}).json()
    seite2 = client.get("/api/albums/Urlaub/images", params={"page": 2, "page_size": 2}).json()
    assert [i["path_rel"] for i in seite1["items"]] == ["Urlaub/u00.jpg", "Urlaub/u01.jpg"]
    assert [i["path_rel"] for i in seite2["items"]] == ["Urlaub/u02.jpg"]


def test_album_images_hinter_dem_ende_leere_liste_nicht_404(api_env):
    """Randfall: Seite komplett hinter dem Ende -> 200 mit leerer Liste."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/Urlaub/images", params={"page": 99})
    assert resp.status_code == 200
    koerper = resp.json()
    assert koerper["items"] == []
    assert koerper["total"] == 3


def test_album_images_page_size_wird_auf_max_200_begrenzt(api_env):
    """page_size groesser 200 wird still auf 200 gekappt (Meta zeigt effektiven Wert)."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/Urlaub/images", params={"page_size": 999})
    assert resp.status_code == 200
    assert resp.json()["page_size"] == 200


def test_album_images_page_size_200_exakt_erlaubt(api_env):
    """page_size=200 (Maximum) ist erlaubt."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/Urlaub/images", params={"page_size": 200})
    assert resp.status_code == 200
    assert resp.json()["page_size"] == 200


def test_album_images_unbekanntes_album_liefert_leere_liste(api_env):
    """Unbekanntes Album -> 200 mit leerer Liste (kein 404; Album moechte man evtl. spaeter)."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/Nirgendwo/images")
    assert resp.status_code == 200
    assert resp.json()["items"] == []
    assert resp.json()["total"] == 0


def test_album_images_page_0_abgelehnt(api_env):
    """page < 1 ist ungueltig -> 422."""
    client, _ = api_env
    _initialisiere(client)
    assert client.get("/api/albums/Urlaub/images", params={"page": 0}).status_code == 422
    assert client.get(
        "/api/albums/Urlaub/images", params={"page_size": 0}
    ).status_code == 422


def test_album_images_root_pseudoalbum_adressierbar(api_env):
    """Pseudoalbum '#root' per URL (encodiert) erreichbar."""
    client, _ = api_env
    _initialisiere(client)
    resp = client.get("/api/albums/%23root/images")
    assert resp.status_code == 200
    assert [i["path_rel"] for i in resp.json()["items"]] == ["top.gif"]


# ------------------------------------- Seam 6: /api/images/{path} serving


def test_images_endpunkt_liefert_datei_mit_mime(api_env):
    """Auslieferung: Inhalt stimmt, Content-Type aus Extension (jpg -> image/jpeg)."""
    client, root = api_env
    _initialisiere(client)
    resp = client.get("/api/images/Urlaub/u00.jpg")
    assert resp.status_code == 200
    assert resp.content == (root / "Urlaub" / "u00.jpg").read_bytes()
    assert resp.headers["content-type"].startswith("image/jpeg")


def test_images_endpunkt_404_bei_unbekanntem_pfad(api_env):
    """Pfad nicht im Index -> 404."""
    client, _ = api_env
    _initialisiere(client)
    assert client.get("/api/images/Urlaub/fehlt.jpg").status_code == 404


def test_images_endpunkt_404_bei_soft_deleted(api_env):
    """Pfad im Index aber deleted_at gesetzt -> 404 (Serve respektiert Soft-Delete)."""
    client, root = api_env
    _initialisiere(client)
    (root / "Urlaub" / "u00.jpg").unlink()
    client.post("/api/admin/rescan")
    assert client.get("/api/images/Urlaub/u00.jpg").status_code == 404


def test_images_endpunkt_404_wenn_datei_physysich_fehlt(api_env):
    """Pfad im Index, Datei aber vom FS weg (ohne Rescan) -> 404."""
    client, root = api_env
    _initialisiere(client)
    (root / "Urlaub" / "u01.jpg").unlink()
    assert client.get("/api/images/Urlaub/u01.jpg").status_code == 404


def test_images_hit_auf_fehlende_datei_loescht_weich_und_steigt_um(api_env):
    """User-Entscheid 2026-12-07: Ein Hit auf 'Datei fehlt' beim Blättern
    markiert den Eintrag SOFORT weich geloescht — ohne Rescan. Danach ist
    das Bild aus Alben-/Seitenlisten verschwunden (fast unsichtbar für
    den Nutzer), und ein erneuter Serve-Hit bleibt sauber 404. FS-Root
    selbst weg (LUKS ausgemountet) -> KEINE Massen-Softdelete, nur 404."""
    client, root = api_env
    _initialisiere(client)
    vor = client.get("/api/albums/Urlaub/images").json()["total"]

    # Fall 1: einzelne Datei weg -> Hit markiert weich, total sinkt sofort
    (root / "Urlaub" / "u01.jpg").unlink()
    assert client.get("/api/images/Urlaub/u01.jpg").status_code == 404
    nach = client.get("/api/albums/Urlaub/images").json()["total"]
    assert nach == vor - 1, "Hit auf fehlende Datei hat den Index nicht befreit"
    # Idempotenz: nochmaliges Hit bleibt 404, letzte Meldung gleich
    assert client.get("/api/images/Urlaub/u01.jpg").status_code == 404

    # Fall 2: ganzer Medienstamm weg (Volume fehlt) -> 503 OHNE Mutation
    # (User-Entscheid 2026-12-07: 503 = 'Medienstamm weg', Client springt
    # direkt in den Leerzustand; KEIN Massen-Soft-Delete).
    (root / "Urlaub" / "u00.jpg").rename(root.parent / "_wartung_u00.jpg")
    root.rename(root.parent / "_wartung_root")
    try:
        assert client.get("/api/images/Urlaub/u00.jpg").status_code == 503
    finally:
        # Medienstamm zurueck, BEVOR die Datei zurueckwandert
        if (root.parent / "_wartung_root").is_dir():
            (root.parent / "_wartung_root").rename(root)
        if (root.parent / "_wartung_u00.jpg").is_file():
            (root.parent / "_wartung_u00.jpg").rename(root / "Urlaub" / "u00.jpg")
    total = client.get("/api/albums/Urlaub/images").json()["total"]
    assert total == nach, (
        "Ohne Medienstamm durfte der Hit NICHT weich loeschen "
        "(Massen-Loeschung bei ausgemountetem LUKS wäre verheerend)")


def test_logo_endpoint_serviert_stamm_logo(api_env, tmp_path):
    """User-Entscheid 2026-12-07: MEDIA_PATH/Logo.png dient als Logo und
    erscheint auf der Anmeldeseite OBERHALB der Anmeldungselemente.
    Öffentlicher Endpoint (vor der Anmeldung; es ist ein Logo), fehlt die
    Datei -> 404, und das Bild-Element blendet sich selbst aus (onerror)."""
    client, root = api_env
    (root / "Logo.png").write_bytes(JPG_BYTES)
    resp = client.get("/media/logo.png")
    assert resp.status_code == 200, "Logo.png im Stamm wird nicht serviert"
    assert resp.headers["content-type"].startswith("image/")
    # und weggeräumt -> 404
    (root / "Logo.png").rename(root.parent / "Logo_weg.png")
    try:
        assert client.get("/media/logo.png").status_code == 404
    finally:
        (root.parent / "Logo_weg.png").rename(root / "Logo.png")
    tpl = (Path(__file__).resolve().parents[1] / "app" / "templates" /
           "viewer.html").read_text(encoding="utf-8")
    assert 'id="anmeldung-logo"' in tpl, "Logo-Element fehlt im Anmeldebereich"
    assert "onerror" in tpl.split('id="anmeldung-logo"')[1][:200], (
        "Fehlendes Logo hinterlaesst ein zerbrochenes Bild-Icon")


def test_medienstamm_weg_503_vor_dropdown_und_log(api_env, caplog):
    """User-Entscheid 2026-12-07 (2./3. Punkt): Bereits DER Albumabruf
    (das Dropdown frisst hiervon) antwortet 503, wenn der Medienstamm
    fehlt — mit Logeintrag 'MEDINSTAMM_FEHLT Nutzer=<mail> Album=…',
    den der Admin in journalctl mit Datum/Zeit findet."""
    client, root = api_env
    _initialisiere(client)
    root.rename(root.parent / "_wartung_root")
    try:
        with caplog.at_level(logging.WARNING, logger="ice.resilienz"):
            assert client.get("/api/albums").status_code == 503
            assert client.get("/api/albums/Urlaub/images").status_code == 503
    finally:
        if (root.parent / "_wartung_root").is_dir():
            (root.parent / "_wartung_root").rename(root)
    text = caplog.text
    assert "MEDINSTAMM_FEHLT" in text and "Album=" in text, (
        "503-Anlass ohne gefundenen Logeintrag (Admin waere blind)")
    assert "Nutzer=" in text, "Log traegt kein Nutzerfeld"
    # Ohne Cookie lautet der Nutzer 'anonym' (wahrheitsgetreu); mit
    # Geraetecookie steht dort die E-Mail (Portal-Login-Testpfad).


# ------------------------------------------ Seam 7: Path-Traversal-Schutz


def test_images_traversal_punkte_ergibt_404(api_env):
    """'..' im Pfad -> 404, niemals Datei ausserhalb des Bildstamms."""
    client, root = api_env
    _initialisiere(client)
    geheim = root.parent / "geheim.jpg"
    geheim.write_bytes(JPG_BYTES)  # ausserhalb des Bildstamms
    try:
        for schleicher in ("../geheim.jpg", "..%2Fgeheim.jpg", "Urlaub/../../geheim.jpg"):
            resp = client.get(f"/api/images/{schleicher}")
            assert resp.status_code == 404, schleicher
    finally:
        geheim.unlink(missing_ok=True)


def test_images_absoluter_pfad_ergibt_404(api_env):
    """Absoluter Pfad im path_rel -> 404 (nur Index-Werte sind adressierbar)."""
    client, _ = api_env
    _initialisiere(client)
    assert client.get("/api/images//etc/passwd").status_code == 404


# ------------------------------------------------------- Scan-Trigger


def test_rescan_statistik_erster_und_zweiter_lauf(api_env):
    """POST /api/admin/rescan: sync, Zaehlungen korrekt; zweiter Lauf alles 0."""
    client, root = api_env
    erste = client.post("/api/admin/rescan").json()
    assert erste == {
        "added": 6, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }

    zweite = client.post("/api/admin/rescan").json()
    assert zweite == {
        "added": 0, "updated": 0, "deleted_soft": 0,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }

    make_jpg(root / "Neu", "bonus.webp")
    (root / "Familie" / "f00.png").unlink()
    dritte = client.post("/api/admin/rescan").json()
    assert dritte == {
        "added": 1, "updated": 0, "deleted_soft": 1,
        "zwillinge_konvertiert": 0,
        "zwillinge_registriert": 0,
        "zwillinge_fehler": 0,
    }
