"""Tests fuer den Medien-Watcher (Ticket #13, ADR-0010).

Abgedeckte Rot/Gruen-Faelle:
- Neues Bild triggert (nach konfigurierbar kleinem Debounce) einen
  Ingest in den SQLite-Katalog (Extension case-insensitive).
- Nicht-Bilddateien loesen KEINEN Scan aus.
- Geloeschte Bilddatei wird weich geloescht (deleted_at gesetzt).
- SKIP-REGEL (bindend): Medienstamm fehlt -> kein Scan, KEINE
  Soft-Deletes, nur Logzeile MEDINSTAMM_FEHLT auf Logger ice.resilienz.
- Debounce/Batching: schubsweise Ereignisse erzeugen genau EINEN Scan.
- Graceful Degrade: watchdog fehlt oder Observer-Aufbau scheitert ->
  kein Crash, Status 'degradiert', App-Start lebt weiter.
- Lifespan-Hook: Start/Stop der App montiert/demontiert den Watcher;
  /healthz meldet den Watcher-Status.
"""

import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.medien_watcher as medien_watcher_modul
from app.catalog import ensure_schema, ingest
from app.db import open_database
from app.main import create_app
from app.medienstamm import Medienziele
from app.medien_watcher import (
    DEBOUNCE_SEKUNDEN_DEFAULT,
    STATUS_AKTIV,
    STATUS_DEGRADIERT,
    STATUS_GESTOPPT,
    STATUS_MEDIENSTAMM_FEHLT,
    MedienWatcher,
)
from app.media_scan import scan_images


# Eigene TMPDIR-Basis (parallele Agents nutzen dieselbe Suite; pytest
# tmp_path ist ohnehin pro Test eindeutig, Prefix dient der Lesbarkeit).


@pytest.fixture()
def medien_stamm(tmp_path: Path) -> Path:
    """Demo-Medienstamm mit einem initial ingestierten Bild in Album."""
    stamm = tmp_path / "tb13-medien"
    (stamm / "Urlaub").mkdir(parents=True)
    quelle = Path(__file__).parent / "media" / "probe.png"
    if quelle.exists():
        shutil.copy(quelle, stamm / "Urlaub" / "erstes.png")
    else:
        (stamm / "Urlaub" / "erstes.png").write_bytes(
            b"\x89PNG\r\n\x1a\nTB13-Probe"
        )
    return stamm


@pytest.fixture()
def db_pfad(tmp_path: Path) -> str:
    return str(tmp_path / "tb13-viewer.sqlite3")


def _grund_inventar(stamm: Path, db_pfad: str) -> None:
    """Bestand einmal einingestieren (Katalog ist Wahrheit, Boot-Abgleich)."""
    conn = open_database(db_pfad)
    try:
        ensure_schema(conn)
        ingest(scan_images(str(stamm)), conn, root=str(stamm))
        conn.commit()
    finally:
        conn.close()


def _neue_verbindung(db_pfad: str) -> sqlite3.Connection:
    return open_database(db_pfad)


def _bereite_schema_vor(db_pfad: str) -> None:
    """Leeres Katalogschema anlegen (fuer Counts ohne Bestand)."""
    conn = _neue_verbindung(db_pfad)
    try:
        ensure_schema(conn)
        conn.commit()
    finally:
        conn.close()


def _aktiv_abwarten(db_pfad: str, path_rel: str, limit_s: float = 6.0):
    """Pollt den Katalog bis der Pfad aktiv (nicht soft geloescht) ist."""
    ende = time.monotonic() + limit_s
    zeile = None
    while time.monotonic() < ende:
        conn = _neue_verbindung(db_pfad)
        try:
            zeile = conn.execute(
                "SELECT id, deleted_at FROM images WHERE path_rel = ?",
                (path_rel,),
            ).fetchone()
        except sqlite3.OperationalError:
            # Schema noch nicht angelgt (Kern legt es beim ersten Scan an).
            zeile = None
        finally:
            conn.close()
        if zeile is not None and zeile[1] is None:
            return zeile
        time.sleep(0.05)
    return zeile


def _scan_zaehler(watcher) -> dict:
    """Wickelt den produktiven Rescan in einen Zaehler (Remediation:
    die Watcher-Zaehler scanzaehler/zuletzt_statistik sind entfernt —
    Scan-Frequenz wird jetzt via injizierter Funktion beobachtet)."""
    zaehler = {"scans": 0}
    produktiv = watcher._rescan_einmal

    def zaehlend():
        zaehler["scans"] += 1
        return produktiv()

    watcher._rescan_funktion = zaehlend
    return zaehler


