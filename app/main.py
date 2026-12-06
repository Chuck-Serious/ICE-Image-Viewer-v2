"""FastAPI-Anwendungsskelett (TB-1, ADR-0008).

Minimaler API-first Kern: /healthz als Liveness-Endpunkt; alle
weiteren Routen folgen in eigenen Tracer-Bullet-Tickets.
"""

from fastapi import FastAPI

from app.config import load_config


def create_app() -> FastAPI:
    """Baut die FastAPI-Anwendung inklusive Router auf."""
    cfg = load_config()

    app = FastAPI(
        title="ICE Image Viewer v2",
        version="0.1.0",
        description="API-first Familien-Fotobetrachter (SPEC.md, ADR-0008)",
    )

    @app.get("/healthz", tags=["Betrieb"])
    def healthz() -> dict:
        """Liveness-Check: der Prozess lebt und kennt seine Konfiguration."""
        return {
            "status": "ok",
            "service": "ice-image-viewer",
            "media_path": cfg.media_path,
        }

    return app


app = create_app()
