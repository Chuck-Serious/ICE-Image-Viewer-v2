"""HEIC-JPG-Zwilling-Pipeline (Issue #40, Welle 6b, Block 3).

Bindende Grilling-Entscheidung (09.12., Ticketkommentar): kuenftige
iPhone-Imports konvertiert der Nachtlauf SELBST — pillow-heif im
Python-Prozess (KEIN heif-convert-Subprozess). Der Zwilling traegt
denselben Basisnamen und liegt NEBEN dem Original (IMG_0001.heic ->
IMG_0001.jpg); Zwillings-ERKENNUNG ist case-insensitive (IMG_0001.HEIC
findet auch img_0001.jpg / ALT_0003.JPEG; .jpeg-Zwillinge gelten
ebenfalls). Das EXIF des HEICS (insb. DateTimeOriginal) wandert in den
Zwilling, damit der Datums-Sync (#41, spaeter) dort weiterarbeiten
kann.

Phasenlage (NB: Strukturvertrag #43a/#37 wird NICHT beruehrt): Die
Konvertierung dekodiert/encodiert Pixel — TEURE Dateiarbeit wie die
exiftool-Lesung, darum bewusst IN DER LESERPHASE des Ingest (draussen
von jeder Schreibtx); die Flag-Schreibung passiert in der
Schreibphase. Der Modulkopf dokumentiert hier nur das DATEIRELEVANTE
(Detect/Convert/EXIF-Transfer); die Zaehler-Durchleitung liegt bei
app.catalog.ingest / app.medienstamm.

Fehlervertrag (Ticket-Point c): eine fehlschlagende Konvertierung
(Korruption, exiftool-Ausfall) wird vom Rufer als zwillinge_fehler
gezaehlt und reisst den Scan-Durchlauf NICHT ab; ein halbgarer
Zwilling wird geraeumt, damit der naechste Nachtlauf sauber wiederholt.

Rollentrennung (Review-Fix #40): Der KONVERTIERER ist pillow-heif
(im Python-Prozess, binaerfrei); die Datumsuebernahme braucht
dagegen exiftool. Fehlt das Binary, konvertiert der Nachtlauf
TROTZDEM — bewusst OHNE EXIF-Transfer (Degradation, Warnung
ZWILLING_OHNE_EXIFTOOL); scheitert die DatumLESUNG, springt der
Rueckfall auf das Bestands-Aufnahmedatum der DB-Zeile. Details:
app.catalog.ingest, Phase 1b.
"""

import os
from datetime import datetime

#: Akzeptierte Zwillings-Extensions (Ticket: .jpg und .jpeg, case-
#: insensitive); erkennen tun wir auf dem CASEFOLD-Tag des Index.
_ZWILLING_EXTENSIONS = (".jpg", ".jpeg")

#: HEIC-Erweiterungen, die den Konvertierer triggern (iPhone: .heic;
#: pillow-heif speicherbar: .heif beiderlei).
_HEIC_EXTENSIONS = frozenset({".heic", ".heif"})

#: Namensschema des erzeugten Zwillings: derselbe Basisname, kleines
#: .jpg (Ticket-Beispiel IMG_0001.heic -> IMG_0001.jpg).
ZWILLING_SUFFIX = ".jpg"

_OPENER_REGISTRIERT = False


def _registriere_heif_opener() -> None:
    """registriert den HEIF-Opener GENAU EINMAL pro Prozess (lazy):
    Importkosten (und die Abhaengigkeit selbst) fallen erst an, wenn
    tatsaechlich konvertiert wird."""
    global _OPENER_REGISTRIERT
    if _OPENER_REGISTRIERT:
        return
    from pillow_heif import register_heif_opener

    register_heif_opener()
    _OPENER_REGISTRIERT = True


def ist_heic(path_rel: str) -> bool:
    """Träger Pfad ein HEIC-/HEIF-Bild? (Case-insensitive Extension.)"""
    _, extension = os.path.splitext(path_rel)
    return extension.lower() in _HEIC_EXTENSIONS


def zwilling_schluessel(path_rel: str) -> tuple[str, str]:
    """Zwillingsvergleichsschluessel (case-insensitive Erkennung):
    (Ordnerteil, basisname-OHNE Extension), beide casefoldet. POSIX-
    Slashes, wie der Scan sie liefert — Decomposition bewusst ueber
    rsplit, damit Windows-Reste egal sind."""
    ortner, _, name = path_rel.rpartition("/")
    stamm = name.rsplit(".", 1)[0]
    return (ortner.casefold(), stamm.casefold())


