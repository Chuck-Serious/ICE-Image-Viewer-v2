"""EXIF-Subprocess-Wrapper (TB-7, ADR-0004).

exiftool laeuft als Argumentliste (nie als Shell-String) mit festem
Timeout; non-zero-Exit wird zu einem RuntimeError mit stderr-Auszug.
Zu veraendernde Operationen nutzen -overwrite_original (ADR-0004:
keine Sicherungskopien, die Originaldatei ist Quelle der Wahrheit).

Legacy-Referenz v0.1 (legacy/app.py): identische exiftool-Wertnotation
('Rotate 90 CW' etc.) und Aufruflistenform – hier nur zusammengefasst
und abgehaertet (Validation, Timeout, Fehlermeldung).
"""

import shutil
import subprocess
from datetime import datetime

#: Hartes Limit pro exiftool-Aufruf (Sekunden); Netz-Dateisysteme sollen
#: nicht ewig haengen, Fehler sind UI-sichtbar (ADR-0004).
EXIFTOOL_TIMEOUT_S = 10

#: Erlaubte EXIF-Orientation-Werte in exiftool-Notation (Glossar
#: "Orientation"; identisch zur Legacy-Rotation in legacy/app.py).
ORIENTATIONS = (
    "Horizontal (normal)",
    "Rotate 90 CW",
    "Rotate 180",
    "Rotate 270 CW",
)

#: exiftool-Datumsnotation: Doppelpunkte im Datumsteil (Ticketvorgabe).
DATUMSFORMAT = "%Y:%m:%d %H:%M:%S"

_STDERR_AUSZUG_ZEICHEN = 200


def exiftool_da() -> bool:
    """Ist exiftool installiert? (Skip-Pfad in Tests/Betriebs-Precheck.)"""
    return shutil.which("exiftool") is not None


def _lauf(argumente: list[str], timeout: int = EXIFTOOL_TIMEOUT_S) -> str:
    """Führt exiftool aus (Argumentliste + Timeout) und gibt stdout zurueck.

    Non-zero-Exit → RuntimeError mit stderr-Auszug; Timeout überschritten
    wandert in dieselbe Ausnahme, damit die Routen genau eine Fehlerstelle
    behandeln muessen (ADR-0004: Fehler UI-sichtbar).
    """
    try:
        ergebnis = subprocess.run(
            argumente, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as zeit_ueber:
        raise RuntimeError(
            f"exiftool-Timeout nach {timeout}s: {' '.join(argumente)}"
        ) from zeit_ueber
    if ergebnis.returncode != 0:
        fehler = (ergebnis.stderr or "").strip()[:_STDERR_AUSZUG_ZEICHEN]
        raise RuntimeError(
            f"exiftool fehlgeschlagen (rc={ergebnis.returncode}): {fehler}"
        )
    return ergebnis.stdout


def _parse_orientation_stdout(stdout: str) -> str | None:
    """Zieht den Orientation-Wert aus exiftool-'-s'-Ausgabe (oder None)."""
    for zeile in stdout.splitlines():
        schluessel, trenner, wert = zeile.partition(":")
        if schluessel.strip() == "Orientation" and trenner:
            gefunden = wert.strip()
            if gefunden:
                return gefunden
    return None


def get_orientation(pfad: str) -> str | None:
    """Aktuellen EXIF-Orientation-Wert der Datei (None: Tag fehlt)."""
    stdout = _lauf(["exiftool", "-s", "-Orientation", str(pfad)])
    return _parse_orientation_stdout(stdout)


def get_datetime_original(pfad: str) -> str | None:
    """Liest DateTimeOriginal (TB-7b #37) und liefert ISO-8601 (naiv).

    Ingest-Seam des Aufnahmedatum-Readouts: einmal je Datei beim
    Ingest, nie im Streifenladeverkehr. Format der Lesung ist die
    exiftool-Notation (DATUMSFORMAT); degenerierte Werte (Monat 00,
    Rest-Inhalte wie Zeitzonen-Suffixe ohne Formatpassung) -> None —
    kein Wert ist besser als ein falscher, der Nacht-Rescan versucht
    NULLs ohnehin wieder aufzufüllen.
    """
    stdout = _lauf(["exiftool", "-s", "-DateTimeOriginal", str(pfad)])
    for zeile in stdout.splitlines():
        schluessel, trenner, wert = zeile.partition(":")
        if schluessel.strip() != "DateTimeOriginal" or not trenner:
            continue
        fund = wert.strip()
        if not fund:
            return None
        try:
            return datetime.strptime(fund, DATUMSFORMAT).isoformat()
        except ValueError:
            return None
    return None


def set_orientation(pfad: str, wert: str) -> None:
    """Schreibt EXIF-Orientation in die Originaldatei (ADRs Variante: kein Pixel-Drehen).

    Ungueltige Werte werden VOR dem Subprocess abgewiesen (ValueError).
    """
    if wert not in ORIENTATIONS:
        erlaubt = " | ".join(ORIENTATIONS)
        raise ValueError(
            f"Unbekannte Orientation {wert!r}; erlaubt: {erlaubt}"
        )
    _lauf(["exiftool", "-overwrite_original", f"-Orientation={wert}", str(pfad)])


def set_datetime_original(pfad: str, zeitpunkt: datetime) -> None:
    """Setzt DateTimeOriginal UND CreateDate konsistent (ADR-0004).

    Zeitzone wird bewusst ignoriert (gescannte Negative tragen ohnehin
    keine) – der Wert wandert naiv ins EXIF-Format mit Kolondatum.
    """
    wert = zeitpunkt.strftime(DATUMSFORMAT)
    _lauf(
        [
            "exiftool",
            "-overwrite_original",
            f"-DateTimeOriginal={wert}",
            f"-CreateDate={wert}",
            str(pfad),
        ]
    )
