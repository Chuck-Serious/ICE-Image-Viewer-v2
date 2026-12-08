"""TB-23d (#29): EXIF-Mutations-Fehlerdialoge — stabile Codes + i18n-Modal.

Restverpflichtung TB-7 ("Fehlerfaelle readonly medium UI-sichtbar"),
nun i18n-konform. Bindender Vertrag:

BACKEND (app/exif_ops.py, app/routes_exif.py) — 3 STABILE Codes:
  - medium_readonly   (EROFS / EACCES / EPERM, read-only bind-mount,
                       entzogenes Schreibrecht)  → HTTP 403
  - medium_full       (ENOSPC)                  → HTTP 507
  - mutation_failed   (generisch: exiftool non-zero exit,
                       Timeout, unbekannt)      → HTTP 500
Antwortkoerper je Fehlerfall: {"detail": {"code", "key", "platzhalter":
{"pfad": …}}} — `key` im Antwortvertrag von app.i18n.fehlertext (NUR
Key + Platzhalter; der fertige Text wird allein im FE gerendert).

FRONTEND (app/static/js/viewer.js + templates/viewer.html): Modal im
bestehenden zeigeMedienWegDialog-MUSTER (KEIN Toast), Texte aus
fehler.medium_readonly / fehler.medium_full / fehler.mutation_failed
('{pfad}'-Platzhalter); bei mutation_failed ein Aber-Dialog mit
'Erneut versuchen'-CTA, der die Mutation NEU anstoest (bewusster
Nutzer-Klick, KEIN stiller Auto-Retry).

FAKE-PROGRESS-VERMEIDUNG: Bei readonly kein Success-Signal und kein
negativer Zwischenstand — cache_buster/bild-img/md-Felder werden nur
bei erfolgter Mutation angefasst; Backend-Seite bleibt images.mtime
unangetastet (_frische_mtime laeuft NIE im Fehlerweg).

Strategie (Hausmuster test_routes_exif.py): Fixture-Ketten WIEDER-
VERWENDET (Import der Fixtures/Helfer), gemockt wird ausschliesslich
exif_ops._lauf (Subprozess-Grenzstelle) bzw. gar nichts (chmod-Fall).
"""

import errno
import json
import os
import pathlib
import re
import shutil
import subprocess
import sqlite3

import pytest

from app import exif_ops
from tests.test_routes_exif import (
    exif_umgebung,
    seed_nutzer,
)

APP_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app"
I18N_ORDNER = APP_ORDNER / "static" / "i18n"
VIEWER_JS = APP_ORDNER / "static" / "js" / "viewer.js"
VIEWER_HTML = APP_ORDNER / "templates" / "viewer.html"

#: Die drei stabilen Codes (Ticketvorgabe, hier GENAILT).
STABILE_CODES = ("medium_readonly", "medium_full", "mutation_failed")

FEHLER_STATUS = {
    "medium_readonly": 403,
    "medium_full": 507,
    "mutation_failed": 500,
}

NEUE_I18N_KEYS = (
    "fehler.medium_readonly",
    "fehler.medium_full",
    "fehler.mutation_failed",
    "fehler.mutation_retry",
)


def _viewer_js() -> str:
    return VIEWER_JS.read_text(encoding="utf-8")


def _viewer_html() -> str:
    return VIEWER_HTML.read_text(encoding="utf-8")


def _drucke_detail(antwort) -> dict:
    """detail-Dict einer Fehlerantwort (FastAPI: {"detail": …})."""
    return antwort.json()["detail"]


# ════════════════════════ BACKEND: readonly medium (Akzeptanz 1) ══════════


