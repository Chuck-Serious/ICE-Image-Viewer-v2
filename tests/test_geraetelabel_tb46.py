"""TB-46 (#46): Gerätelabel „OS · Browser" kombiniert.

Spec-6c-Ausführungsnachtrag (bindend): devices.label zeigt künftig
OS + Browser kombiniert (z.B. „Linux · Firefox"); der User-Entscheid
gegen „nur Browser". BESTAND BLEIBT unangetastet (kein Retro-Fit der
navigator.platform-Zeilen) — nur NEU generierte Labels (Einlösen)
tragen das kombinierte Format. Betroffen laut Spec: viewer.js-
Erzeugung; Anzeige „Gerät:" im Profil + Payload der einloesung-
Meldung lesen dieselbe Quelle mit und brauchen KEINE eigenen Änderungen.

Ausführungs-Entscheid (Issue-Varianten): UA-Parsen CLIENT-seitig —
der Server speichert das Label roh; serverseitiges UA-Header-Parsen
brächte denselben Informationsgehalt erst mühsam (Label entsteht am
Gerät, gehört dorthin).

Nägel (String-Ebene, Hausmuster für reine-JS-Scheiben):
- reine Funktion geraeteLabel(ua, plattform) existiert EINmal;
- kombiniertes Format mit Mittelpunkt-Seperator „ · ";
- OS-Kaskade (Android vor Linux! iOS, Windows, macOS, ChromeOS,
  Linux) mit Plattform-/„Geraet"-Rückfall;
- Browser-Kaskade in ORDNUNG: Edge (Edg/) und Opera (OPR/) VOR
  Chrome-Token, Samsung Browser erkannt, Safari nur ohne Chrome;
- das Einlöse-Payload ruft geraeteLabel(navigator.userAgent,
  navigator.platform) und behält den 60er-Schnitt;
- ALT-Pattern „(navigator.platform || \"Geraet\")" direkt im Payload
  ist ENTFERNT;
- Bestand-Regel: dev-autologin-Label (Server-Konstante) unangetastet;
  GENAU EINE Erzeugungsstelle im Frontend.
"""

import pathlib
import re

BASIS = pathlib.Path(__file__).resolve().parents[1]


def _js() -> str:
    return (BASIS / "app" / "static" / "js" / "viewer.js").read_text(
        encoding="utf-8")


def test_reine_funktion_existiert_einmal():
    js = _js()
    funde = re.findall(r"function geraeteLabel\(ua, plattform\)", js)
    assert len(funde) == 1, (
        "geraeteLabel(ua, plattform) fehlt oder ist doppelt")


def test_kombiniertes_format_mit_seperator():
    js = _js()
    assert "${system} · ${programm}" in js, (
        'Kombinationsformat „OS · Browser" fehlt')


def test_os_kaskade_anker_und_android_vor_linux():
    js = _js()
    kasten = js[js.index("function geraeteLabel"):]
    kasten = kasten[:kasten.index("}") + 1]
    for os_ in ("Android", "iOS", "Windows", "macOS", "ChromeOS", "Linux"):
        assert os_ in kasten, f"OS-Zweig {os_} fehlt"
    assert kasten.index("Android") < kasten.index("Linux"), (
        "Android muss VOR Linux geprüft werden (Android-UA enthält Linux)")


def test_browser_kaskade_ordnung_edge_opera_vor_chrome():
    js = _js()
    kasten = js[js.index("function geraeteLabel"):]
    kasten = kasten[:kasten.index("}") + 1]
    for brauser in ("Edg\\/", "OPR\\/", "SamsungBrowser", "Firefox\\/",
                     "Chrome\\/", "Version\\/.+Safari"):
        assert brauser in kasten, f"Browser-Zweig {brauser} fehlt"
    assert kasten.index("Edg\\/") < kasten.index("Chrome\\/"), (
        "Edge muss VOR Chrome-Token geprüft werden")
    assert kasten.index("OPR\\/") < kasten.index("Chrome\\/"), (
        "Opera muss VOR Chrome-Token geprüft werden")


def test_payload_ruft_geraetelabel_mit_ua_und_plattform():
    js = _js()
    assert "label: geraeteLabel(navigator.userAgent, navigator.platform)" in js, (
        "Einlöse-Payload nutzt die neue Erzeugung nicht")
    # 60er-Schnitt bleibt (DB-Spaltenrücksicht wie gehabt):
    assert re.search(
        r"label: geraeteLabel\(navigator\.userAgent, navigator\.platform\)"
        r"\s*\.slice\(0, 60\)", js), "60er-Schnitt am Label verloren gegangen"
    # ALT-Pattern direkt im Payload ist weg:
    assert '(navigator.platform || "Geraet").slice(0, 60)' not in js


def test_bestand_regeln_dev_autologin_und_eine_erzeugungsstelle():
    js = _js()
    # GENAU EINE Erzeugungsstelle: Definition + der eine Payload-Aufruf.
    assert js.count("geraeteLabel(") == 2, (
        "geraeteLabel wurde außerhalb der Einlöse-Naht gerufen — Bestand-"
        "Risiko (Spec: nur NEUE Labels kombinieren)")
    dev_login = (BASIS / "app" / "dev_login.py").read_text(encoding="utf-8")
    assert 'DEV_AUTOLOGIN_LABEL = "dev-autologin"' in dev_login, (
        "Server-Konstante des Dev-Autologins wurde angefasst (Bestand-Regel)")
