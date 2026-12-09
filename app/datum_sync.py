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

#: #43a (Befund C, Welle 6b): ACK-Batchgröße des Phasenvertrags —
#: bewusst IDENTISCH zu INGEST_BATCH_GROESSE (app/catalog.py): dieselbe
#: Nacht, dieselbe Lock-Ökonomie, dieselbe Größenordnung (128er-Schreiben
#: sind Mikrosekunden-DML, parallel Writer kommen je Batch-Grenze
#: vorbei). Modulkopf-Konstante, KEIN Env-Override (Creep-Regel).
SYNC_ACK_BATCH_GROESSE = 128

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

    #43a (Befund C, Welle 6b — Phasenvertrag, Muster wie app.catalog.
    ingest): Keine Schreibtransaktion darf einen exiftool-Subprozess
    begleiten. Der Loop sammelt die Flag-ACKs deshalb zunächst NUR
    in-memory ((ziel-flag, path_rel)-Paare; SEDM), während die
    exiftool-Schriebe laufen; sobald SYNC_ACK_BATCH_GROESSE ACKs beieinander
    sind (und einmal am Ende), landen sie in einem BEGIN IMMEDIATE je
    Batch — reine DML, Mikrosekunden statt Subprozess-Spawns — und der
    Batch committet. Auch der NICHT_SCHREIBBAR-Case geht über denselben
    ACK-Weg (bewusster Instanzrein-Entscheid: EIN Ack-Pfad, EINE
    Batch-Disposition, kein Sonder-Transaktionsweg für den
    Whitelist-Zweig — sein Update ist ohnehin reine DML ohne Spawn).

    Commit-Bescheid (gegenüber dem Erststand GEÄNDERT): die Funktion
    committet JE ACK-BATCH SELBST; der Rufer braucht keinen Phasen-
    Commit mehr (rescan_cli ruft ohne_commit — Conn-Ownership und
    Close bleiben beim Rufer). ``conn`` wird nicht geöffnet/geschlossen.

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

    #: #43a: ACK-Sammelbecken (SEDM) — im Loop mit den exiftool-Spawns
    #: läuft KEINE Schreibtx; (ziel_flag, path_rel)-Paare, Zielwert 1
    #: (SYNCHRONISIERT) oder 2 (NICHT_SCHREIBBAR).
    acks: list[tuple[int, str]] = []

    def schreibe_ack_batch(pakete: list[tuple[int, str]]) -> None:
        """Schreibt Pakete als EINEN Micro-Batch reiner DML (#43a).

        Defensive wie catalog.ingest._batch_beginn: ein etwaig offenes
        Delayed-Tx wird zuerst festgeschrieben, damit BEGIN IMMEDIATE
        nicht an 'within a transaction' scheitert. Hier läuft NIEMALS
        ein exiftool-Spawn mit (die passieren ausschließlich im Loop
        ZWISCHEN zwei solchen Batches).
        """
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        je_wert: dict[int, list[str]] = {}
        for wert, pfad in pakete:
            je_wert.setdefault(wert, []).append(pfad)
        for wert, pfade in je_wert.items():
            platzhalter = ", ".join("?" * len(pfade))
            conn.execute(
                "UPDATE images SET datum_synchro = ?"
                f" WHERE path_rel IN ({platzhalter})",
                (wert, *pfade),
            )
        conn.commit()

    for path_rel, aufgenommen, has_zwilling in zeilen:
        erweiterung = os.path.splitext(path_rel)[1].lower()
        if erweiterung not in SCHREIBBARE_ERWEITERUNGEN:
            # Statischer Zweig (bindende Whitelist-Entscheidung): PNG-
            # ähnliche ohne EXIF-Block → Dauerzustand OHNE Versuch.
            # Flag-Wechsel erst im nächsten ACK-Batch (#43a: keine
            # Einzel-UPDATEs → keine implizite Dauer-Schreibtx).
            acks.append((NICHT_SCHREIBBAR, path_rel))
            nicht_schreibbar += 1
            nicht_schreibbare.append(path_rel)
        else:
            datei = os.path.join(media_root, *path_rel.split("/"))
            try:
                zeitpunkt = datetime.fromisoformat(aufgenommen)
                schreibe_datetime(datei, zeitpunkt)
            except Exception as grund:  # noqa: BLE001 — Einzelfehler
                # zählen, niemals den Durchlauf brechen (Hausregel wie
                # der Zwilling-Pfad #40: ein hängendes Bild friert die
                # Nacht nicht ein).
                fehlerhaft += 1
                RESILIENZ_LOGGER.warning(
                    "DATUM_SCHREIB_FEHLT Pfad=%s Grund=%s (Flag bleibt"
                    " OFFEN; Wiederholung im naechsten Nachtlauf)",
                    path_rel,
                    f"{type(grund).__name__}: {grund}",
                )
                continue

            acks.append((SYNCHRONISIERT, path_rel))
            geschrieben += 1

            # Zwillings-Zuwendung (Modulkopf): nur registrierte Paare,
            # nur wenn die JPG-Datei auch existiert (Flag-Rückweg mit
            # gelöschtem Bestands-JPG ist bewusst KEIN echter Zwilling
            # mehr, #40).
            if has_zwilling:
                ziel = os.path.splitext(datei)[0] + ZWILLING_SUFFIX
                if os.path.isfile(ziel):
                    try:
                        schreibe_datetime(ziel, zeitpunkt)
                    except Exception as grund:  # noqa: BLE001 — s.o.,
                        # Fehlerkonto statt Laufabbruch / statt
                        # ACK-Rückweg.
                        fehlerhaft += 1
                        RESILIENZ_LOGGER.warning(
                            "DATUM_SCHREIB_FEHLT Pfad=%s Grund=%s"
                            " (Zwilling des synchronisierten HEIC;"
                            " Primär-ACK bleibt)",
                            ziel,
                            f"{type(grund).__name__}: {grund}",
                        )

        if len(acks) >= SYNC_ACK_BATCH_GROESSE:
            # Batch-Grenze (#43a): kurze Schreibtx NUR fürs ACK-Schreiben;
            # danach wieder spawn-freie Leseluft für parallele Writer.
            schreibe_ack_batch(acks)
            acks.clear()

    if acks:
        # Restbestand unterhalb der Batchgröße.
        schreibe_ack_batch(acks)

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
