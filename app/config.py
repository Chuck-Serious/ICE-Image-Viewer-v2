"""Anwendungskonfiguration per Umgebungsvariablen (TB-1/TB-2, ADR-0008/ADR-0003).

Alle Deployments-Parameter kommen aus der Umgebung, damit der Container
deploymentneutral bleibt (Media-Pfad als Parameter).
"""

from dataclasses import dataclass
import os

#: Zentrale Versionskonstante (bindender Grilling-Entscheid nach Welle 5:
#: rein numerisch MAJOR.MINOR.PATCH, MINOR je integrierter Welle): Die
#: Version erscheint im Build-Badge der Anmeldemaske (viewer.html), in
#: einer Betriebsbereichszeile des Admin-Panels und im OpenAPI-Schema
#: (FastAPI version=). „Beta“ o. ä. taucht NIEMALS im String auf.
APP_VERSION = "0.8.0"

#: Dev-Rückfallwert für ADMIN_TOKEN, falls die Umgebung keinen setzt (ADR-0003,
#: vereinfachte Admin-Absicherung bis TB-3 eine richtige Admin-Auth bringt).
DEV_ADMIN_TOKEN = "dev-admin-token"


@dataclass(frozen=True)
class Settings:
    """Statische Betriebskonfiguration der Anwendung."""

    media_path: str
    db_path: str
    admin_token: str = DEV_ADMIN_TOKEN
    cookie_secure: bool = True
    #: Dev-Autologin (TB-8): erlaubte E-Mails als CSV aus DEV_AUTOLOGIN_EMAILS;
    #: leere Menge = Feature aus (POST /dev/login antwortet dann 404).
    dev_autologin_emails: tuple[str, ...] = ()


def _env(key: str, default: str) -> str:
    """Env-Variable lesen; leerer String gilt wie fehlend."""
    value = os.environ.get(key, "")
    return value if value.strip() else default


def _env_bool(key: str, default: bool) -> bool:
    """Env-Variable als Bool lesen (true/false/1/0, case-insensitiv)."""
    value = _env(key, "").lower()
    if value in ("true", "1", "yes"):
        return True
    if value in ("false", "0", "no"):
        return False
    return default


def _csv_lower(key: str) -> tuple[str, ...]:
    """CSV-Env-Variable als getrimmte, kleingeschriebene Menge lesen.

    Leerer/fehlender Wert ergibt eine LEERE Tupelmenge (= Feature aus).
    """
    roh = _env(key, "")
    teile = [teil.strip().lower() for teil in roh.split(",")]
    return tuple(t for t in teile if t)


def load_config() -> Settings:
    """Konfiguration aus der Umgebung lesen.

    Defaults entsprechen den Containerpfaden gemäß ADR-0008/Glossar:
    Bildstammverzeichnis /app/images, SQLite-Datei unter /app/data.
    """
    return Settings(
        media_path=_env("MEDIA_PATH", "/app/images"),
        db_path=_env("DB_PATH", "/app/data/viewer.sqlite3"),
        admin_token=_env("ADMIN_TOKEN", DEV_ADMIN_TOKEN),
        cookie_secure=_env_bool("COOKIE_SECURE", True),
        dev_autologin_emails=_csv_lower("DEV_AUTOLOGIN_EMAILS"),
    )