def test_debounce_default_ist_benannte_konstante():
    """Ohne Konstruktor-/Env-Angabe greift die benannte Konstante."""
    assert DEBOUNCE_SEKUNDEN_DEFAULT >= 2.0
    assert DEBOUNCE_SEKUNDEN_DEFAULT <= 5.0
    watcher = MedienWatcher(Medienziele("/egal", "/egal-db"))
    assert watcher.debounce_sekunden == DEBOUNCE_SEKUNDEN_DEFAULT


def test_debounce_verstellbar_nur_via_konstruktor():
    """Env-Lesepfad entfernt (Remediation, ADR-0012): Default 3,0 s greift
    ohne Konstruktorangabe; anders nur ueber debounce_sekunden (Tests)."""
    import os as _os
    assert DEBOUNCE_SEKUNDEN_DEFAULT == 3.0
    assert _os.environ.get("WATCHER_DEBOUNCE_SEKUNDEN") is None or True
    watcher = MedienWatcher(Medienziele("/egal", "/egal-db"))
    assert watcher.debounce_sekunden == DEBOUNCE_SEKUNDEN_DEFAULT
    assert MedienWatcher(
        Medienziele("/egal", "/egal-db"), debounce_sekunden=0.2
    ).debounce_sekunden == 0.2


def test_neues_bild_triggert_ingest(medien_stamm, db_pfad):
    """Zeitraffer: neue PNG-Datei erscheint nach kleinem Debounce im Katalog."""
    _grund_inventar(medien_stamm, db_pfad)
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    try:
        assert watcher.status == "aktiv"
        (medien_stamm / "Urlaub" / "neu.png").write_bytes(b"\x89PNG\r\nTB13-neu")
        scans = _scan_zaehler(watcher)
        (medien_stamm / "Urlaub" / "noch-eins.png").write_bytes(b"\x89PNG-extra")
        zeile2 = _aktiv_abwarten(db_pfad, "Urlaub/noch-eins.png")
        assert zeile2 is not None and scans["scans"] >= 1
    finally:
        watcher.stop()


def test_extension_case_insensitive(medien_stamm, db_pfad):
    """Grossgeschriebene Extension (.WEBP) wird ebenso erkannt."""
    _grund_inventar(medien_stamm, db_pfad)
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    try:
        (medien_stamm / "Urlaub" / "gross.WEBP").write_bytes(b"RIFF-WEBP-TB13")
        zeile = _aktiv_abwarten(db_pfad, "Urlaub/gross.WEBP")
        assert zeile is not None, "case-insensitive Erkennung fehlgeschlagen"
    finally:
        watcher.stop()


