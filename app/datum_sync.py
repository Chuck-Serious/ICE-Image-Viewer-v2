"""Datums-Sync (Issue #41 Teil B, Welle 6b) — DB ist Source of Truth,
die DATEI folgt der DB (bindender Flow, #37-Kommentar §4 wörtlich).

Lebenszyklus ``images.datum_synchro`` (bindende Grilling-Entscheidung,
Ticketkommentar #41 — INTEGER, NULL-Semantik):

- ``SYNCHRONISIERT`` (1): Nachtlauf hat die Datei zum DB-Wert gebracht
  (bzw. der Bestand startete nach der Initialmigration synchron — das
  historische Datum kam aus der Datei).
- ``OFFEN`` (0): Ein Benutzer hat im UI geändert → der capture-date-
  Pfad (routes_exif) setzt das Flag SOFORT in DEMSELBEN DB-Write wie
  die mtime-Frischhaltung; der nächste Nachtlauf gleicht die Datei an.
- ``NICHT_SCHREIBBAR`` (2): PNG-ähnliche ohne nutzbaren EXIF-Block —
  DAUERZUSTAND. Statisch per Extension-Whitelist VOR dem Versuch
  bestimmt (dokumentierter Entscheid: billiger als ein toter exiftool-
  Schrieb je Nacht — PNG/Banner sofort 2, JPEG/HEIC/TIFF probieren),
  im Bericht EINMAL kategorisiert, KEIN Endlos-Retry.
- ``NULL``: kein Aufnahmedatum — Flag irrelevant, der Nachtlauf kümmert
  sich nicht darum (Gate im SELECT: aufgenommen NOT NULL).

Richtungsdoktrin: nur DB→Datei (Nachtlauf) und der UI-Edit selbst
schreiben EXIF; die Rescan-EXIF-Lesung (Datei→DB, #37) bleibt
unangetastet. Externe Dateiänderungen erkennt der bestehende
Rescan-Befundmechanik-Pfad — hier bewusst KEINE Zusatzlogik.

Zwilling (#40-Kopplung, dokumentierte NB-Entscheid): schreibt der
Lauf das Datum in eine HEIC-Originaldatei, spendiert er dem
REGISTRIERTEN JPG-Zwilling (has_jpg_zwilling=1) dasselbe Datum — der
Zwilling wird im Viewer gezeigt und DAS DATUM MUSS DORT STIMMEN.
Best effort: Scheitert der Zwillingsschrieb (Datei weg, exiftool-
Schock), zählt der Fehler in die Berichtsgruppe datum_schreib (WARN
auf ice.resilienz), der Primär-ACK bleibt aber bestehen — ein Flag-
Rücksetzer würde JEDE Nacht HEIC+Zwilling doppelt exiftooln (diese
Dauerkost zieht wir dem stillen Einzelfehler vor).
"""

import logging
import os
from datetime import datetime

from app import exif_ops
from app.heic_zwilling import ZWILLING_SUFFIX

#: Bindende Zustandskonstanten (Ticketkommentar #41, wörtlich).
SYNCHRONISIERT = 1
OFFEN = 0
NICHT_SCHREIBBAR = 2

#: Statische Schreibformat-Whitelist (bindend): Formate MIT EXIF-Block
#: (DateTimeOriginal trägt exiftool dort verlässlich) — case-insensitive
#: über die lowercase-Extension abgeglichen. PNG & Freunde außen vor
#: (kein EXIF-Block ⇒ sofort NICHT_SCHREIBBAR ohne Versuchskosten).
SCHREIBBARE_ERWEITERUNGEN = frozenset({
    ".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff",
})

#: Wie der Wartungs-/Zwilling-Resilienz-Hausstil: journalctl-freundliche
#: Großbuchstaben-Marken auf dem Hauskanal — der Nachtlauf-Sammler
#: (#41 Teil A) hängt an eben diesem Logger und trägt die Zeilen ins
#: Bericht-Fehlerprotokoll.
RESILIENZ_LOGGER = logging.getLogger("ice.resilienz")


