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
