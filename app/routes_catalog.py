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
from pydantic import BaseModel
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
from app.guards import require_download, require_edit_description
from app.heic_zwilling import finde_zwilling_datei, ist_heic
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


class DownloadVariante(str, Enum):
    """#40 Teil 2: mögliche Dateivarianten beim Download eines Zwillings-
    trägers. Bewusst dieselbe Enum-Mechanik wie AnsichtsFilter: unbekannte
    Werte lehnt FastAPI an der Query-Validation SAUBER mit 422 ab."""

    jpg = "jpg"
    heic = "heic"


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


@router.get("/images/{path_rel:path}/download")
def bild_download(
    path_rel: str,
    request: Request,
    variante: DownloadVariante | None = Query(
        default=None,
        description="Gewaehlte Dateivariante bei Vorhandensein eines "
        "HEIC-JPG-Zwillings (#40); ohne Zwilling ohne Wirkung.",
    ),
    benutzer: sqlite3.Row = Depends(require_download),
    conn: Connection = Depends(_connection),
    settings: Settings = Depends(get_settings),
):
    """#40 Teil 2: Bilddatei als DOWNLOAD streamen (Desktop-Pfad hinter
    dem download-Flag; der mobile Teilen-Pfad (C) holt dieselben Bytes
    per Blob-Abfrage hierher und fischt sie in navigator.share).

    ROUTENLAGE: bewusst VOR der Catch-all (bilddatei) registriert — der
    {path_rel:path}-Matcher schluckte sonst das Suffix '/download' in den
    Bilddateipfad (gleiche Registratur wie /api/images/all oben).

    GUARD- und ABWEISUNGSLAGEN geordnet: require_download löst 401 (kein/
    ungültiges Gerätetoken) bzw. 403 (Flag = 0, Admin-Bypass ADR-0003)
    NOCH vor jedem Indexzugriff; danach 404 'Existenz nicht ratbar'
    (unbekannter/soft-gelöschter Pfad, Pfadunsicherheit) und —
    ADR-0006-Identität wie im Serve — der PRIVATE 404 via
    darf_bild_sehen: ein download-berechtigter Nutzer darf nur
    herunterladen, was er sehen darf. Bewusst OHNE den Self-Healing-
    Zweig des Serve: Downloads mutieren nicht — eine fehlende Datei
    bleibt ein schlichter 404; das weiche Löschen ist Sache der
    Ansicht-Hits.

    VARIANTENVERTRAG: variante=jpg|heic wirkt NUR bei has_jpg_zwilling=1
    UND HEIC-Original (jpg -> Zwillingsdatei, heic -> Original); ohne
    Zwilling streamt jeder Aufruf (auch mit Variante) DIE EINE Datei des
    Eintrags — der FE-Varianten-Dialog fragt ohnehin nur bei Zwilling
    (ShareLogik.varianteFuer), der Originalname der einzigen Datei ist
    die einzige wahre Antwort. Flag=1 aber Zwillingsdatei von der Platte
    fort: ehrlicher Rückfall auf das Original (finde_zwilling_datei ->
    None) — die Platte ist die Wahrheit, nicht der Flag allein.

    STREAMING: Der Austreiber ist GENAU derselbe FileResponse-Mechanismus
    wie beim Medien-Serve (kein zweiter Streaming-Weg — der Reuse-Auftrag
    des Tickets): Content-Length exakt und Range-Anforderungen (206 +
    Content-Range) liefert Starlettes FileResponse; die Anhangsemantik
    kommt aus dem filename-Parameter (Content-Disposition: attachment mit
    dem NAMEN DER AUSGELIEFERTEN Datei — Zwilling => IMG_0001.jpg,
    Original => IMG_0001.heic). CACHE_HEADER wie immer: private, no-store
    (Privat-Sichtbarkeit ist serverseitig, sofort wirksam).
    """
    eintrag = get_active_image(conn, path_rel)
    if eintrag is None:
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")

    if not darf_bild_sehen(
        conn, eintrag["id"], benutzer["id"], bool(benutzer["is_admin"])
    ):
        raise HTTPException(status_code=404, detail="Bild nicht im aktiven Index")

    if not _ist_pfadsicher(path_rel):
        raise HTTPException(status_code=404, detail="Ungueltiger Pfad")

    zwilling_datei = None
    if (
        variante is DownloadVariante.jpg
        and eintrag["has_jpg_zwilling"]
        and ist_heic(path_rel)
    ):
        zwilling_datei = finde_zwilling_datei(path_rel, settings.media_path)

    datei = os.path.join(settings.media_path, *path_rel.split("/"))
    ausgeliefert = zwilling_datei or datei
    if not os.path.isfile(ausgeliefert):
        raise HTTPException(status_code=404, detail="Datei fehlt auf dem Datentraeger")

    if zwilling_datei:
        media_type = "image/jpeg"
    else:
        extension = os.path.splitext(path_rel)[1].lower()
        if extension in (".heic", ".heif"):
            # iOS-Web-Share nimmt Files nur mit echtem MIME an — ein HEIC als
            # octet-stream würde navigator.share jedes Mal ablehnen. Die
            # ANZEIGE bleibt bewusst beim octet-stream (Renderfähigkeit
            # variiert je Browser; angezeigt wird ohnehin der JPG-Zwilling).
            media_type = "image/heic"
        else:
            media_type = _MIME_BY_EXTENSION.get(extension, "application/octet-stream")
    return FileResponse(
        ausgeliefert,
        media_type=media_type,
        filename=os.path.basename(ausgeliefert),
        headers=CACHE_HEADER,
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

    #40 Teil 2 (Wahl des Mapping-Ortes, im Commit begruendet): Die
    ZWILLINGS-ANZEIGEN-Zuordnung sitzt hier am SERVE-PFAD — nicht im
    Katalog-Listing. Gruende: (1) Filmstreifen (Nachbarn + Mitte)
    beziehen ihre Bild-URLs exklusiv aus bildUrl(item.path_rel); eine
    Serve-Schere lasst ALLE Anzeigeorte ohne JEDE FE-Aenderung und
    ohne jeden zweiten URL-Zweig auf den Zwilling laufen, waehrend
    Metadaten/Aktionen (seen/favorit/drehe) weiter am path_rel
    haengen. (2) Cache-Buster- und Reload-Mechanik bleiben UNVERAENDERT
    gueltig — dieselbe URL, nur die servierten Bytes sind JPG. (3) Das
    HEIC bleibt Datei-Source-of-Truth: auf Platte/DB wird nichts
    angeruehrt; der gedachte Weg zum ORIGINAL ist der Download-Pfad
    (variante=heic, bild_download). Thumbnails existieren im System
    nicht (SPEC 3.1, scan_images) — der Filmstreifen laeuft direkt
    ueber /api/images, damit zielt der Mapping-Greifer auch auf
    kuenftige Anzeigeorte (etwa Thumbs) am selben Serve-Pfad.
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

    # #40 Teil 2: ANZEIGE-Shortcut auf den JPG-Zwilling — nach allen
    # Guards, VOR dem Rückgabe-FileResponse; fehlt die Zwillingsdatei,
    # fällt die Suche None-liefernd auf das Original durch.
    if eintrag["has_jpg_zwilling"] and ist_heic(path_rel):
        zwilling_datei = finde_zwilling_datei(path_rel, settings.media_path)
        if zwilling_datei:
            return FileResponse(
                zwilling_datei, media_type="image/jpeg", headers=CACHE_HEADER
            )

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


# ── TB-10: Beschreibung erfassen (User-Finding 10.12., F1) ───────────────

#: Deckel der freien Beschreibung (Zeichen). Präventiver Riegel gegen
#: plausible-Spoof-Bodies mit Megabyte-Text; 2000 sind weit über jeder
#: sinnvollen Bildunterschrift.
BESCHREIBUNG_DECKEL: int = 2000


class BeschreibungIn(BaseModel):
    """Body von POST .../beschreibung. Leer/Weißraum nach Trim = löschen."""

    text: str = ""


@router.post("/images/{path_rel:path}/beschreibung")
def setze_beschreibung(
    path_rel: str,
    nutzlast: BeschreibungIn,
    conn: Connection = Depends(_connection),
    sitzung=Depends(require_edit_description),  # 401/403 VOR Validierung
) -> dict:
    """Setzt/löscht die Beschreibung eines aktiven Bildes (TB-10).

    Reiner DB-Schrieb (KEIN Dateisystem/EXIF); Contract:
    trim; NUR Weißraum → NULL ('leer = löschen', Muster wie die
    signalnummer-Abmeldung); > BESCHREIBUNG_DECKEL → 422 BEVOR
    geschrieben wird; unbekanntes/weich gelöschtes Bild → 404.
    Antwort {ok, beschreibung} mit dem PERSISTIERTEN Wert.
    """
    text = nutzlast.text.strip()
    if len(text) > BESCHREIBUNG_DECKEL:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Beschreibung zu lang (max {BESCHREIBUNG_DECKEL} Zeichen)"
            ),
        )

    wert: str | None = text if text else None
    cursor = conn.execute(
        "UPDATE images SET beschreibung = ?"
        " WHERE path_rel = ? AND deleted_at IS NULL",
        (wert, path_rel),
    )
    if cursor.rowcount != 1:
        conn.rollback()
        raise HTTPException(
            status_code=404, detail="Bild nicht im aktiven Index"
        )
    conn.commit()
    return {"ok": True, "beschreibung": wert}
