"""Logo-Pool (TB-19g, Issue #25): Bilddateien DIREKT im MEDIA_PATH-Root.

Der Pool ist KEIN Katalogbestandteil: Die Anmeldemaske wählt pro
Seitenladung ein Bild aus den Bildern im Root (#root-Pool; superseded
den Fixnamen ``Logo.png`` aus 17dcdfb). Dieser Kern

- erkennt Bilder ausschließlich per MAGIC BYTE (png/jpg/webp), nie per
  Extension — ''.png''-benamste Textdateien sind keine Pool-Bilder;
- normalisiert Upload-Dateinamen serverseitig (safe charset) und löst
  Kollisionen per Suffix, statt zu überschreiben;
- löscht ECHT (Trash-frei). Dass Upload/Delete in die App-Logik
  kommen, ist Sache des inotify-Medien-Watchers (ADR-0012) — hier
  gibt es bewusst KEINEN Direktscan und KEINEN Rescan-Aufruf;
- löst den Medienstamm ausschließlich über ``app.medienstamm.medien_root``
  auf (keine Pfadverkettung in den Routen); fehlt der Stamm, antworten
  die Routen 503 (Medienstamm-Konvention, kein mkdir-Gegengift).

Größen-Grenze: ≤ 5 MB pro Datei (Issue-AC). Die Routen dieses Kerns
stehen in app/routes_admin.py (logo_router, Guard 401/403) sowie als
ÖFFENTLICHER Selector GET /media/login-logo in app/routes_web.py.
"""

import base64
import hashlib
import random
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from app.medienstamm import medien_root

#: Größen-Grenze des Pools (bindend, Issue #25): 5 MiB.
MAX_LOGO_GROESSE = 5 * 1024 * 1024

#: BLANK-Fallback des Login-Selectors, falls der Pool leer ist (1×1
#: transparentes PNG — die Anmeldemaske blendet per onerror aus/onload
#: zeigt schlicht nichts Sichtbares).
_BLANK_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
BLANK_PNG: bytes = base64.b64decode(_BLANK_PNG_BASE64)

#: Safe-Charset der serverseitigen Normalisierung: Buchstaben, Ziffern,
#: Punkt, Unterstrich, Bindestrich; alles andere wird zu '_' zusammengefasst.
_UNSAFE_ZEICHEN = re.compile(r"[^A-Za-z0-9._-]+")


def bild_mime(daten: bytes) -> str | None:
    """Bildtyp PER MAGIC BYTE bestimmen (nie per Extension): png/jpg/webp
    oder None, wenn der Inhalt keines davon ist."""
    if daten.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if daten.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(daten) >= 12 and daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
        return "image/webp"
    return None


def etag_aus_daten(daten: bytes) -> str:
    """Starker ETag über dem Bildinhalt (Selector-Rotation ohne
    Cache-Buster: Browser prüfen per Conditional-GET, 304 sparen Transfer)."""
    digest = hashlib.sha256(daten).hexdigest()[:20]
    return f'"logo-{digest}"'


# ─────────────────────── Pool: Listing / Upload / Delete ────────────────────


def _stamm_oder_503(media_path: str) -> Path:
    """Medienstamm-Resolution über den gemeinsamen Helfer; fehlt der
    Stamm → 503 (gleiche Konvention wie Serve/Rescan-Pfade)."""
    stamm = medien_root(media_path)
    if stamm is None:
        raise HTTPException(
            status_code=503, detail="Medienstamm nicht erreichbar")
    return stamm


def _magickopf(datei: Path) -> str | None:
    """Liest genug Bytes für alle drei Magics und bestimmt den Typ; Fehler
    (verlorene Races mit Watcher/Scanner) werden als 'kein Bild' gelesen."""
    try:
        with datei.open("rb") as handle:
            kopf = handle.read(12)
    except OSError:
        return None
    return bild_mime(kopf)


def normalisiere_dateinamen(roh: str, vergeben: set[str]) -> str:
    """Serverseitiger safe-charset-Name aus einem Client-Dateinamen.

    Ordnerkomponenten werden abgestreift, unsichere Zeichen zu '_'
    zusammengefaltet, Randpunkte/Leerraum entfernt; bei leerem Rest gilt
    'logo'. Kollisionen mit ``vergeben`` bekommen ein Suffix VOR der
    Extension (-2, -3, …), nie wird eine bestehende Datei überschrieben.
    """
    basis = roh.replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE_ZEICHEN.sub("_", basis).strip("._ ")
    if not name:
        name = "logo"
    if name.lower() not in {v.lower() for v in vergeben}:
        return name

    stamm, punkt, extension = name.rpartition(".")
    if not punkt:
        stamm, extension = name, ""
    nummer = 2
    while True:
        kandidat = f"{stamm}-{nummer}.{extension}" if extension \
            else f"{stamm}-{nummer}"
        if kandidat.lower() not in {v.lower() for v in vergeben}:
            return kandidat
        nummer += 1