def test_chmod_rotes_medium_liefert_medium_readonly_mit_status_403(exif_umgebung):
    """Echter chmod-Fixturfall: schreibgeschützte Datei → 403 + Code +
    key + platzhalter.pfad; GANZ OHNE Mocks (Vorprüfung greift vor
    jedem exiftool-Lauf — funktioniert auch ohne installiertes Tool)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    bilddatei = exif_umgebung.wurzel / "Urlaub" / "a.jpg"
    albumordner = bilddatei.parent

    # readonly simulieren: Ordner UND Datei entziehen (chmod-Fixtur).
    os.chmod(albumordner, 0o555)
    os.chmod(bilddatei, 0o444)
    try:
        antwort = exif_umgebung.client.post(
            "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
        )
    finally:
        os.chmod(bilddatei, 0o644)
        os.chmod(albumordner, 0o755)

    assert antwort.status_code == FEHLER_STATUS["medium_readonly"]
    detail = _drucke_detail(antwort)
    assert detail["code"] == "medium_readonly"
    assert detail["key"] == "fehler.medium_readonly"
    assert detail["platzhalter"]["pfad"] == "Urlaub/a.jpg"


# ═══════════════ BACKEND: errno-/exiftool-Fehlklassifikation ══════════════


def _patche_lauf(monkeypatch, ursache: BaseException) -> None:
    """Mock NUR der Subprozess-Grenzstelle: _lauf wirft die Ursache."""

    def explodes(*_args, **_kwargs):
        raise ursache

    monkeypatch.setattr(exif_ops, "_lauf", explodes)


@pytest.mark.parametrize("fehlerzahl", [errno.EROFS, errno.EACCES, errno.EPERM])
def test_eroles_eacces_eperm_mappen_auf_medium_readonly(
    exif_umgebung, monkeypatch, fehlerzahl
):
    """OSError-Familie des readonly-Falls → EIN stabiler Code."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    _patche_lauf(monkeypatch, OSError(fehlerzahl, os.strerror(fehlerzahl)))

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw180"}
    )

    assert antwort.status_code == 403
    assert _drucke_detail(antwort)["code"] == "medium_readonly"


def test_enospc_monkeypatch_liefert_medium_full_mit_status_507(
    exif_umgebung, monkeypatch
):
    """ENOSPC (Medium voll) → eigener Code medium_full, HTTP 507."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    _patche_lauf(monkeypatch, OSError(errno.ENOSPC, "No space left on device"))

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
    )

    assert antwort.status_code == FEHLER_STATUS["medium_full"]
    detail = _drucke_detail(antwort)
    assert detail["code"] == "medium_full"
    assert detail["key"] == "fehler.medium_full"
    assert detail["platzhalter"]["pfad"] == "Urlaub/a.jpg"


def test_generischer_exiftool_fehlausgang_liefert_mutation_failed_500(
    exif_umgebung, monkeypatch
):
    """exiftool non-zero exit / Timeout (_lauf-RuntimeError) → generisch."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    _patche_lauf(
        monkeypatch,
        RuntimeError("exiftool fehlgeschlagen (rc=1): Error writing to x.jpg"),
    )

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw270"}
    )

    assert antwort.status_code == FEHLER_STATUS["mutation_failed"]
    detail = _drucke_detail(antwort)
    assert detail["code"] == "mutation_failed"
    assert detail["key"] == "fehler.mutation_failed"


def test_capture_date_fehlschlag_traegt_denselben_code_vertrag(
    exif_umgebung, monkeypatch
):
    """Auch die Datums-Mutation folgt DEMSELben Fehlervertrag."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"edit_capture_date": True})
    _patche_lauf(monkeypatch, OSError(errno.ENOSPC, "No space left on device"))

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/capture-date",
        json={"datetime": "2024-03-05T12:34:56"},
    )

    assert antwort.status_code == FEHLER_STATUS["medium_full"]
    detail = _drucke_detail(antwort)
    assert detail["code"] == "medium_full"
    assert detail["platzhalter"]["pfad"] == "Urlaub/a.jpg"


# ═════════════════════ Akzeptanz 2: drei Codes DISTINKT ═══════════════════


def test_drei_codes_sind_distinkt_mit_eigenem_http_status(exif_umgebung, monkeypatch):
    """Die 3 Codes sind paarweise verschieden und fahren eigene Status."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})

    gefundene = {}
    szenarien = {
        "medium_readonly": OSError(errno.EROFS, "Read-only file system"),
        "medium_full": OSError(errno.ENOSPC, "No space left on device"),
        "mutation_failed": RuntimeError("exiftool fehlgeschlagen (rc=2): egal"),
    }
    for code, ursache in szenarien.items():
        _patche_lauf(monkeypatch, ursache)
        antwort = exif_umgebung.client.post(
            "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
        )
        gefundene[code] = (antwort.status_code, _drucke_detail(antwort)["code"])

    assert {code for _status, code in gefundene.values()} == set(STABILE_CODES)
    statusmenge = {status for status, _code in gefundene.values()}
    assert len(statusmenge) == 3, "je Fall ein EIGENER HTTP-Status"
    assert all(isinstance(s, int) and (400 <= s < 600) for s in statusmenge)


