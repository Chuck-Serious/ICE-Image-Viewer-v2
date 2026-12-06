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