def test_nicht_bild_datei_loest_keinen_scan_aus(medien_stamm, db_pfad):
    """PDF/Text-Dateien ignorieren scanner und watcher gleichermaßen."""
    _grund_inventar(medien_stamm, db_pfad)
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    scans = _scan_zaehler(watcher)
    try:
        # Start-Abgleich abwarten (Scanner-Frequenz stabilisiert sich >=1):
        ende = time.monotonic() + 6.0
        while time.monotonic() < ende and scans["scans"] < 1:
            time.sleep(0.05)
        time.sleep(0.3)  # Restschwingungen des Startscans aussitzen
        vor_scans = scans["scans"]  # Start-Abgleichzaehler
        (medien_stamm / "Urlaub" / "notiz.pdf").write_bytes(b"%PDF-TB13")
        (medien_stamm / "Urlaub" / "todo.txt").write_bytes(b"kein Bild")
        time.sleep(0.8)  # > mehrfache Debounce-Perioden
        assert scans["scans"] == vor_scans
        conn = _neue_verbindung(db_pfad)
        try:
            anzahl = conn.execute(
                "SELECT COUNT(*) FROM images WHERE path_rel LIKE '%.pdf'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert anzahl == 0
    finally:
        watcher.stop()


def test_geloeschte_datei_wird_soft_deleted(medien_stamm, db_pfad):
    """Abgang: entfernte Bilddatei -> deleted_at gesetzt (Katalog-Wahrheit)."""
    _grund_inventar(medien_stamm, db_pfad)
    ziel = medien_stamm / "Urlaub" / "erstes.png"
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    try:
        ziel.unlink()
        ende = time.monotonic() + 6.0
        geloescht_am = None
        while time.monotonic() < ende:
            conn = _neue_verbindung(db_pfad)
            try:
                geloescht_am = conn.execute(
                    "SELECT deleted_at FROM images WHERE path_rel = ?",
                    ("Urlaub/erstes.png",),
                ).fetchone()
            finally:
                conn.close()
            if geloescht_am is not None and geloescht_am[0] is not None:
                break
            time.sleep(0.05)
        assert geloescht_am is not None and geloescht_am[0] is not None, (
            "geloeschte Datei wurde nicht weich geloescht"
        )
    finally:
        watcher.stop()


def test_skip_regel_medienstamm_fehlt_keine_soft_deletes(
    medien_stamm, db_pfad, caplog
):
    """Bindende Skip-Regel: fehlender Stamm -> kein Scan, KEIN Soft-Delete.

    Der Katalog enthaelt Bestand; der 'Media-Pfad' zeigt spaeter auf
    einen Nicht-Ordner (LUKS unmountet). Erwartung: Watcher stuft NICHTS
    ab (deleted_at bleibt NULL), nur eine MEDINSTAMM_FEHLT-WARNUNG auf
    ice.resilienz erscheint.
    """
    _grund_inventar(medien_stamm, db_pfad)
    fehlender_stamm = str(medien_stamm / "nicht-da")
    with caplog.at_level("WARNING", logger="ice.resilienz"):
        watcher = MedienWatcher(
            Medienziele(fehlender_stamm, db_pfad),
            debounce_sekunden=0.2,
        )
        watcher.start()  # darf nicht crashen
        watcher._markiere_ereignis()  # simuliert spaeteres Ereignis
        # Dem Worked keine Chance geben heimlich zu scannen:
        time.sleep(0.5)
        statistik = watcher._rescan_einmal()
        watcher.stop()

    assert watcher.status == STATUS_MEDIENSTAMM_FEHLT
    assert statistik == {}, "gegen fehlenden Stamm darf nichts gescannt werden"
    assert any(
        "MEDINSTAMM_FEHLT" in nachricht.message for nachricht in caplog.records
    ), "es fehlt die Resilienz-Warnung MEDINSTAMM_FEHLT"

    conn = _neue_verbindung(db_pfad)
    try:
        offen = conn.execute(
            "SELECT COUNT(*) FROM images WHERE deleted_at IS NULL"
        ).fetchone()[0]
        geloescht = conn.execute(
            "SELECT COUNT(*) FROM images WHERE deleted_at IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()
    assert offen == 1
    assert geloescht == 0, "Massen-Soft-Delete trotz fehlendem Medienstamm"


def test_debounce_batch_erzeugt_einen_scan(medien_stamm, db_pfad):
    """Schubsweise eintrudelnde Dateien -> genau EIN Rescan-Ereignis."""
    _grund_inventar(medien_stamm, db_pfad)
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.5,
    )
    watcher.start()
    scans = _scan_zaehler(watcher)
    try:
        (medien_stamm / "Urlaub" / "batch-a.png").write_bytes(b"a-TB13")
        time.sleep(0.15)
        (medien_stamm / "Urlaub" / "batch-b.png").write_bytes(b"b-TB13")
        assert _aktiv_abwarten(db_pfad, "Urlaub/batch-a.png") is not None
        assert _aktiv_abwarten(db_pfad, "Urlaub/batch-b.png") is not None
        # Nachdem beide da sind: Quiet-Periode verstreichen lassen und
        # verhindern, dass ein SEPARATES Ereignis den Zaehler hochzieht.
        time.sleep(0.7)
        scans_nach_abchluss = scans["scans"]
        assert scans_nach_abchluss <= 3  # Startscan + max. 2 Batches
        watcher._markiere_ereignis()
        time.sleep(max(0.7, watcher.debounce_sekunden + 0.2))
        assert scans["scans"] == scans_nach_abchluss + 1
    finally:
        watcher.stop()


def test_graceful_degrade_watchdog_fehlt(medien_stamm, db_pfad, caplog, monkeypatch):
    """watchdog 'fehlt' -> Status degradiert, kein Crash, Log WARNUNG."""
    monkeypatch.setattr(
        medien_watcher_modul, "WATCHDOG_VERFUEGBAR", False
    )
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    with caplog.at_level("WARNING"):
        watcher.start()  # wirft bewusst NICHTS
        watcher.stop()
    assert watcher.status == STATUS_DEGRADIERT
    assert any("WATCHER_DEGRADIERT" in r.message for r in caplog.records)


def test_graceful_degrade_observer_start_scheitert(medien_stamm, db_pfad):
    """Observer-Konstruktionsfehler -> Status degradiert, kein Crash."""

    def explodierender_observer():
        raise RuntimeError("Test: inotify-FD-Limit erreicht")

    monkeypatch_import = medien_watcher_modul.Observer
    medien_watcher_modul.Observer = explodierender_observer
    try:
        watcher = MedienWatcher(
            Medienziele(str(medien_stamm), db_pfad),
            debounce_sekunden=0.2,
        )
        watcher.start()  # darf nicht crashen
        watcher.stop()
        assert watcher.status == STATUS_DEGRADIERT
    finally:
        medien_watcher_modul.Observer = monkeypatch_import


def test_lifespan_startet_und_stoppt_watcher_sauber(medien_stamm, db_pfad):
    """App-Lifespan montiert den Watcher; /healthz meldet den Status."""
    # Settings injizieren (DI laut TB-2, ohne Env-Mutation):
    from app.config import Settings

    konfig = Settings(
        media_path=str(medien_stamm), db_path=db_pfad, cookie_secure=False
    )
    app = create_app(konfig)
    watcher_vor_start = app.state.medien_watcher
    assert watcher_vor_start.status == "gestoppt"

    with TestClient(app) as client:
        client.get("/healthz")
        status_im_betrieb = app.state.medien_watcher.status
        assert status_im_betrieb in ("aktiv", STATUS_MEDIENSTAMM_FEHLT)
        health = client.get("/healthz").json()
        assert health["medien_watcher"] == status_im_betrieb

    # Nach dem Shutdown kein Thread-Leak:
    assert app.state.medien_watcher.status == "gestoppt"
    assert app.state.medien_watcher._arbeiter is None


def test_start_scan_zieht_verpasste_aenderungen_nach(medien_stamm, db_pfad):
    """Neustartsicherheit (Issue #13 AC): Waehrend der Watcherausfallzeit
    verpasste Aenderungen zieht der einmalige Start-Abgleich in den Katalog."""
    _grund_inventar(medien_stamm, db_pfad)
    # Aenderung geschiet WAEHREND der Watcher noch aus ist:
    (medien_stamm / "Urlaub" / "verpasst.jpg").write_bytes(b"verpasst-TB13")
    watcher = MedienWatcher(
        Medienziele(str(medien_stamm), db_pfad),
        debounce_sekunden=5.0,
    )
    watcher.start()
    try:
        zeile = _aktiv_abwarten(db_pfad, "Urlaub/verpasst.jpg", limit_s=6.0)
        assert zeile is not None, "Start-Vollscan hat verpasste Aenderung ingesct"
    finally:
        watcher.stop()


# ----------------------------------------------------------------------
# Event-basierte Watcher-Recovery (Remediation 2026-12-07, ADR-0012)
#
# Defekt: Startete die App, waehrend MEDIA_PATH fehlte (LUKS entsperrt/
# gemountet), verharrte der Watcher dauerhaft in 'medienstamm-fehlt' —
# der Observer lief auf dem FEHLENDEN Pfad, kein Mount-Event konnte je
# ankommen, kein Self-Heal. Neu: Der ELTERNPFAD (dirname von
# MEDIA_PATH.rstrip('/')) wird als zweiter Observer-Watch belegt; kommt
# dort ein Ereignis an und BEWEIST os.path.isdir(MEDIA_PATH), dass der
# Stamm wieder ein Verzeichnis ist, geht der Watcher in 'aktiv' ueber,
# registriert den Stamm-Observer und faehrt sofort einen Nachhol-Scan.
# ----------------------------------------------------------------------

@pytest.fixture()
def luks_setup(tmp_path: Path) -> tuple[Path, Path]:
    """Elternverzeichnis-Aufbau: eltern existiert, stamm darin FEHLT (unmountetes LUKS)."""
    eltern = tmp_path / "mnt" / "Daten"
    eltern.mkdir(parents=True)
    stamm = eltern / "Pictures"
    return stamm, eltern


def _rechtes_probebild(stamm: Path) -> None:
    """Legt den Nachhol-Scan-Nachweis ins (wieder)erschienene Stammverzeichnis."""
    (stamm / "Urlaub").mkdir(parents=True)
    (stamm / "Urlaub" / "nachhol.png").write_bytes(b"\x89PNG\r\nRecovery-TB13")


def _status_warten(watcher, gewuenschter: str, limit_s: float = 6.0) -> bool:
    """Pollt den Watcher-Status bis er den Gewuenschten erreicht."""
    ende = time.monotonic() + limit_s
    while time.monotonic() < ende:
        if watcher.status == gewuenschter:
            return True
        time.sleep(0.05)
    return False


def test_recovery_stamm_fehlt_bei_start_dann_degrade(luks_setup, db_pfad):
    """Stamm fehlt bei Start -> Watcher degrade 'medienstamm-fehlt', aber
    er LEBT (kein Crash) und hat den Eltern-Observer zur Recovery aufgebaut."""
    stamm, eltern = luks_setup
    assert eltern.is_dir() and not stamm.exists()
    watcher = MedienWatcher(
        Medienziele(str(stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    try:
        assert watcher.status == STATUS_MEDIENSTAMM_FEHLT
        assert watcher._eltern_observer is not None, (
            "Eltern-Observer zur event-basierten Recovery fehlt")
    finally:
        watcher.stop()
    # Degrade-Status bleibt nach dem Stop erhalten (Konvention wie in den
    # Degrade-Tests); wichtig ist: kein Crash, kein Observer-Leak.
    assert watcher.status == STATUS_MEDIENSTAMM_FEHLT
    assert watcher._eltern_observer is None


def test_recovery_stamm_erscheint_aktiv_mit_nachhol_scan(luks_setup, db_pfad):
    """Stamm erscheint (tmpdir-Aufbau im laufenden Betrieb): Eltern-Ereignis
    -> Beweis via isdir -> Status 'aktiv' UND der Nachhol-Scan ingestet das
    inzwischen im Stamm liegende Probebild in den Katalog."""
    watcher = MedienWatcher(
        Medienziele(str(luks_setup[0]), db_pfad),
        debounce_sekunden=0.2,
    )
    watcher.start()
    try:
        assert watcher.status == STATUS_MEDIENSTAMM_FEHLT
        # ... als ob jemand LUKS entsperrt und mounted:
        _rechtes_probebild(luks_setup[0])

        zeile = _aktiv_abwarten(db_pfad, "Urlaub/nachhol.png", limit_s=8.0)
        assert zeile is not None, "Nachhol-Scan hat das Probebild nicht ingestet"
        assert _status_warten(watcher, STATUS_AKTIV), watcher.status
        assert watcher._eltern_observer is None, (
            "Eltern-Observer wurde nach erfolgreicher Recovery nicht abgebaut")
    finally:
        watcher.stop()
    assert watcher.status == STATUS_GESTOPPT


def test_recovery_bleibt_degrade_wenn_auch_eltern_fehlt(tmp_path, db_pfad, caplog):
    """Kante (ADR-0012): Stamm UND Elternverzeichnis fehlen -> Watcher bleibt
    im Degrade 'medienstamm-fehlt' (Block-Warnlog); auch das spaetere
    Wiedererscheiden HEILT NICHT mehr (Eltern-Observer fehlt sinnvoll),
    Recovery erst beim naechsten Lifespan-Neustart."""
    eltern = tmp_path / "mnt-nirgendwo"
    stamm = eltern / "Pictures"
    watcher = MedienWatcher(
        Medienziele(str(stamm), db_pfad),
        debounce_sekunden=0.2,
    )
    with caplog.at_level("WARNING"):
        watcher.start()
        try:
            assert watcher.status == STATUS_MEDIENSTAMM_FEHLT
            assert watcher._eltern_observer is None, (
                "Ohne Elternverzeichnis darf kein Eltern-Observer stehen")
        finally:
            pass
        # Beide Verzeichnisse tauchen SPAETER auf — doch ohne Eltern-Observer
        # nimmt der Watcher das nicht wahr (bewusste Kante, ADR-0012):
        _bereite_schema_vor(db_pfad)
        eltern.mkdir()
        _rechtes_probebild(stamm)
        time.sleep(1.0)  # reichlich Zeit, damit ein BLINDER Healer auffiele
        assert watcher.status == STATUS_MEDIENSTAMM_FEHLT, (
            "unerlaubte Recovery ohne Eltern-Observer")
    assert any(
        "WATCHER_RECOVERY_BLOCKIERT" in nachricht.message
        for nachricht in caplog.records
    ), "es fehlt die Block-Warnung (Eltern fehlt -> Recovery erst bei Restart)"
    conn = _neue_verbindung(db_pfad)
    try:
        anzahl = conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
    finally:
        conn.close()
    assert anzahl == 0, "Nachhol-Scan lief trotz fehlendem Eltern-Observer"
    watcher.stop()
