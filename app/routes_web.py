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

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import APP_VERSION, Settings, load_config
from app.deps import get_connection
from app.i18n import loese_sprache
from app.logo_pool import (
    BLANK_PNG,
    etag_aus_daten,
    waehle_login_logo_daten,
)
from app.routes_auth import sitzung_aus_cookie


def _settings_aus_app(request: Request) -> Settings:
    """Settings aus der App-Instanz (create_app hinterlegt sie dort) —
    gleiche Mechanik wie routes_catalog.get_settings."""
    settings = getattr(request.app.state, "settings", None)
    return settings if settings is not None else load_config()

router = APIRouter(include_in_schema=False, tags=["Web-UI"])

#: Templates und Assets liegen paketnah (Docker: COPY app ./app).
BASIS_VERZEICHNIS: Final[Path] = Path(__file__).resolve().parent
TEMPLATE_VERZEICHNIS: Final[Path] = BASIS_VERZEICHNIS / "templates"
STATIC_VERZEICHNIS: Final[Path] = BASIS_VERZEICHNIS / "static"

#: Jinja-Umgebung (autoescape an = Standard von Jinja2Templates).
vorlagen = Jinja2Templates(directory=str(TEMPLATE_VERZEICHNIS))


def statik_version() -> str:
    """Cache-Breaker für /static-URLs im Template.

    Kurzer Hash über Dateiinhalte aller statischen Assets: ändert sich
    eine Datei, ändern sich die URLs (?v=…) und Browser verwerfen ihre
    Caches. Ohne das hatten Nutzer nach Deploys wochenlang alte
    viewer.js-Stände (Prototyp-Lektion vom 2026-12-06).
    """
    import hashlib

    digest = hashlib.sha256()
    for datei in sorted(STATIC_VERZEICHNIS.rglob("*")):
        if datei.is_file():
            digest.update(datei.name.encode())
            digest.update(datei.read_bytes())
    return digest.hexdigest()[:10]


def stelle_statisch_bereit(app) -> None:
    """Mountet /static (CSS/JS) auf das paketinterne Verzeichnis.

    Extra-Helfer, damit main.py nur diese Zeile braucht und die
    Verzeichnislogik in diesem Modul bleibt. Zusätzlich setzt eine
    Middleware Cache-Policies: HTML immer frisch anfragen (sonst
    verpassen Browser neue ?v=-Asset-Verweise – Prototyp-Lektion
    vom 2026-12-06), versionierte /static-Assets lange cachen.
    """
    app.mount("/static", StaticFiles(directory=str(STATIC_VERZEICHNIS)), name="static")

    @app.middleware("http")
    async def cache_policys(request: Request, call_next):
        antwort = await call_next(request)
        pfad = request.url.path
        if pfad.startswith("/static"):
            # Versionierte Assets (?v=Inhaltshash): ruhig aggressiv cachen.
            antwort.headers.setdefault(
                "Cache-Control", "public, max-age=31536000, immutable"
            )
        elif pfad == "/" or pfad.endswith(".html") or pfad in ("/impressum", "/admin", "/diagnose", "/favicon.ico"):
            # HTML niemals heuristisch cachen – trägt die ?v=-Verweise.
            antwort.headers.setdefault("Cache-Control", "no-cache")
        elif pfad.startswith("/api/") or pfad in ("/auth/me",):
            # Personalisierte JSON-Antworten: nie aus dem Browser-Cache
            # nachspielen. Ohne Header cache(st)e Firefox heuristisch und
            # zeigte Wochen später Leerstände/Sehens-Marker von gestern
            # (Prototyp-Lektion vom 2026-12-06). setdefault erhält
            # strengere Routen-Header (z. B. no-store bei Privatbildern).
            antwort.headers.setdefault("Cache-Control", "no-cache")
        return antwort

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        """Browser-Standardanfrage; verhindert 404-Rauschen in den DevTools."""
        return FileResponse(STATIC_VERZEICHNIS / "favicon.ico")


