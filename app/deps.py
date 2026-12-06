"""Shared Dependencies für die Routen (TB-2, ADR-0003).

Die Settings liegen in app.state.settings (Konstruktor-Injektion über
create_app(settings=...)); DB-Verbindungen sind anfragebezogen und werden
geschlossen, sobald der Request abgearbeitet ist.
"""

import sqlite3
from typing import Iterator

from fastapi import Request

from app.config import Settings
from app.db import open_database


def get_settings(request: Request) -> Settings:
    """Stellt die injizierten Settings bereit (kein globaler Lesezugriff)."""
    return request.app.state.settings


def get_connection(request: Request) -> Iterator[sqlite3.Connection]:
    """Pro Request eine WAL-Verbindung mit Row-Zugriff nach Spaltenname."""
    conn = open_database(request.app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()
