"""Bildindex – API-Routen (TB-4, ADR-0006, SPEC 3.1/5).

Endpoints:
- GET  /api/albums                     → Albenliste mit Bildzahl
- GET  /api/albums/{name}/images       → gepagete Bilderliste (keine Thumbs,
                                         ADR-0006: Paging/Lazy Loading)
- GET  /api/images/{path_rel:path}     → Datei ausliefern (plain serving;
                                         kurzlebige signierte URLs = TB-5)
- POST /api/admin/rescan               → synchroner Scan+Ingest, Statistik

Pfadsicherheit: Es wird ausschliesslich ein exakter Treffer im Index
verwendet (path_rel = Schlüssel lt. ADR-0006). Index-Einträge entstehen
nur aus scan_images (relativ, POSIX, ohne '..'-Segmente); Werte mit
'..'/Absolut-Pfaden finden daher keinen Treffer und liefern 404 —
zusätzlich ist eine Defense-in-Depth-Prüfung gegen Path-Traversal
implementiert.
"""

import logging
import os
import sqlite3
from enum import Enum
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlite3 import Connection

from app.routes_auth import sitzung_aus_cookie

logger = logging.getLogger("ice.resilienz")

from app.catalog import (
    get_active_image,
    list_albums,
    list_all_images_page,
    list_deleted_images,
    list_images_page,
    restore_eintrag,
    soft_delete_pfad,
)
from app.config import Settings, load_config
from app.current_user import sichtkontext
from app.db import open_database
from app.medienstamm import Medienziele, guarded_rescan
from app.privacy import darf_bild_sehen

router = APIRouter(prefix="/api", tags=["Bildindex"])

#: page_size-Deckel laut Ticket (max 200), Default 50.
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 200


class AnsichtsFilter(str, Enum):
    """Validierte Enum der BACKEND-gefilterten Ansichtsfilter (#34, TB-28).

    'privat' = nur privat markierte Bilder (Einzelalbum + Quersicht).
    Unbekannte Werte lehnt FastAPI an der Query-Validation SAUBER mit
    422 ab — kein stiller Ignore (TB-28-Anforderung (d)); neue Modi
    kommen als weitere Mitglieder hierher, nicht als freie Strings.
    """

    privat = "privat"


def clamp_page_size(wert: int) -> int:
    """Gemeinsame Clamp-Semantik beider Listen-Endpoints (Album + Quersicht;
    Remediation 2026-12-07: statt des kopierten Kommentars in
    alle_bilder_quersicht UND album_bilder). Nur OBERGRENZE kappen — die
    Untergrenze (page_size >= 1) sichert bereits die FastAPI-Query-
    Validation (ge=1); der Meta-Wert zeigt den effektiven (geklemmten) Wert.
    """
    if wert > PAGE_SIZE_MAX:
        return PAGE_SIZE_MAX
    return wert

#: Canonical MIME-Types fuer die zugelassenen Foto-Extensions (SPEC 3.1).
_MIME_BY_EXTENSION = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def get_settings(request: Request) -> Settings:
    """Settings aus der App-Instanz nehmen (create_app hinterlegt sie dort)."""
    settings = getattr(request.app.state, "settings", None)
    return settings if settings is not None else load_config()


#: Ehrliches Caching (ADR-0006): Bildantworten nie als oeffentlich
#: cachebar deklarieren – private Ausblendung ist serverseitig, sofort
#: wirksam; absolute Tilgung aus fremden Caches ist nicht garantiert.
CACHE_HEADER = {"Cache-Control": "private, no-store"}