@router.get("/media/logo.png")
def stamm_logo(request: Request):
    """Logo der Anmeldeseite: MEDIA_PATH/Logo.png (User-Entscheid 2026-12-07).

    Legacy-Rest von TB-19g: Die Anmeldemaske nutzt inzwischen den Pool-
    Selector ``/media/login-logo`` (Issue #25 — supersedet die
    Fixnamen-Verwendung aus 17dcdfb). Dieser Endpoint bleibt als
    Direktaufruf für die Legacy-Datei bestehen (404, wenn fehlend).
    """
    datei = Path(_settings_aus_app(request).media_path) / "Logo.png"
    if not datei.is_file():
        raise HTTPException(status_code=404, detail="Kein Logo hinterlegt")
    return FileResponse(datei)


@router.get("/media/login-logo")
def login_logo(request: Request):
    """Pool-Selector der Anmeldemaske (TB-19g, Issue #25) — ÖFFENTLICH.

    Wählt PRO REQUEST ein zufälliges Bild aus dem Logo-Pool (Magick-valide
    Bilddateien direkt im MEDIA_PATH-Root; Kern app/logo_pool). Rotation
    serverseitig OHNE Cache-Buster: Der Browser prüft per Conditional-GET —
    ETag (stark, inhaltsgeleitet) + ``Cache-Control: no-cache``; Matched
    If-None-Match, antwortet 304 ohne Bildtransfer. Leerer Pool (oder
    fehlender Stamm) → BLANK-Fallback: 200 mit 1×1-transparentem PNG,
    keine 404, kein zerbrochenes Icon.
    """
    media_path = _settings_aus_app(request).media_path
    fund = waehle_login_logo_daten(media_path)
    if fund is None:
        return Response(
            content=BLANK_PNG,
            media_type="image/png",
            headers={"Cache-Control": "no-cache"},
        )
    mime, daten = fund
    etag = etag_aus_daten(daten)
    if_none = request.headers.get("if-none-match", "")
    bekannte = {
        kondition.strip().removeprefix("W/").strip()
        for kondition in if_none.split(",")
    }
    if etag in bekannte:
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": "no-cache"},
        )
    return Response(
        content=daten,
        media_type=mime,
        headers={"ETag": etag, "Cache-Control": "no-cache"},
    )


@router.get("/", response_class=HTMLResponse)
def viewer(request: Request, conn=Depends(get_connection)):
    """Haupt-UI: Filmstreifen mit Drei-Zonen-Layout (ADR-0005).

    Statische URLs tragen den Inhalts-Hash (?v=…), damit Browser nach
    jedem Deploy frisches JS/CSS laden (Cache-Breaking, ADR-0008-Betrieb).

    TB-19a: panel_verfuegbar wird SERVERSEITIG aus der regulären Session
    (Gerätetoken-Cookie) bestimmt — true genau bei gültiger Session mit
    is_admin = 1. Nur dann rendert viewer.html den Panel-Button auf der
    Anmeldemaske (conditional render, kein FE-JS-Trick, W0.4).
    """
    sitzung = sitzung_aus_cookie(request, conn)
    panel_verfuegbar = sitzung is not None and bool(sitzung["is_admin"])
    # TB-26b (#31): dieselbe Sitzungsrolle (Quelle identisch zu /auth/me,
    # sitzung_aus_cookie-Join users.is_admin) steuert das Conditional-Render
    # der Ansichtsoption 'Nur Geloeschte' — kein zweites Rollenmodell.
    ist_admin = panel_verfuegbar
    # TB-28 (#34): dieselbe Sitzungsquelle steuert auch die Option
    # 'Nur private' — sichtbar für is_admin ODER Flag mark_private
    # (Admin-Bypass implizit, guards.py-Regel). Conditional-Render wie
    # TB-26b: rollfremde/anonyme Browser sehen die Option nie im HTML.
    filter_privat_verfuegbar = ist_admin or bool(
        sitzung is not None and sitzung["mark_private"])
    # TB-23a: html lang = Ergebnis der Resolver-Kette (bindend, Issue #26):
    # users.sprache > Accept-Language (q-Werte) > Fallback 'de'. Das FE
    # leitet die NACHZULADENDE Sprachdatei aus genau diesem lang ab.
    sprache = loese_sprache(
        sitzung["sprache"] if sitzung is not None else None,
        request.headers.get("accept-language"),
    )
    return vorlagen.TemplateResponse(
        request=request,
        name="viewer.html",
        context={
            "statik_v": statik_version(),
            # POLISH 0.8: zentrale Versionskonstante fürs Build-Badge.
            "app_version": APP_VERSION,
            "panel_verfuegbar": panel_verfuegbar,
            "ist_admin": ist_admin,
            "filter_privat_verfuegbar": filter_privat_verfuegbar,
            "sprache": sprache,
        },
    )


