"""Konfigurations-Tests: Laden per Umgebungsvariablen."""

from app.config import load_config


def test_lies_env_mit_media_pfad(monkeypatch):
    """MEDIA_PATH wird aus der Umgebung gelesen."""
    monkeypatch.setenv("MEDIA_PATH", "/tmp/bilder")
    cfg = load_config()
    assert cfg.media_path == "/tmp/bilder"


def test_default_media_pfad_ist_container_bildstamm(monkeypatch):
    """Ohne Env gilt der Bildstammverzeichnis-Default /app/images (Glossar)."""
    monkeypatch.delenv("MEDIA_PATH", raising=False)
    cfg = load_config()
    assert cfg.media_path == "/app/images"


def test_lies_admin_token_und_cookie_secure_mit_defaults(monkeypatch):
    """ADMIN_TOKEN/COOKIE_SECURE aus der Umgebung; ohne Env: Dev-Token, secure an (TB-2, ADR-0003)."""
    monkeypatch.setenv("ADMIN_TOKEN", "testtoken")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    cfg = load_config()
    assert cfg.admin_token == "testtoken"
    assert cfg.cookie_secure is False
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    cfg = load_config()
    assert cfg.admin_token == "dev-admin-token"
    assert cfg.cookie_secure is True