def pool_auflistung(media_path: str) -> list[dict]:
    """Alle Magick-validen Bilder DIREKT im Root — Unterordner, Nicht-
    Bilder und Systemschrott bleiben unsichtbar. Einträge: name, mime,
    groesse (Bytes), geaendert (ISO-UTC). Deterministisch nach Name."""
    stamm = _stamm_oder_503(media_path)
    eintraege: list[dict] = []
    for datei in stamm.iterdir():
        if not datei.is_file():
            continue
        mime = _magickopf(datei)
        if mime is None:
            continue
        try:
            staat = datei.stat()
        except OSError:
            continue
        eintraege.append({
            "name": datei.name,
            "mime": mime,
            "groesse": staat.st_size,
            "geaendert": datetime.fromtimestamp(
                staat.st_mtime, tz=timezone.utc).isoformat(),
        })
    eintraege.sort(key=lambda e: e["name"].lower())
    return eintraege


def speichere_logo(media_path: str, roh_name: str, daten: bytes) -> str:
    """Validiert (≤ 5 MB → 413, Magic-Byte → 415), normalisiert den Namen
    und schreibt die Datei ECHT in den Root. Rückgabe: finaler Name."""
    if not daten:
        raise HTTPException(status_code=422, detail="Leerer Upload")
    if len(daten) > MAX_LOGO_GROESSE:
        raise HTTPException(
            status_code=413,
            detail="Datei zu groß (Maximum: 5 MB)")
    if bild_mime(daten) is None:
        raise HTTPException(
            status_code=415,
            detail="Nur PNG/JPG/WebP-Bilder (Magic-Byte-Prüfung)")

    stamm = _stamm_oder_503(media_path)
    vergeben = {datei.name for datei in stamm.iterdir()}
    name = normalisiere_dateinamen(roh_name or "", vergeben)
    (stamm / name).write_bytes(daten)  # normalisierter Name: keine Slashes
    return name


def loesche_logo(media_path: str, name: str) -> None:
    """ECHTES Löschen einer Pool-Datei (Trash-frei). Nur Namen, die
    tatsächlich direkt im Root als Bild liegen; alles andere (inklusive
    Pfad-Traversal) → 404. Kein Rescan, kein Soft-Delete: Katalog Folgen
    regelt der inotify-Watcher (ADR-0012)."""
    stamm = _stamm_oder_503(media_path)
    ziel = stamm / name
    # Sicherheitsgurt: Ziel MUSS direkt im Root liegen (kein Traversal in
    # Unteralben), und es MUSS ein Magick-valides Pool-Bild sein:
    if (Path(name).name != name or ziel.parent != stamm
            or not ziel.is_file() or _magickopf(ziel) is None):
        raise HTTPException(status_code=404, detail="Logo nicht gefunden")
    ziel.unlink()


# ───────────────────── Login-Selector (öffentlicher Endpoint) ───────────────


def waehle_login_logo_daten(media_path: str) -> tuple[str, bytes] | None:
    """Zufalls-Pick aus dem Pool als (mime, daten); ``None``, wenn kein
    Stamm oder ein leerer Pool besteht (→ BLANK-Fallback der Route).

    Jede Seitenladung der Anmeldemaske rotationiert serverseitig — der
    Browser kennt keinen Cache-Buster, Conditional-GET über den ETag
    besorgt die 304 ( siehe routes_web.login_logo).
    """
    stamm = medien_root(media_path)
    if stamm is None:
        return None
    try:
        kandidaten = [
            datei for datei in stamm.iterdir()
            if datei.is_file() and _magickopf(datei) is not None
        ]
    except OSError:
        return None
    if not kandidaten:
        return None
    datei = random.choice(kandidaten)
    try:
        daten = datei.read_bytes()
    except OSError:
        return None
    mime = bild_mime(daten)  # race-sicher aus dem VOLLSTÄNDIGEN Inhalt
    if mime is None:
        return None
    return mime, daten


__all__ = [
    "BLANK_PNG",
    "MAX_LOGO_GROESSE",
    "bild_mime",
    "etag_aus_daten",
    "loesche_logo",
    "normalisiere_dateinamen",
    "pool_auflistung",
    "speichere_logo",
    "waehle_login_logo_daten",
]