def synchronisiere_aufnahmedaten(conn, media_root: str, *,
                                 schreiber=None) -> dict:
    """Nachtlauf-Logik DB→Datei für ALLE OFFEN-Zeilen mit Datum.

    Selektiert (aufgenommen NOT NULL, datum_synchro = OFFEN, nicht weich
    gelöscht), schreibt je Zeile DateTimeOriginal IN DIE BILDDATEI
    (exif_ops.set_datetime_original, ADR-0004) und:

    - Erfolg                    → Flag SYNCHRONISIERT, datume_geschrieben++
    - Format ohne EXIF-Block    → Flag NICHT_SCHREIBBAR (statisch vor
                                  Versuch), einmal je LAUF als Kategorie
                                  geloggt, kein Retry
    - Schreib-/Datei-Fehler     → Flag BLEIBT OFFEN (Retry nächster
                                  Nachtlauf), datum_fehler++ und WARN-
                                  Zeile DATUM_SCHREIB_FEHLT (Pfad+Grund,
                                  ice.resilienz → Bericht-Protokoll)

    Registrierte HEIC-Zwillingspaare bekommen den Zweitschrieb in die
    JPG-Datei (siehe Modulkopf); dessen Scheitern fällt ins Fehlerkonto,
    rückt den Primär-ACK aber nicht zurück.

    Commit-Bescheid: die Schreibung liegt BEIM RUFRUER (der Nachtlauf
    committet einmalig am Phasenende; Tests committen selbst). ``conn``
    wird nicht geöffnet/geschlossen — Ownership bleibt beim Rufer.

    Rückgabe (Berichts-Contract #41 Teil A):
    ``{'datume_geschrieben', 'datum_nicht_schreibbar', 'datum_fehler'}``.
    """
    #: exiftool-Schreibstelle ZUM ZEITPUNKT DES RUFES auflösen (Monkey-
    #: Patch-Naht der Tests); direkte Injektion (``schreiber=``) gewinnt.
    schreibe_datetime = schreiber or exif_ops.set_datetime_original

    zeilen = conn.execute(
        "SELECT path_rel, aufgenommen, has_jpg_zwilling FROM images"
        " WHERE aufgenommen IS NOT NULL"
        " AND datum_synchro = ? AND deleted_at IS NULL",
        (OFFEN,),
    ).fetchall()

    geschrieben = nicht_schreibbar = fehlerhaft = 0
    nicht_schreibbare: list[str] = []

    for path_rel, aufgenommen, has_zwilling in zeilen:
        erweiterung = os.path.splitext(path_rel)[1].lower()
        if erweiterung not in SCHREIBBARE_ERWEITERUNGEN:
            # Statischer Zweig (bindende Whitelist-Entscheidung): PNG-
            # ähnliche ohne EXIF-Block → Dauerzustand OHNE Versuch.
            conn.execute(
                "UPDATE images SET datum_synchro = ? WHERE path_rel = ?",
                (NICHT_SCHREIBBAR, path_rel),
            )
            nicht_schreibbar += 1
            nicht_schreibbare.append(path_rel)
            continue

        datei = os.path.join(media_root, *path_rel.split("/"))
        try:
            zeitpunkt = datetime.fromisoformat(aufgenommen)
            schreibe_datetime(datei, zeitpunkt)
        except Exception as grund:  # noqa: BLE001 — Einzelfehler zählen,
            # niemals den Durchlauf brechen (Hausregel wie der Zwilling-
            # Pfad #40: ein hängendes Bild friert die Nacht nicht ein).
            fehlerhaft += 1
            RESILIENZ_LOGGER.warning(
                "DATUM_SCHREIB_FEHLT Pfad=%s Grund=%s (Flag bleibt"
                " OFFEN; Wiederholung im naechsten Nachtlauf)",
                path_rel,
                f"{type(grund).__name__}: {grund}",
            )
            continue

        conn.execute(
            "UPDATE images SET datum_synchro = ? WHERE path_rel = ?",
            (SYNCHRONISIERT, path_rel),
        )
        geschrieben += 1

        # Zwillings-Zuwendung (Modulkopf): nur registrierte Paare, nur
        # wenn die JPG-Datei auch existiert (Flag-Rückweg mit gelöschtem
        # Bestands-JPG ist bewusst KEIN echter Zwilling mehr, #40).
        if has_zwilling:
            ziel = os.path.splitext(datei)[0] + ZWILLING_SUFFIX
            if os.path.isfile(ziel):
                try:
                    schreibe_datetime(ziel, zeitpunkt)
                except Exception as grund:  # noqa: BLE001 — s.o.,
                    # Fehlerkonto statt Laufabbruch / statt ACK-Rückweg.
                    fehlerhaft += 1
                    RESILIENZ_LOGGER.warning(
                        "DATUM_SCHREIB_FEHLT Pfad=%s Grund=%s"
                        " (Zwilling des synchronisierten HEIC;"
                        " Primär-ACK bleibt)",
                        ziel,
                        f"{type(grund).__name__}: {grund}",
                    )

    if nicht_schreibbare:
        # EINMAL je Lauf kategorisiert (Ticketbindung gegen Endlos-Spam):
        vorgestellt = ", ".join(nicht_schreibbare[:10])
        mehr = (
            f" (+{len(nicht_schreibbare) - 10} weitere)"
            if len(nicht_schreibbare) > 10 else ""
        )
        RESILIENZ_LOGGER.info(
            "DATUM_NICHT_SCHREIBBAR Anzahl=%d Pfade=%s%s (statische"
            " Whitelist: ohne EXIF-Block, Dauerzustand, kein Retry)",
            nicht_schreibbar,
            vorgestellt,
            mehr,
        )

    return {
        "datume_geschrieben": geschrieben,
        "datum_nicht_schreibbar": nicht_schreibbar,
        "datum_fehler": fehlerhaft,
    }