def bilde_zwilling_index(
    pfade: list[str],
) -> dict[tuple[str, str], str]:
    """Index case-equivalenter JPG-Zwillingkandidaten aus dem Scan.

    Mapping (Ordnerteil, Basisname)-casefold -> Pfad des ERSTEN
    Kandidaten (Scan liefert sortiert, also deterministisch: bei
    Dubletten foo.jpg/foo.jpeg gewinnt der alphabetisch erste).
    """
    index: dict[tuple[str, str], str] = {}
    for pfad in sorted(pfade):
        _, extension = os.path.splitext(pfad)
        if extension.lower() not in _ZWILLING_EXTENSIONS:
            continue
        schluessel = zwilling_schluessel(pfad)
        index.setdefault(schluessel, pfad)
    return index


def finde_zwilling_datei(pfad_rel: str, medien_stamm: str) -> str | None:
    """#40 Teil 2: Findet die JPG-Zwillingsdatei eines HEIC auf der Platte.

    Vertrag wie die Registrierung im Ingest (bilde_zwilling_index): derselbe
    Ordner, derselbe Basisname case-insensitive, .jpg/.jpeg. Zwei Stufen:
    (1) die zwei kanonischen Kandidaten 'basis.jpg' / 'basis.jpeg' (Standard-
    fall IMG_0001.heic -> IMG_0001.jpg, ein stat statt eines Verzeichnisgangs),
    (2) ein begrenzter Directory-Scan mit casefold-Vergleich (die Registrierung
    erlaubt Schreibvarianten wie IMG_0001.HEIC neben img_0001.JPG). KEIN Fund
    -> None; Dateisystem-Ausnahmen gelten als 'kein Fund' — die Anzeige fällt
    dann ehrlich auf das Original zurück (Platte ist die Wahrheit, nicht der
    Flag allein).
    """
    ortner, _, name = pfad_rel.rpartition("/")
    stamm = name.rsplit(".", 1)[0]
    basis_ordner = (
        os.path.join(medien_stamm, *ortner.split("/")) if ortner else medien_stamm
    )
    for suffix in (".jpg", ".jpeg"):
        kandidat = os.path.join(basis_ordner, stamm + suffix)
        if os.path.isfile(kandidat):
            return kandidat
    try:
        verzeichnis = os.scandir(basis_ordner)
    except OSError:
        return None
    with verzeichnis:
        for eintrag in verzeichnis:
            basisname, extension = os.path.splitext(eintrag.name)
            if extension.lower() not in _ZWILLING_EXTENSIONS:
                continue
            if basisname.casefold() != stamm.casefold():
                continue
            try:
                if eintrag.is_file():
                    return eintrag.path
            except OSError:
                continue
    return None


def konvertiere_zu_jpg(quelle: str, ziel: str) -> None:
    """Dekodiert das HEIC und schreibt den JPG-Zwilling (bindendes
    pillow-heif im Python-Prozess, KEIN Subprozess).

    Sichtet Halbtransparenz (RGBA/P) nach RGB um — ein Zwilling ohne
    Alphakanal ist das JPG-Kontrakt. MISSERFOLG WIRFT: jede Ausnahme
    wandert unverändert zum Rufer (Zähler zwillinge_fehler), dabei
    wird ein evtl. halbgares Ziel geräumt — kein Schrott-Zwilling
    bleibt liegen, der Nachtlauf wiederholt sauber.
    """
    _registriere_heif_opener()
    from PIL import Image

    try:
        with Image.open(quelle) as bild:
            if bild.mode not in ("RGB", "L"):
                bild = bild.convert("RGB")
            bild.save(ziel, format="JPEG")
    except Exception:
        try:
            os.remove(ziel)
        except OSError:
            pass
        raise


def uebernimme_datetime_original(ziel: str, aufnahme_iso: str) -> None:
    """Traegt das DateTimeOriginal des Eltern-HEIC in den Zwilling ein.

    ``aufnahme_iso`` ist der bekannte ISO-8601-Ordner des #37-Ingest-
    Kreises (aufgenommen-Spalte); exiftool setzt DateTimeOriginal UND
    CreateDate konsistent (ADR-0004-Wrapper set_datetime_original),
    damit der Datums-Sync (#41) am Zwilling weiterarbeiten kann.
    """
    from app.exif_ops import set_datetime_original

    set_datetime_original(ziel, datetime.fromisoformat(aufnahme_iso))