@router.get("/diagnose", response_class=HTMLResponse)
def diagnose():
    """Selbstauskunft des Browsers (nur für den Prototype, unbestritten nacktes HTML).

    Beantwortet: Kommt frisches HTML an? Greift JS? Was liefert /api/albums
    DURCH DIESEN BROWSER (mit dessen Cache) gesehen? Alles ohne externe
    Dateien – die Seite selbst ist der Messfühler.
    """
    return HTMLResponse(content="""<!doctype html>
<html lang="de"><meta charset="utf-8"><title>ICE-Diagnose</title>
<style>body{font-family:sans-serif;background:#111;color:#eee;padding:1rem}
td{padding:.3rem .6rem;border-bottom:1px solid #333}#tabelle td:first-child{color:#9aa}</style>
<h1>ICE-Browser-Diagnose</h1>
<table id="tabelle"></table>
<script>
const zeilen = [];
const melde = (k, v) => { zeilen.push([k, String(v)]);
  // Review-Befund: Roh-API-Texte (E-Mail, Gerätelabel, Albumnamen, UA) gehören
  // NICHT per innerHTML ins DOM (XSS-Vektor) — DOM-Knoten + textContent sind
  // kostenlos sicher.
  const tabelle = document.getElementById('tabelle');
  tabelle.replaceChildren(...zeilen.map(([a, b]) => {
    const tr = document.createElement('tr');
    const tdA = document.createElement('td'), tdB = document.createElement('td');
    tdA.textContent = a; tdB.textContent = b;
    tr.append(tdA, tdB);
    return tr;
  })); };

melde('JavaScript', 'aktiv');
melde('UA', navigator.userAgent);

// 1) Was meldet /auth/me durch den Browser-Cache?
fetch('/auth/me', {cache:'default'}).then(async r =>
  melde('/auth/me (Cache=Normal)', r.status + ' ' + (await r.text()).slice(0,60)))
.catch(e => melde('/auth/me', 'FEHLER ' + e));

// 2) Was meldet /api/albums normal?
fetch('/api/albums', {cache:'default'}).then(async r =>
  melde('/api/albums (Cache=Normal)', r.status + ' ' + (await r.text()).slice(0,80)))
.catch(e => melde('/api/albums', 'FEHLER ' + e));

// 3) Frisch erzworchenes / – enthält es das Build-Badge?
fetch('/', {cache:'reload'}).then(async r => {
  const t = await r.text();
  const m = t.match(/Build ([a-f0-9]+)/);
  melde("HTML '/' mit cache:reload", 'Badge: ' + (m ? m[1] : 'NICHT GEFUNDEN'));
}).catch(e => melde("HTML '/'", 'FEHLER ' + e));

// 4) Normales / (wie ein Klick auf die Startseite):
fetch('/', {cache:'default'}).then(async r => {
  const t = await r.text();
  const m = t.match(/Build ([a-f0-9]+)/);
  melde("HTML '/' normal", 'Badge: ' + (m ? m[1] : 'NICHT GEFUNDEN'));
}).catch(e => melde("HTML '/' normal", 'FEHLER ' + e));
</script>""")

@router.get("/impressum", response_class=HTMLResponse)
def impressum(request: Request):
    """Impressums-Stub (rechtlicher Mindestinhalt kommt mit TB-12)."""
    return vorlagen.TemplateResponse(request=request, name="impressum.html")
