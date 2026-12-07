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


def test_healthz_meldet_nur_die_vier_vorgesehenen_felder():
    """Remediation 2026-12-07: /healthz meldet exakt status, service,
    media_path, medien_watcher — die Watcher-Zaehler scanzaehler/
    zuletzt_statistik sind entfernt; Op-Kanal ist allein das
    RESCAN_STATISTIK-Log auf ice.resilienz."""
    client = TestClient(create_app())
    body = client.get("/healthz").json()
    assert set(body) == {"status", "service", "media_path", "medien_watcher"}
