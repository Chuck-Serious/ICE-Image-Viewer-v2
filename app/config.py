"""Anwendungskonfiguration per Umgebungsvariablen (TB-1, ADR-0008).

Alle Deployments-Parameter kommen aus der Umgebung, damit der Container
deploymentneutral bleibt (Media-Pfad als Parameter).
"""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    """Statische Betriebskonfiguration der Anwendung."""

    media_path: str
    db_path: str


def _env(key: str, default: str) -> str:
    """Env-Variable lesen; leerer String gilt wie fehlend."""
    value = os.environ.get(key, "")
    return value if value.strip() else default


def load_config() -> Settings:
    """Konfiguration aus der Umgebung lesen.

    Defaults entsprechen den Containerpfaden gemäß ADR-0008/Glossar:
    Bildstammverzeichnis /app/images, SQLite-Datei unter /app/data.
    """
    return Settings(
        media_path=_env("MEDIA_PATH", "/app/images"),
        db_path=_env("DB_PATH", "/app/data/viewer.sqlite3"),
    )