def test_codes_enthalten_niemals_success_signal(exif_umgebung, monkeypatch):
    """Fehlerantworten tragen kein ok/cache_buster (Fake-Progress-Vermeidung
    auf der API-Naht: nur Fehlerdetail, keine Erfolgsfelder)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    _patche_lauf(monkeypatch, OSError(errno.EROFS, "Read-only file system"))

    antwort = exif_umgebung.client.post(
        "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
    )

    koerper = antwort.json()
    assert "ok" not in koerper and "cache_buster" not in koerper


def test_rotes_medium_hinterlaesst_keinen_negativen_cache(exif_umgebung):
    """images.mtime im Index bleibt beim readonly-Fehlschlag UNBERUEHRT
    (kein negativer Zwischenstand in der DB, _frische_mtime läuft nie)."""
    seed_nutzer(exif_umgebung.db_pfad, flags={"rotate": True})
    bilddatei = exif_umgebung.wurzel / "Urlaub" / "a.jpg"
    echtes_mtime = os.stat(bilddatei).st_mtime

    os.chmod(bilddatei.parent, 0o555)
    os.chmod(bilddatei, 0o444)
    try:
        exif_umgebung.client.post(
            "/api/images/Urlaub/a.jpg/rotate", json={"direction": "cw90"}
        )
    finally:
        os.chmod(bilddatei, 0o644)
        os.chmod(bilddatei.parent, 0o755)

    conn = sqlite3.connect(exif_umgebung.db_pfad)
    try:
        (mtime,) = conn.execute(
            "SELECT mtime FROM images WHERE path_rel = 'Urlaub/a.jpg'"
        ).fetchone()
    finally:
        conn.close()
    assert mtime == pytest.approx(echtes_mtime, abs=1e-6)


# ════════════════ I18N: Keys in allen vier Sprachdateien ══════════════════


def _flach(objekt, praefix=""):
    flach = {}
    for schluessel, wert in objekt.items():
        pfad = f"{praefix}{schluessel}"
        if isinstance(wert, dict):
            flach.update(_flach(wert, pfad + "."))
        else:
            flach[pfad] = wert
    return flach


def test_vier_sprachen_tragen_codes_und_retry_label():
    """Alle 4 Dateien kennen die neuen Keys (Mengengleichheit nagelt
    test_i18n_json_schema.py bereits allgemein — hier VORHANDENSEIN)."""
    for sprache in ("de", "de-ch", "en", "fr"):
        texte = _flach(
            json.loads(
                (I18N_ORDNER / f"{sprache}.json").read_text(encoding="utf-8")
            )
        )
        for schluessel in NEUE_I18N_KEYS:
            assert schluessel in texte, f"{sprache}.json fehlt {schluessel}"


def test_pfad_platzhalter_in_den_drei_coded_texten_substituierbar():
    """Akzeptanz 3 (Template-Ebene): '{pfad}' entspricht GENAU der
    Ersetzungsgrammatik des FE (I18N.t-Muster) und wird in allen
    Sprachen zu einem Text OHNE Restplatzhalter substituiert."""
    muster = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
    beispiel_pfad = "Urlaub 2026/a.jpg"
    for sprache in ("de", "de-ch", "en", "fr"):
        texte = _flach(
            json.loads(
                (I18N_ORDNER / f"{sprache}.json").read_text(encoding="utf-8")
            )
        )
        for code in STABILE_CODES:
            roh = texte[f"fehler.{code}"]
            namen = set(muster.findall(roh))
            assert "pfad" in namen, f"{sprache}.json fehler.{code}: {roh!r}"
            ersatz = muster.sub(lambda g: beispiel_pfad, roh)
            assert beispiel_pfad in ersatz
            assert "{" not in ersatz and "}" not in ersatz


# ═══════════ FE: Modal im zeigeMedienWegDialog-Muster + Retry-CTA ═════════


def test_viewer_js_hat_modal_nach_medien_weg_muster():
    """Dialog-Funktion existiert, bedient die 3 Codes über I18N.t und
    wird von BEIDEN Mutations-Handlerketten (rotate + capture-date)
    im Fehlerweg aufgerufen — KEIN Toast für codierte Fehler."""
    js = _viewer_js()
    assert "function zeigeExifFehlerDialog(" in js
    assert "fehler.medium_readonly" in js or "fehler_" in js
    # 'Erneut versuchen'-CTA: Listener setzt die GESPEICHERTE Aktion neu
    # ab (bewusster Klick), es gibt KEINEN stillen Auto-Retry-Timer.
    assert 'ELEMENT["exif-fehler-retry"].addEventListener("click"' in js
    auto_retry = "exifFehlerRetryTimer" in js or "setTimeout(exifFehlerRetry" in js
    assert not auto_retry, "kein stiller Auto-Retry (TB-23d)"
    # Beide Mutationsketten fangen den Code-Fehler im Dialog (2 Aufrufstellen
    # neben der Definition).
    assert js.count("zeigeExifFehlerDialog(") >= 3


def test_viewer_html_bietet_dialog_dom_nach_leerzustand_muster():
    """DOM-Sektion analog #leerzustand (Titel/Text/Hinweis/Knoepfe)."""
    html = _viewer_html()
    for element_id in (
        "exif-fehler-dialog",
        "exif-fehler-titel",
        "exif-fehler-text",
        "exif-fehler-retry",
        "exif-fehler-schliessen",
    ):
        assert f'id="{element_id}"' in html, f"viewer.html fehlt #{element_id}"