def _connection(settings: Settings = Depends(get_settings)) -> Iterator[Connection]:
    """Request-scoped SQLite-Verbindung (WAL), sauber geschlossen.

    TB-5: row_factory Row, damit die Cookie-Auflösung (current_user /
    routes_auth-Mechanik) spaltennamenweise greift; positionale Index-
    Zugriffe der Index-Funktionen funktionieren mit Row gleichermaßen.
    """
    conn = open_database(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _benutzer_name(request: Request, conn: Connection) -> str:
    """E-Mail des Cookienutzers für Logzwecke; 'anonym' ohne Session."""
    sitzung = sitzung_aus_cookie(request, conn)
    return sitzung["email"] if sitzung else "anonym"


def _medienstamm_oder_503(
    settings: Settings, nutzer: str, album: str
) -> None:
    """User-Entscheid 2026-12-07: Vor jedem Medienzugriff (auch vor dem
    Album-DropDown) prüfen, ob der Medienstamm existiert. Fehlt er,
    loggt das WARNING-Format 'MEDINSTAMM_FEHLT Nutzer=… Album=…' (Admin
    findet in journalctl Datum/Zeit direkt davor) und der Endpoint
    antwortet 503 — der Client bringt den Benutzer freundlich mit
    OK-Bestätigung 'ab'."""
    if os.path.isdir(settings.media_path):
        return
    logger.warning(
        "MEDINSTAMM_FEHLT Nutzer=%s Album=%r Medienpfad=%s",
        nutzer, album, settings.media_path,
    )
    raise HTTPException(
        status_code=503, detail="Medienstamm nicht erreichbar")


@router.get("/albums")
def alle_alben(
    request: Request,
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    """Alle Alben mit Bildzahl (TB-5: private Bilder differenziert gezählt)."""
    _medienstamm_oder_503(settings, _benutzer_name(request, conn), "-")
    betrachter_id, ist_admin = sichtkontext(request, conn)
    return list_albums(conn, betrachter_id=betrachter_id, ist_admin=ist_admin)


@router.get("/albums/{name}/images")
def album_bilder(
    name: str,
    request: Request,
    page: int = Query(default=1, ge=1, description="Seitennummer ab 1"),
    page_size: int = Query(
        default=PAGE_SIZE_DEFAULT, ge=1, description="Seitengroesse (max 200)"
    ),
    geloeschte: bool = Query(
        default=False,
        description="Admin-only: statt der aktiven Liste nur die weich "
        "geloeschten Eintraege des Albums (#30, TB-26a)",
    ),
    filter: AnsichtsFilter | None = Query(
        default=None,
        description="Backend-gefilterter Ansichtsmodus (#34, TB-28): "
        "'privat' = nur privat markierte Bilder; Unbekanntes -> 422.",
    ),
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Gepagete Bilderliste eines Albums; Seite hinter dem Ende -> leere Liste.

    TB-5: private Bilder erscheinen nur für Admin und Markierer.

    geloeschte=1 (#30, TB-26a): statt der aktiven Liste die weich
    geloeschten Eintraege DES Albums (path_rel + deleted_at + album),
    sortiert nach path_rel, bewusst ohne Pagination (typisch kleiner
    Bestand, Begruendung siehe catalog.list_deleted_images). NUR Admin:
    Nicht-Admins/anonyme Anfragen erhalten 404 — Konvention
    'Existenz nicht ratbar' (ADR-0006, wie beim Privat-Serve);
    TODO(i18n): Detail-Text (der String landet spaeter im FE-TEXTE-
    Objekt, tb23a zieht ihn — FE-Ausbau ist #31, hier bewusst
    backend-only, keine app/static-Aenderungen).

    Album gebunden, KEINE '%'-Semantik; Kombinierbarkeit mit der
    Quersicht (/api/images/all) ist in #30 nicht gefordert — die
    _quersicht_anfrage-Form gäbe ein analoges geloeschte-Verhalten
    spaeter frei (fuer #31 notiert).

    filter=privat (#34, TB-28): BACKEND-gefilterte Verengung der
    Sichtmenge auf privat markierte Bilder (catalog.PRIVAT_MARKIERT_
    FRAGMENT). Bewusst KEIN Rollen-Guard hier: die Sichtbarkeits-
    regeln der TB-5-Welt (ADR-0006) bleiben VORGELAGERT und unangetastet
    — ein rollfremder Aufrufer erhält maximal die LEERE Schnittmenge
    seiner (nicht vorhandenen) eigenen Marks, nie ein fremdes Bild;
    das FEATURE (Dropdown-Option) wird serverseitig gegated
    (routes_web, {%- if filter_privat_verfuegbar %}-Muster wie TB-26b).
    GATED an derselben Enum wie die Quersicht: unbekannter Wert → 422
    (Query-Validation), nicht stiller Ignore.
    """
    _medienstamm_oder_503(settings, _benutzer_name(request, conn), name)
    page_size = clamp_page_size(page_size)
    betrachter_id, ist_admin = sichtkontext(request, conn)
    if geloeschte:
        if not ist_admin:
            # TODO(i18n): Text hardcode-deutsch, Extraktion nach tb23a.
            raise HTTPException(
                status_code=404, detail="Nur Geloeschte: Admin-Vorbehalt")
        eintraege = list_deleted_images(conn, name)
        # #31 (TB-26b): REALE Datei-Existenz je Eintrag — Entscheidungs-
        # grundlage für den FE-Restore-Knopf ('Wiederherstellen' nur aktiv
        # bei realer Datei). Bewusst HIER statt HEAD-Probe gegen /api/
        # images: deren deleted_at-Rekord-Guard (#30) antwortet für soft-
        # gelöschte Einträge immer 404 — Datei-Existenz ist dort nicht
        # unterscheidbar (Serve-Guard als Bedrohung). Kosten: ein stat je
        # Eintrag, gleiche µs-Ebenen-Begründung wie der isdir-Check im
        # Serve. Der 503-Medienstamm-Fall ist VORHER (oben) abgefangen,
        # d.h. das Flag wird nie gegen einen toten Stamm ausgewertet.
        for eintrag in eintraege:
            datei = os.path.join(settings.media_path, *eintrag["path_rel"].split("/"))
            eintrag["datei_vorhanden"] = os.path.isfile(datei)
        return {
            "album": name,
            "geloeschte": True,
            "total": len(eintraege),
            "items": eintraege,
            "meta": {
                "modus": "geloeschte",
                "pagination": "keine (Begruendung: catalog."
                "list_deleted_images)",
            },
        }
    return list_images_page(
        conn,
        name,
        page,
        page_size,
        betrachter_id=betrachter_id,
        ist_admin=ist_admin,
        nur_privat=filter is not None and filter == AnsichtsFilter.privat,
    )


@router.get("/images/all")
def alle_bilder_quersicht(
    request: Request,
    page: int = Query(default=1, ge=1, description="Seitennummer ab 1"),
    page_size: int = Query(
        default=PAGE_SIZE_DEFAULT, ge=1, description="Seitengroesse (max 200)"
    ),
    filter: AnsichtsFilter | None = Query(
        default=None,
        description="Backend-gefilterter Ansichtsmodus (#34, TB-28): "
        "'privat' = nur privat markierte Bilder; Unbekanntes -> 422.",
    ),
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Quersicht 'Alle Alben' (TB-17): gepagete Bilderliste QUER ueber alle
    Alben, sortiert nach (album, path_rel); '#root' ausgenommen; Privat-
    bilder fuer Nicht-Berechtigte vollstaendig ausgeblendet (ADR-0006).

    filter=privat (#34, TB-28): dieselbe BACKEND-gefilterte Verengung wie
    im Einzelalbum-Endpoint (catalog.PRIVAT_MARKIERT_FRAGMENT) — Marken-
    rollen-Semantik und Abwaegung dort dokumentiert; Visibility bleibt
    vorgelagert, unbekannte Werte → 422.
    Bewusst EIGENER Endpoint statt '%'-Album-Konvention – eigene Semantik,
    sauber paginiert auch bei 20k+ Bildern. Meta dokumentiert den
    1000er-Deckel fuer ungegesehenen Kandidaten (siehe catalog.list_all_images_page).
    Muss VOR der {path_rel:path}-Catch-all-Route registriert stehen, damit
    '/api/images/all' dort nicht verschluckt wird.
    """
    _medienstamm_oder_503(settings, _benutzer_name(request, conn), "alle_alben")
    page_size = clamp_page_size(page_size)
    betrachter_id, ist_admin = sichtkontext(request, conn)
    return list_all_images_page(
        conn,
        page,
        page_size,
        betrachter_id=betrachter_id,
        ist_admin=ist_admin,
        nur_privat=filter is not None and filter == AnsichtsFilter.privat,
    )


@router.api_route("/images/{path_rel:path}", methods=["GET", "HEAD"])
def bilddatei(
    path_rel: str,
    request: Request,
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
):
    """Bild-Datei ausliefern; 404 bei fehlendem, unsicheren oder geloeschtem
    Eintrag.

    LAGENORDNUNG Serve-Guard (#30, TB-26a): Der deleted_at-REKORD-GUARD
    sitzt hier in der Gestalt von get_active_image (WHERE deleted_at
    IS NULL) — also NACH dem Medienstamm-Kontext des Requests und VOR
    jeglichem File-Access; die 503-Medienstamm-Behandlung (fehlender
    Stamm beim File-Check) bleibt davon UNVERÄNDERT vorgelagert
    veraenderungsfrei: ein fehlender Stamm antwortet weiter 503 ohne
    jede Mutation, waehrend ein soft-geloeschter EINTRAG 404 liefert,
    selbst wenn die Datei zufaellig physisch noch liegt (Beweis-Test
    tests/test_geloeschte_filter::
    test_serve_soft_geloeschtes_bild_liefert_404_rekordguard).

    TB-5 (ADR-0006, ehrliches Caching): Private Bilder liefern fuer
    Nicht-Berechtigte 404 STATT 403, damit deren Existenz nicht zu
    erraten ist. Alle Bildantworten tragen Cache-Control: private,
    no-store.
    """
    eintrag = get_active_image(conn, path_rel)
    if eintrag is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")

    betrachter_id, ist_admin = sichtkontext(request, conn)
    if not darf_bild_sehen(conn, eintrag["id"], betrachter_id, ist_admin):
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")

    if not _ist_pfadsicher(path_rel):
        raise HTTPException(status_code=404, detail="Ungueltiger Pfad")

    datei = os.path.join(settings.media_path, *path_rel.split("/"))
    if not os.path.isfile(datei):
        # User-Entscheid 2026-12-07: Hit einer fehlenden Datei beim Blättern
        # markiert den Eintrag SOFORT weich geloescht (self-healing statt
        # Holen der Leiche bei jedem Klick). Kosten der Prüfung: ein
        # einzelnes os.path.isdir = ein stat-Syscall (µs-Ebene), vernachlässigbar
        # gegen den Bild-Serve. Ist der MEDIENSTAMM verschwunden (LUKS
        # ausgemountet), wird NICHT massenweise geloescht, sondern 503
        # geliefert — der Client springt damit sofort in den Leerzustand.
        if os.path.isdir(settings.media_path):
            logger.warning(
                "DATEI_FEHLT_SOFTDELETE Nutzer=%s Album=%r Pfad=%r",
                _benutzer_name(request, conn), eintrag["album"], path_rel,
            )
            soft_delete_pfad(conn, path_rel)
            raise HTTPException(
                status_code=404, detail="Datei fehlt auf dem Datentraeger")
        logger.warning(
            "MEDINSTAMM_FEHLT Nutzer=%s Album=%r Medienpfad=%s (via Serve)",
            _benutzer_name(request, conn), eintrag["album"], settings.media_path,
        )
        raise HTTPException(
            status_code=503, detail="Medienstamm nicht erreichbar")

    extension = os.path.splitext(path_rel)[1].lower()
    media_type = _MIME_BY_EXTENSION.get(extension, "application/octet-stream")
    return FileResponse(datei, media_type=media_type, headers=CACHE_HEADER)


def _ist_pfadsicher(path_rel: str) -> bool:
    """Defense in Depth: kein '..', kein absoluter Pfad, keine Backslashes."""
    if not path_rel or path_rel.startswith("/") or "\\" in path_rel:
        return False
    teile = path_rel.split("/")
    if any(t in ("", ".", "..") for t in teile):
        return False
    return True


@router.post("/albums/{name}/restore/{path_rel:path}")
def bild_wiederherstellen(
    name: str,
    path_rel: str,
    request: Request,
    conn: Connection = Depends(_connection),
) -> dict:
    """Weich geloeschten Eintrag ID-ERHALTEND wiederherstellen (#31, TB-26b).

    Ort: Neben dem geloeschte=1-Endpoint (#30, TB-26a) im selben Router —
    gleiche Zielgruppe (Admin), gleiche Loesch-Semantik.

    Admin-Guard WIE DORT (S3): Nicht-Admins/anonyme Anfragen erhalten 404,
    Konvention 'Existenz nicht ratbar' (ADR-0006) — nicht 403.

    Rein Rekord-Ebene: catalog.restore_eintrag UPDATED deleted_at=NULL auf
    der bestehenden Zeile (kein Neuinsert) — favorites/private_marks/
    image_views haengen an images.id und ueberleben den Restore. KEIN
    File-Access: ist die Datei wirklich fort, stuft der erste Serve-Hit
    den Eintrag per bestehendem Self-Healing (bilddatei) erneut weich —
    zweistufige Selbstheilung bleibt unangetastet. Danach serviert das
    Bild wieder (AC 'Restore überlebt Serve-404').
    """
    betrachter_id, ist_admin = sichtkontext(request, conn)
    if not ist_admin:
        raise HTTPException(
            status_code=404, detail="Restore: Admin-Vorbehalt")
    if not _ist_pfadsicher(path_rel):
        raise HTTPException(status_code=404, detail="Ungueltiger Pfad")
    eintrag = restore_eintrag(conn, name, path_rel)
    if eintrag is None:
        raise HTTPException(
            status_code=404, detail="Eintrag nicht im geloeschten Index")
    logger.info(
        "RESTORE Nutzer=%s Album=%r Pfad=%r (id=%s)",
        _benutzer_name(request, conn), name, path_rel, eintrag["id"],
    )
    return {"restored": True, **eintrag}


@router.post("/admin/rescan")
def rescan(
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Synchroner Scan+Ingest; Statistik {added, updated, deleted_soft}.

    Laeuft komplett ueber den guarded_rescan-Kern (app.medienstamm,
    ADR-0012) — isdir-Guard bindend (kein Soft-Delete bei fehlendem
    Stamm), Statistik-Log RESCAN_STATISTIK auf ice.resilienz. Fehlt der
    Stamm (Kern Rueckgabe None), antwortet wie bisher 500, ohne dass
    etwas mutiert wäre.
    """
    statistik = guarded_rescan(
        Medienziele(media_path=settings.media_path, db_path=settings.db_path),
        "serve",
    )
    if statistik is None:
        raise HTTPException(
            status_code=500,
            detail=f"Bildstamm nicht erreichbar: {settings.media_path}",
        )
    return statistik
