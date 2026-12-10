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

    # Medien-Watcher (Ticket #13, ADR-0010/0012): Instanz entsteht bei der
    # App-Erzeugung (Status fuer /healthz jederzeit ablesbar), der
    # Start/Stop passiert im Lifespan-Hook. start() crasht niemals
    # (Graceful Degrade, siehe app/medien_watcher.py); fehlt der
    # Medienstamm, wartet die event-basierte Recovery (Eltern-Observer).
    from app.medien_watcher import MedienWatcher
    from app.medienstamm import Medienziele, rueste_resilienz_protokoll_auf

    medien_watcher = MedienWatcher(
        Medienziele(media_path=cfg.media_path, db_path=cfg.db_path))

    # T3 (Welle 6c): Melden-Worker — Daemon-Thread über die Outbox
    # (melden_outbox, Versand via bestehender signal-cli-Daemon);
    # Montage/Demontage im Lifespan-Hook wie der MedienWatcher. Das
    # ice.melden-Protokoll wird wie das Resilienz-Protokoll pro Prozess
    # aufgerüstet, damit die INFO-Marken ins journald kommen.
    from app.melden_worker import MeldenWorker, rueste_melden_protokoll_auf

    melden_worker = MeldenWorker(cfg.db_path)
    rueste_melden_protokoll_auf()

    # Befund 2026-12-09: ice.resilienz erreichte journald nie (kein
    # Handler -> INFO wie RESCAN_STATISTIK fiel still weg). Einmal pro
    # Prozess anrichten, VOR dem Watcher-Start, damit die Rekke
    # MEDINSTAMM_FEHLT / RESCAN_STATISTIK / DATEI_FEHLT_SOFTDELETE im
    # Live-Betrieb garantiert sichtbar ist (ADR-0011/0012-Vertraege).
    rueste_resilienz_protokoll_auf()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """Beim Start das Portalschema idempotent anlegen (TB-2, ADR-0006)."""
        # #36 (Welle 6b, Block 3): BOOT-Räumer des Wartungsmodus — eine
        # hängengebliebene Marke (Crash im Pflege-Lauf, finally nie erreicht)
        # stirbt beim Neustart, bevor irgendein Nutzer den Voll-503 sieht.
        from app.wartung import hebe_wartungsmodus_aus

        hebe_wartungsmodus_aus(
            application.state.settings.db_path, protokolliere_rest=True
        )
        conn = open_database(application.state.settings.db_path)
        try:
            init_database(conn)
        finally:
            conn.close()
        # Live-Erkennung neuer/geaenderter Medien (Ticket #13, ADR-0010);
        # Misserfolgsfaelle degradieren mit Warnlog, kein App-Start-Crash.
        medien_watcher.start()
        # T3: Melden-Worker montieren (NACH der Schema-Anlage, damit
        # der Beat auf das fertige Portal-Schema trifft).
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
    # Settings für DI in Routen-Modulen verfügbar machen (TB-4):
    app.state.settings = cfg
    app.state.medien_watcher = medien_watcher
    app.state.melden_worker = melden_worker

    @app.get("/healthz", tags=["Betrieb"])
    def healthz() -> dict:
        """Liveness-Check: der Prozess lebt und kennt seine Konfiguration.

        #36 (Welle 6b, Block 3): ``wartung`` spiegelt das Modus-Bit des
        Pflegefensters — der Wartungsbildschirm liest es im sanften
        Healthz-Poll und lädt nach Modus-Ende selbst neu. Feldzusatz ist
        dokumentiert (ADR-0014).
        """
        from app.wartung import ist_wartungsmodus_aktiv

        return {
            "status": "ok",
            "service": "ice-image-viewer",
            "media_path": cfg.media_path,
            # Ticket #13 (AC): Watcher-Status sichtbar machen (ADR-0010).
            "medien_watcher": medien_watcher.status,
            # #36: Voll-503-Wartungsmodus beobachtbar machen (Poll-Naht).
            "wartung": ist_wartungsmodus_aktiv(cfg.db_path),
            # T3 (Welle 6c): Melden-Worker sichtbar wie der Medien-
            # Watcher (ADR-0010-Punkt-9-Muster, Review 10.12.).
            "melden_worker": melden_worker.laeuft(),
        }

    # Bildindex-Routen (TB-4, additive Einbindung):
    from app.routes_catalog import router as catalog_router
    app.include_router(catalog_router)

    # Privat-Markierung & Sichtbarkeit (TB-5, ADR-0006):
    from app.privacy import router as privacy_router
    app.include_router(privacy_router)

    # Benutzerportal-Routen (TB-2, ADR-0003):
    from app.routes_auth import router as auth_router
    app.include_router(auth_router)

    # Admin-Routen des Portals (TB-2, ADR-0003, vereinfacht per X-Admin-Token):
    from app.routes_admin import router as admin_router
    app.include_router(admin_router)

    # Admin-Panel-SEITE (TB-19a, Issue #19): eigener Router, da die /admin-
    # API den Header-Token-Gate routerweit trägt; die Seite nutzt die
    # reguläre Session (Konventionsentscheid steht in routes_admin.py).
    from app.routes_admin import panel_router
    app.include_router(panel_router)

    # Betriebsbereich-API (TB-19e, Issue #23, W0.5): Watcher-Status +
    # RESCAN_STATISTIK-Ablesezelle; sessionbasiert (app.guards.require_admin),
    # Rescan selbst bleibt beim existierenden /api/admin/rescan-Endpoint.
    from app.routes_admin import betrieb_router
    app.include_router(betrieb_router)

    # Admin-Panel-ACTIONS Benutzerverwaltung (TB-19b, Issue #20): per
    # Admin-Session geschützte JSON-Endpoints für die Panel-Oberfläche
    # (s. routes_admin).
    from app.routes_admin import panel_api_router
    app.include_router(panel_api_router)

    # Logo-Verwaltung (TB-19g, Issue #25): Upload/Delete im MEDIA_PATH-Root
    # (Admin-Session-Guard, wie betrieb_router); der öffentliche Pool-
    # Selector GET /media/login-logo wird in routes_web bereitgestellt.
    from app.routes_admin import logo_router
    app.include_router(logo_router)

    # Nutzerzustand Gesehen/Favorit (TB-6, ADR-0006, additive Einbindung):
    from app.routes_views import router as views_router
    app.include_router(views_router)

    # EXIF-Mutations-Routen (TB-7, ADR-0004, additive Einbindung):
    # ACP: ersetzt TB-3s NoOp-Demorouten auf denselben Pfaden (Superset).
    from app.routes_exif import router as exif_router
    app.include_router(exif_router)

    # Web-UI (TB-8, ADR-0005/0008): Jinja-Templates + StaticFiles mounten;
    # Routen selbst sind ungeschützt – die API darunter bleibt cookiepflichtig.
    from app.routes_web import router as web_router, stelle_statisch_bereit
    stelle_statisch_bereit(app)
    app.include_router(web_router)

    # Dev-Autologin (TB-8): feature-gated (Env DEV_AUTOLOGIN_EMAILS), erzeugt
    # ECHTE Gerätetokens über die übliche Sicherheitsschiene; AUS → 404.
    from app.dev_login import router as dev_login_router
    app.include_router(dev_login_router)

    # Wartungsmodus-Gatter (#36, Welle 6b, Block 3): ALS LETZTES
    # registriert → sitzt als äußere Middleware VOR allem anderen
    # (Voll-503, Ausnahmen /healthz + statische Assets). Zentral an
    # EINEM Ort (app.wartung), nicht je Route verstreut.
    from app.wartung import installiere_wartungsgatter

    installiere_wartungsgatter(app)

    return app


app = create_app()