def test_css_steckt_dialog_versteckt_hinter_hidden_attribute():
    """Nach der Prototyp-Lektion: [hidden]{display:none!important} gilt
    weiter; der Dialog braucht keine eigene display-Regel dagegen."""
    css = (APP_ORDNER / "static" / "css" / "viewer.css").read_text(encoding="utf-8")
    assert "[hidden] { display: none !important; }" in css


# ══════════ FE-Logik (Akzeptanz 3): I18N.t substituiert {pfad} ════════════


NODE_SKRIPT = """
const args = process.argv.filter(
  (a) => a.endsWith(".js") || a.endsWith(".json")
);
const i18nPfad = args.find((a) => a.endsWith(".js"));
const jsonPfad = args.find((a) => a.endsWith(".json"));
const fs = require("fs");

global.window = {};
global.document = {
  documentElement: { getAttribute: () => "de", dataset: {} },
};
global.fetch = () =>
  Promise.resolve({
    ok: true,
    json: () => Promise.resolve(JSON.parse(fs.readFileSync(jsonPfad, "utf8"))),
  });
require(i18nPfad);

(async () => {
  await window.I18N.bereit;
  const resultat = window.I18N.t("fehler.medium_readonly", {
    pfad: "Urlaub/a.jpg",
  });
  const komplette = {};
  for (const code of ["medium_readonly", "medium_full", "mutation_failed"]) {
    komplette[code] = window.I18N.t(`fehler.${code}`, { pfad: "U/a.jpg" });
  }
  const retry = window.I18N.t("fehler.mutation_retry");
  process.stdout.write(
    JSON.stringify({ resultat, komplette, retry, nochBraces: resultat.includes("{") })
  );
})().catch((fehler) => {
  console.error(fehler);
  process.exit(1);
});
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_i18n_js_logic_substituiert_pfad_platzhalter(tmp_path):
    """JS-Logik-Test AM ECHTEN i18n.js: t() ersetzt {pfad} aus einem
    echten Platzhalter-Dict; Codes + Retry-Label lösen per_resolver auf."""
    ergebnis = subprocess.run(
        [
            "node", "-e", NODE_SKRIPT,
            str(APP_ORDNER / "static" / "js" / "i18n.js"),
            str(I18N_ORDNER / "de.json"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ergebnis.returncode == 0, ergebnis.stderr
    daten = json.loads(ergebnis.stdout)

    assert daten["resultat"] != "fehler.medium_readonly", "Key statt Text?"
    assert "Urlaub/a.jpg" in daten["resultat"]
    assert not daten["nochBraces"], "Restplazehalter im gerenderten Text"
    for code, text in daten["komplette"].items():
        assert text != f"fehler.{code}" and "U/a.jpg" in text, code
    assert daten["retry"] == "Erneut versuchen"
