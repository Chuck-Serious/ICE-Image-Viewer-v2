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
    # Settings für DI in Routen-Modulen verfügbar machen (TB-4):
    app.state.settings = cfg

    @app.get("/healthz", tags=["Betrieb"])
    def healthz() -> dict:
        """Liveness-Check: der Prozess lebt und kennt seine Konfiguration."""
        return {
            "status": "ok",
            "service": "ice-image-viewer",
            "media_path": cfg.media_path,
        }

    # Bildindex-Routen (TB-4, additive Einbindung):
    from app.routes_catalog import router as catalog_router
    app.include_router(catalog_router)

    return app


app = create_app()
