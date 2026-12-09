"""Bildindex – Verzeichnis-Scan (TB-4, ADR-0004/ADR-0006, SPEC 3.1).

Der Scan ist ein einfacher rekursiver Verzeichnisdurchlauf (ADR-0006:
"simple Verzeichnisscan-Ingest reicht"): alle Fotodateien (jpg/jpeg/png/
gif/webp, case-insensitive) finden, Pfade relativ zum Bildstamm mit
POSIX-Slashes, sortiert. Keine Thumbnails, keine Videodateien (SPEC 3.1,
8).

Album-Regel (Glossar "Album"): Der Top-Level-VerzeichnisNAME unterhalb
des Bildstamms ist das Album. Dateien direkt im Stamm haben kein Album;
fuer sie wird das Pseudoalbum "#root" verwendet – Entscheidung
dokumentiert: ein leeres Album '' waere in Pfadparametern der API
(/api/albums/{name}/images) nicht adressierbar, "#root" schon
(%23-urlencoded) und kollidiert praktisch nie mit echten
Verzeichnisnamen.
"""

import os

#: Zulaessige Foto-Extensions laut SPEC 3.1 ("nur Fotos"), kleingeschrieben.
#: #40 (Welle 6b, Block 3): .heic/.heif kam dazu — die iPhone-Imports
#: muessen in den Scan/Ingest gelangen, damit der Nachtlauf die
#: HEIC-JPG-Zwillings-Pipeline (app/heic_zwilling.py) fahren kann.
_IMAGE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif",
})

#: Pseudoalbum fuer Dateien direkt im Bildstamm (siehe Modul-Docstring).
ROOT_ALBUM = "#root"


def album_of(path_rel: str) -> str:
    """Albumname aus rel. Pfad: erste Komponente; Stamm-Dateien -> '#root'."""
    parts = path_rel.split("/")
    if len(parts) <= 1:
        return ROOT_ALBUM
    return parts[0]


def scan_images(root: str) -> list[str]:
    """Rekursives Listing aller Bilddateien unter root.

    Rueckgabe: Pfade relativ zu root, POSIX-Slashes ('/'), sortiert.
    Nicht-Foto-Dateien (undated Extensions, anderen Typs) werden ignoriert.
    """
    gefunden: list[str] = []
    for ordner, _unterordner, dateien in os.walk(root):
        for name in dateien:
            if os.path.splitext(name)[1].lower() not in _IMAGE_EXTENSIONS:
                continue
            voll = os.path.join(ordner, name)
            rel = os.path.relpath(voll, root).replace(os.sep, "/")
            gefunden.append(rel)
    return sorted(gefunden)
