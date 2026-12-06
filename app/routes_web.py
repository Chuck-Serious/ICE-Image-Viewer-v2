"""Web-UI-Routen: Jinja-Templates + Statische Assets (TB-8, ADR-0008).

Endpoints:
- GET /            → viewer.html: Haupt-UI „Filmstreifen“ (Drei Zonen +
                     Gesten, ADR-0005); alles Weitere macht das Frontend
                     per Vanilla-JS über die bestehende /api-Surface.
- GET /impressum   → rechtlicher Stub (Prototyp).

Laut ADR-0008 bewusst KEIN SPA-Build: Jinja rendert das Grundgerüst,
statische Skripte/Styles laufen über StaticFiles unter /static. Die
Routen sind bewusst OHNE Geräte-Token-Pflicht – das HTML ohne Cookie
zu sehen ist unkritisch; ALLE Daten holt sich das Frontend über die
(authentifizierte) API, sodass 401 dort den Leerzustand steuert.
"""

from pathlib import Path
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

router = APIRouter(include_in_schema=False, tags=["Web-UI"])

#: Templates und Assets liegen paketnah (Docker: COPY app ./app).
BASIS_VERZEICHNIS: Final[Path] = Path(__file__).resolve().parent
TEMPLATE_VERZEICHNIS: Final[Path] = BASIS_VERZEICHNIS / "templates"
STATIC_VERZEICHNIS: Final[Path] = BASIS_VERZEICHNIS / "static"

#: Jinja-Umgebung (autoescape an = Standard von Jinja2Templates).
vorlagen = Jinja2Templates(directory=str(TEMPLATE_VERZEICHNIS))


def stelle_statisch_bereit(app) -> None:
    """Mountet /static (CSS/JS) auf das paketinterne Verzeichnis.

    Extra-Helfer, damit main.py nur diese Zeile braucht und die
    Verzeichnislogik in diesem Modul bleibt.
    """
    app.mount("/static", StaticFiles(directory=str(STATIC_VERZEICHNIS)), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        """Browser-Standardanfrage; verhindert 404-Rauschen in den DevTools."""
        return FileResponse(STATIC_VERZEICHNIS / "favicon.ico")


@router.get("/", response_class=HTMLResponse)
def viewer(request: Request):
    """Haupt-UI: Filmstreifen mit Drei-Zonen-Layout (ADR-0005)."""
    return vorlagen.TemplateResponse(request=request, name="viewer.html")


@router.get("/impressum", response_class=HTMLResponse)
def impressum(request: Request):
    """Impressums-Stub (rechtlicher Mindestinhalt kommt mit TB-12)."""
    return vorlagen.TemplateResponse(request=request, name="impressum.html")
