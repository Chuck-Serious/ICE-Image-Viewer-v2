"""FastAPI-Anwendungsskelett (TB-1/TB-2, ADR-0008/ADR-0003).

Minimaler API-first Kern: /healthz als Liveness-Endpunkt; weitere Routen
kommen als eigene Router hinzu. Settings sind per Konstruktor injizierbar
(Dependency-Injection für Tests, ohne globale Mutation).
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import APP_VERSION, Settings, load_config
from app.db import open_database
from app.schema import init_database


def create_app(settings: Settings | None = None) -> FastAPI:
    """Baut die FastAPI-Anwendung inklusive Router auf.

    Ohne Argument gelten die Umgebungsvariablen (load_config); für Tests
    können vollständige Settings injiziert werden (TB-2).
    """
    cfg = settings if settings is not None else load_config()

    # Medien-Watcher: Status bleibt für /healthz ablesbar, Start/Stop im
    # Lifespan-Hook; start() crasht niemals (Graceful Degrade, siehe
    # app/medien_watcher.py); fehlt der Medienstamm, wartet die
    # event-basierte Recovery (Eltern-Observer). (Details: ADR-0010/0012.)
    from app.medien_watcher import MedienWatcher
    from app.medienstamm import Medienziele, rueste_resilienz_protokoll_auf

    medien_watcher = MedienWatcher(
        Medienziele(media_path=cfg.media_path, db_path=cfg.db_path))

    # Melden-Worker — Daemon-Thread über die Outbox (app/melden_worker.py),
    # Montage/Demontage im Lifespan-Hook wie der MedienWatcher; das
    # ice.melden-Protokoll wird wie das Resilienz-Protokoll pro Prozess
    # aufgerüstet, damit die INFO-Marken ins journald kommen.
    from app.melden_worker import MeldenWorker, rueste_melden_protokoll_auf

    melden_worker = MeldenWorker(cfg.db_path)
    rueste_melden_protokoll_auf()

    # Protokoll-Aufrüstung VOR dem Watcher-Start (das STDERR-Handling
    # fehlt sonst: Logger mit nur einem stderr-Handler landen am
    # lastResort — Details in app/medien_watcher.py).
    rueste_resilienz_protokoll_auf()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """Beim Start das Portalschema idempotent anlegen (TB-2, ADR-0006)."""
        # Boot-Räumer: eine hängengebliebene Wartungsmarke (Crash im
        # Pflege-Lauf, finally nie erreicht) stirbt beim Neustart,
        # bevor irgendein Nutzer den Voll-503 sieht.
        from app.wartung import hebe_wartungsmodus_aus

        hebe_wartungsmodus_aus(
            application.state.settings.db_path, protokolliere_rest=True
        )
        conn = open_database(application.state.settings.db_path)
        try:
            init_database(conn)
        finally:
            conn.close()
        # Misserfolgsfälle degradieren mit Warnlog, kein App-Start-Crash.
        medien_watcher.start()
        # Melden-Worker NACH der Schema-Anlage montieren, damit der
        # Beat auf das fertige Portal-Schema trifft.
        melden_worker.start()
        try:
            yield
        finally:
            medien_watcher.stop()  # sauberer Shutdown, kein Thread-Leak
            melden_worker.stop()

    app = FastAPI(
        title="ICE Image Viewer v2",
        version=APP_VERSION,
        description="API-first Familien-Fotobetrachter (SPEC.md, ADR-0008)",
        lifespan=lifespan,
    )
    # Settings für Dependency-Injection in Routen-Modulen:
    app.state.settings = cfg
    app.state.medien_watcher = medien_watcher
    app.state.melden_worker = melden_worker

    @app.get("/healthz", tags=["Betrieb"])
    def healthz() -> dict:
        """Liveness-Check: der Prozess lebt und kennt seine Konfiguration.

        ``wartung`` spiegelt das Modus-Bit des Pflegefensters (ADR-0014,
        siehe app/wartung.py) — der Wartungsbildschirm lädt nach
        Modus-Ende selbst neu.
        """
        from app.wartung import ist_wartungsmodus_aktiv

        return {
            "status": "ok",
            "service": "ice-image-viewer",
            "media_path": cfg.media_path,
            "medien_watcher": medien_watcher.status,
            "wartung": ist_wartungsmodus_aktiv(cfg.db_path),
            "melden_worker": melden_worker.laeuft(),
        }

    # Router je Bereich additiv einbinden (Nägel: Reihenfolge/Freischaltung):
    # Bildindex, Privat-Markierung & Sichtbarkeit, Benutzerportal,
    # Admin-API (X-Admin-Token-Gate), Admin-Panel-SEITE (reguläre
    # Session — Konventionsentscheid in routes_admin.py), Betriebsbereich,
    # Panel-Aktionen Benutzerverwaltung, Logo-Verwaltung (Pool-Selector
    # GET /media/login-logo lebt in routes_web), Nutzerzustand
    # Gesehen/Favorit, EXIF-Mutationen, Web-UI (Jinja + StaticFiles;
    # Routen ungeschützt, die API darunter bleibt cookiepflichtig),
    # Dev-Autologin (feature-gated, AUS → 404).
    from app.routes_catalog import router as catalog_router
    app.include_router(catalog_router)

    from app.privacy import router as privacy_router
    app.include_router(privacy_router)

    from app.routes_auth import router as auth_router
    app.include_router(auth_router)

    from app.routes_admin import router as admin_router
    app.include_router(admin_router)

    from app.routes_admin import panel_router
    app.include_router(panel_router)

    from app.routes_admin import betrieb_router
    app.include_router(betrieb_router)

    from app.routes_admin import panel_api_router
    app.include_router(panel_api_router)

    from app.routes_admin import logo_router
    app.include_router(logo_router)

    from app.routes_views import router as views_router
    app.include_router(views_router)

    from app.routes_exif import router as exif_router
    app.include_router(exif_router)

    from app.routes_web import router as web_router, stelle_statisch_bereit
    stelle_statisch_bereit(app)
    app.include_router(web_router)

    from app.dev_login import router as dev_login_router
    app.include_router(dev_login_router)

    # Wartungsmodus-Gatter ALS LETZTES registrieren → sitzt als äußere
    # Middleware VOR allem anderen (Voll-503; Ausnahmen /healthz +
    # statische Assets).
    from app.wartung import installiere_wartungsgatter

    installiere_wartungsgatter(app)

    return app


app = create_app()
