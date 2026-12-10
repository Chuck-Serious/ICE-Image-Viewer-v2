"""Health-Endpoint-Tests: öffentliches HTTP-Interface (TB-1 Akzeptanzkriterium 2)."""

from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz_antwortet_200_mit_status_json():
    """GET /healthz liefert 200 und ein JSON mit einem Statusfeld."""
    app = create_app()
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body.get("status"), str)
    assert body["status"] == "ok"


def test_healthz_meldet_die_vorgesehenen_felder():
    """Remediation 2026-12-07: /healthz meldet status, service,
    media_path, medien_watcher — die Watcher-Zaehler scanzaehler/
    zuletzt_statistik sind entfernt; Op-Kanal ist allein das
    RESCAN_STATISTIK-Log auf ice.resilienz.
    #36 (Welle 6b, Block 3): das Feld ``wartung`` kommt als fünftes
    Feld hinzu — die Poll-Naht des Wartungsbildschirms liest es
    (dokumentiert in ADR-0014). T3 (Welle 6c): ``melden_worker`` als
    sechstes Feld, Sichtbarkeit nach dem ADR-0010-Punkt-9-Muster."""
    client = TestClient(create_app())
    body = client.get("/healthz").json()
    assert set(body) == {
        "status", "service", "media_path", "medien_watcher", "wartung",
        "melden_worker",
    }
    assert body["wartung"] is False
