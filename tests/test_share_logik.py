"""Ticket #40, Teil 2: reine Share-/Varianten-Logik — JS-Logik-Test.

Genau das TB-11a-MUSTER (test_slideshow_logik): Die ENTSCHEIDUNGSLOGIK des
Teilen-/Download-Pfads lebt SUBPROZESS-TESTBAR in app/static/js/
share-logik.js (reine Funktionen, KEIN DOM, KEIN fetch) — node lädt die
Datei, window.ShareLogik wird mit Stubs/emuliertem Navigator gefüttert,
skip-if-node-missing. Playwright wird bewusst NICHT im Pytest-Backend
erzwungen; die viewer.js-Verdrahtung rundum bleibt dünn und wird
strukturell genagelt (Template-IDs, Script-Reihenfolge).

Genagelt wird die BINDENDE Semantik von Ticket #40:

- varianteFuer: ohne Zwilling KEIN Dialog (die einzige Datei); mit
  Zwilling und ohne gespeicherte Wahl → Dialog; gültige gespeicherte
  Wahl ('jpg'/'heic') → Dialogfrei mit dieser Variante.
- kannDateiTeilen/istShareFaehig: navigator.share level 2 mit Files-Emu­
  lation; Fehlfall/Abort → Fallback-Entscheid false.
- dateinameFuer: Variante tauscht die Extension (IMG_0001.heic + jpg →
  IMG_0001.jpg), ohne Variante bleibt der Originalname.
- SPEICHER_SCHLUESSEL: Pro-Sitzung-Merkung läuft über localStorage im
  'ice.'-Präfix (Konsistenz mit ice.theme).
"""

import json
import pathlib
import shutil
import subprocess

import pytest

APP_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app"
SHARE_LOGIK_JS = APP_ORDNER / "static" / "js" / "share-logik.js"
VIEWER_HTML = APP_ORDNER / "templates" / "viewer.html"
VIEWER_JS = APP_ORDNER / "static" / "js" / "viewer.js"

NODE_SKRIPT = """
const fs = require("fs");
const logikPfad = process.argv.filter((a) => a.endsWith(".js")).pop();
if (!logikPfad) { console.error("Pfad zu share-logik.js fehlt"); process.exit(1); }
global.window = {};
require(logikPfad);
const S = window.ShareLogik;
if (!S) { console.error("window.ShareLogik fehlt"); process.exit(1); }

const emulierteDatei = { name: "IMG_0001.heic", type: "image/jpeg" };
const resultat = {};

// ── varianteFuer(hasZwilling, gespeichert) ──
resultat.ohneZwillingKeinDialog = [
  S.varianteFuer(false, null),
  S.varianteFuer(false, "jpg"),   // gespeicherte Alt-Wahl ohne Zwilling: egal
];
resultat.mitZwillingOhneWahlDialog = S.varianteFuer(true, null);
resultat.mitZwillingGespeichertJpg = S.varianteFuer(true, "jpg");
resultat.mitZwillingGespeichertHeic = S.varianteFuer(true, "heic");
resultat.muellwahlFuehrtZumDialog = S.varianteFuer(true, "bmp");

// ── istShareFaehig(navigatorLike) ──
resultat.vollesNavigatorApi = S.istShareFaehig({
  share: async () => {},
  canShare: () => true,
});
resultat.ohneCanShare = S.istShareFaehig({ share: async () => {} });
resultat.ganzOhneNavigator = S.istShareFaehig(null);

// ── kannDateiTeilen(navigatorLike, datei) ──
const navigatorJa = {
  share: async () => {},
  canShare: (payload) => Array.isArray(payload.files)
    && payload.files[0] === emulierteDatei,
};
resultat.dateiTeilbar = S.kannDateiTeilen(navigatorJa, emulierteDatei);
resultat.andereDateiNichtTeilbar =
  S.kannDateiTeilen(navigatorJa, { name: "anderes.png", type: "image/png" });
const navigatorWerft = {
  share: async () => {},
  canShare: () => { throw new TypeError("NotSupportedError-Simulation"); },
};
resultat.canShareAusnahmeFaelltZurueck =
  S.kannDateiTeilen(navigatorWerft, emulierteDatei) === false;

// ── teilenPayload(datei, titel) ──
resultat.payload = S.teilenPayload(emulierteDatei, "IMG_0001.jpg");

// ── dateinameFuer(pfad, variante) ──
resultat.namen = [
  S.dateinameFuer("Urlaub/IMG_0001.heic", "jpg"),
  S.dateinameFuer("Urlaub/IMG_0001.heic", "heic"),
  S.dateinameFuer("Urlaub/IMG_0001.heic", null),
  S.dateinameFuer("Familie/bild.png", null),
  S.dateinameFuer("Familie/bild.png", "jpg"),   // kein Zwilling → Name bleibt
];

// ── Konstante: Merk-Schlüssel im Hauspräfix ──
resultat.speicherSchluessel = S.SPEICHER_SCHLUESSEL;

process.stdout.write(JSON.stringify(resultat));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_share_logik_entscheidungen_am_modul():
    ergebnis = subprocess.run(
        ["node", "-e", NODE_SKRIPT, str(SHARE_LOGIK_JS)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ergebnis.returncode == 0, ergebnis.stderr
    daten = json.loads(ergebnis.stdout)

    # OHNE Zwilling nie ein Dialog — sogar eine Alt-Wahl wird ignoriert.
    assert daten["ohneZwillingKeinDialog"] == [
        {"dialog": False, "variante": None},
        {"dialog": False, "variante": None},
    ]

    # MIT Zwilling: erstmalig Dialog, danach Pro-Sitzung-Merkung frei.
    assert daten["mitZwillingOhneWahlDialog"] == {"dialog": True, "variante": None}
    assert daten["mitZwillingGespeichertJpg"] == {"dialog": False, "variante": "jpg"}
    assert daten["mitZwillingGespeichertHeic"] == {"dialog": False, "variante": "heic"}
    assert daten["muellwahlFuehrtZumDialog"] == {"dialog": True, "variante": None}

    # navigator.share level 2: beide Member nötig; sonst Fallback-Pfad.
    assert daten["vollesNavigatorApi"] is True
    assert daten["ohneCanShare"] is False
    assert daten["ganzOhneNavigator"] is False

    # Files-Prüfung über canShare({files}) mit EMULIERTER Datei; Ausnahme
    # in canShare ⇒ 'false' (graceful Fallback), kein Wurf ins Leere.
    assert daten["dateiTeilbar"] is True
    assert daten["andereDateiNichtTeilbar"] is False
    assert daten["canShareAusnahmeFaelltZurueck"] is True

    # Share-Payload: die Datei steckt unter files, Titel daneben.
    erwarteter_payload = {
        "files": [{"name": "IMG_0001.heic", "type": "image/jpeg"}],
        "title": "IMG_0001.jpg",
    }
    assert daten["payload"] == erwarteter_payload

    # Namenstausch je Variante; ohne Variante bleibt der Originalname
    # (varianteFuer liefert variante != null nur im Zwilling-Zweig — der
    # dialogfreie Pfad ohne Zwilling ruft mit null auf).
    assert daten["namen"] == [
        "Urlaub/IMG_0001.jpg",
        "Urlaub/IMG_0001.heic",
        "Urlaub/IMG_0001.heic",
        "Familie/bild.png",
        "Familie/bild.jpg",
    ]

    # Pro-Sitzung-Merkung im 'ice.'-Präfix (Konsistenz mit ice.theme).
    assert daten["speicherSchluessel"] == "ice.download.variante"


# ── Strukturnägel: viewer.js-Verdrahtung bleibt dünn, Naht ist genagelt ──


def test_template_traegt_dialog_mit_buttons_und_skriptreihe():
    html = VIEWER_HTML.read_text(encoding="utf-8")
    for element_id in (
        "variante-dialog", "variante-frage", "variante-jpg", "variante-heic",
    ):
        assert f'id="{element_id}"' in html, f"Dialog-Element {element_id} fehlt"
    share_tag = html.index('src="/static/js/share-logik.js')
    viewer_tag = html.index('src="/static/js/viewer.js')
    assert share_tag < viewer_tag, (
        "share-logik.js muss VOR viewer.js geladen sein (window.ShareLogik)")


def test_viewer_verdrahtet_dialog_und_merkung():
    js = VIEWER_JS.read_text(encoding="utf-8")
    assert "ShareLogik.varianteFuer" in js, (
        "Knopf-Entscheidung läuft nicht über die reine Logik (dialog/variante)")
    assert "ShareLogik.kannDateiTeilen" in js, (
        "Share-Fallback-Entscheid läuft nicht über die reine Logik")
    assert "ShareLogik.SPEICHER_SCHLUESSEL" in js, (
        "Pro-Sitzung-Merkung nicht am Hauspräfix-Schlüssel")
    # Fallback-Träger: anchor-download mit download-Attribut.
    assert '"download"' in js or "'download'" in js, (
        "Fallback-Anchor ohne download-Attribut")


ADMIN_HTML = APP_ORDNER / "templates" / "admin.html"


def test_admin_logout_raeumt_varianten_wahl():
    """Der Panel-Logout (Finding 1, nav-abmelden) muss denselben Sitzungs-
    Scope wahr machen wie der Betrachter-Logout: ohne Räumung würde der
    nächste Browser-Nutzer die Varianten-Präferenz erben."""
    html = ADMIN_HTML.read_text(encoding="utf-8")
    abmelden = html.index("nav-abmelden")
    fleck = html[abmelden:]
    assert 'localStorage.removeItem("ice.download.variante")' in fleck, (
        "Admin-Logout räumt die Varianten-Merkung nicht (Sitzungs-Scope)")
