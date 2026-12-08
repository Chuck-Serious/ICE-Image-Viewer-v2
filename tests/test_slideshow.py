"""TB-11a (#42): filmbandgebundene Diaschau — UI, i18n-Parität, JS-Nähte.

Bindende Semantik des Tickets:

(1) UI: #knopf-slideshow in der Knopfleiste der Einstellungszone ist
    AKTIVIERT (der 'Kommt später'-Zustand von TB-8 fällt), Label wechselt
    Start/Stopp, aria-pressed + Aktivstil; daneben das kleine Dauer-Select
    #auswahl-slideshow-dauer mit GENAU VIER Takten (3/5/10/30 Sekunden),
    Default 3.
(2) KEINE Persistenz über Reload (Session-Scope) — nirgends ein
    localStorage/sessionStorage-Zugriff der Slideshow.
(3) Motor ist FRONTEND-only: kein neuer Backend-Endpoint, kein
    zusätzliche Route; der Takt blättert über die BESTEHENDE Mechanik
    (blaettere/wrapIndex/sicherstelleVorblick), im gefilterten Streifen,
    Loop ENDLOS OHNE Wrap-Toast (option.leise in blaettere).
(4) Pause: zentraler Hook notiereInteraktion(), gefüttert aus blaettere()
    und oeffneZone(); Entscheidung als reine Prädikate in
    slideshow-logik.js (node-getestet, test_slideshow_logik.py).
(5) i18n: slideshow.start / slideshow.stopp / slideshow.dauer_label
    SYNCHRON in allen vier Sprachdateien + TEXTE_KEYS-Eintrag (1:1-Vertrag
    von test_i18n_fe_mechanismus schlägt bei Schlampigkeit an).

Strategie: property-verankerte String-Asserts nach
test_i18n_fe_mechanismus.py-Muster (Ankerfenster großzügig).
"""

import json
import pathlib
import re

APP_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app"
VIEWER_JS = APP_ORDNER / "static" / "js" / "viewer.js"
SLIDESHOW_LOGIK_JS = APP_ORDNER / "static" / "js" / "slideshow-logik.js"
VIEWER_HTML = APP_ORDNER / "templates" / "viewer.html"
VIEWER_CSS = APP_ORDNER / "static" / "css" / "viewer.css"
I18N_ORDNER = APP_ORDNER / "static" / "i18n"
SPRACHEN = ("de", "fr", "en", "de-ch")

SLIDESHOW_KEYS = (
    "slideshow.start",
    "slideshow.stopp",
    "slideshow.dauer_label",
)

DAUERWERTE = ("3", "5", "10", "30")


def _viewer_js() -> str:
    return VIEWER_JS.read_text(encoding="utf-8")


def _viewer_html() -> str:
    return VIEWER_HTML.read_text(encoding="utf-8")


# ══════════════════ (1): viewer.html — Knopf + Dauer-Select ═══════════════


def test_knopf_slideshow_ist_aktiviert_mit_aria_pressed():
    html = _viewer_html()
    knopf_area = html[html.index('id="knopf-slideshow"') - 40 :
                      html.index('id="knopf-slideshow"') + 200]
    assert "<button" in knopf_area
    assert "aria-pressed=" in knopf_area, (
        "knopf-slideshow ohne aria-pressed (Start/Stopp-Zustand unsichtbar "
        "für Screenreader)"
    )
    # AKTIVIERT: kein disabled-Attribut mehr, kein 'Kommt später'-Tooltip.
    tag_ende = html.index(">", html.index('id="knopf-slideshow"'))
    tag = html[html.rindex("<", 0, html.index('id="knopf-slideshow"')) : tag_ende]
    assert "disabled" not in tag, "knopf-slideshow ist weiterhin disabled"
    snippet = html[html.index('id="knopf-slideshow"') : tag_ende + 120]
    assert "Kommt später" not in snippet, (
        "Tooltip 'Kommt später' ist zu entfernen — der Knopf ist live"
    )


def test_dauer_select_liegt_neben_dem_slideshow_knopf_in_der_knopfleiste():
    html = _viewer_html()
    leiste = html[html.index('class="knopfleiste"'):]
    leiste = leiste[: leiste.index("</div>")]
    pos_knopf = leiste.index('id="knopf-slideshow"')
    pos_select = leiste.index('id="auswahl-slideshow-dauer"')
    assert pos_knopf < pos_select, (
        "Dauer-Select gehört DIRKT neben den Slideshow-Knopf (Ticket #42)"
    )


def test_dauer_select_hat_exakt_vier_taeste_mit_default_3():
    html = _viewer_html()
    feld = html[html.index('id="auswahl-slideshow-dauer"'):]
    feld = feld[: feld.index("</select>")]
    optionen = re.findall(r'<option value="(\d+)"', feld)
    assert tuple(optionen) == DAUERWERTE, (
        f"Dauer-Select hat {optionen!r} statt genau 3/5/10/30 Sekunden"
    )
    ausgewaehlt = re.findall(r'<option value="(\d+)"[^>]*selected', feld)
    assert ausgewaehlt == ["3"], (
        "Produktdefault der Diaschau ist 3 Sekunden (bindend, Ticket #42)"
    )


def test_slideshow_logik_js_wird_vor_viewer_js_geladen():
    html = _viewer_html()
    pos_logik = html.index('src="/static/js/slideshow-logik.js')
    pos_viewer = html.index('src="/static/js/viewer.js')
    assert pos_logik < pos_viewer, (
        "slideshow-logik.js (window.SlideshowLogik) muss VOR viewer.js "
        "geladen sein"
    )


# ════════════════ (2): Session-Scope — KEINE Persistenz ═══════════════════


def _slideshow_engine_block(js: str) -> str:
    """Der Engine-Block der Diaschau in viewer.js (vom Konstantenkopf
    bis zum Boot-Marker) — Scope der Slideshow-spezifischen Nagel."""
    beginn = js.index("const SLIDESHOW_LOGIK = window.SlideshowLogik;")
    ende = js.index("/* ── Boot", beginn)
    return js[beginn:ende]


def test_slideshow_persistiert_nicht_ueber_reload():
    """Session-Scope bindend: die SLIDESHOW (Engine-Block in viewer.js,
    komplette slideshow-logik.js) legt keinen State in einen Web-Speicher.
    (localStorage im THEME-Block bleibt bewusst unberührt — Bestand.)"""
    js = _viewer_js()
    for speicher in ("localStorage", "sessionStorage"):
        assert speicher not in _slideshow_engine_block(js), (
            f"Slideshow-Engine nutzt {speicher} — Slideshow-State ist "
            "bewusst NICHT reload-persistent (Session-Scope)"
        )
        logik = SLIDESHOW_LOGIK_JS.read_text(encoding="utf-8")
        assert speicher not in logik, (
            f"slideshow-logik.js nutzt {speicher}"
        )


# ══════════════ (3): Motor — bestehende Mechanik, leiser Loop ═════════════


def test_takt_blaettert_ueber_bestehende_blaettere_naht_mit_leise_option():
    """Der Slideshow-Takt ruft blaettere(1, { leise: true }) — dieselbe
    Vorbeck-/Wrap-Mechanik wie manuelles Blättern, aber OHNE Wrap-Toast
    (endloser Loop meldet sich nicht)."""
    js = _viewer_js()
    assert re.search(r"blaettere\(1,\s*\{\s*leise:\s*true\s*\}\)", js), (
        "Slideshow-Takt umgeht die blaettere-Naht (duplizierte Logik) oder "
        "schiebt einen Toast beim Loop-Punkt"
    )
    blaettere_koerper = js[js.index("function blaettere("):]
    blaettere_koerper = blaettere_koerper[
        : blaettere_koerper.index("\n  function ", 1)
    ]
    assert "optionen.leise" in blaettere_koerper, (
        "blaettere kennt keine leise-Option — der Wrap-Toast feuert dann "
        "auch im Slideshow-Takt"
    )


def test_takt_kein_zweiter_interval_pfad():
    """Timer-Hygiene: GENAU EIN Handle (setTimeout-Kette), kein
    setInterval-Aufruf; Start kehrt bei laufender Schau sofort zurück."""
    js = _viewer_js()
    engine = _slideshow_engine_block(js)
    assert "setInterval(" not in engine, (
        "Slideshow-Takt als setInterval gebaut — das Risiko von "
        "Doppelintervallen (Stopp/Restart) ist der Grund für die "
        "setTimeout-Kette"
    )
    assert "let slideshowTimer = null;" in engine, (
        "kein zentrales Timer-Handle (Räumgarantie von Stopp/Logout)"
    )
    startet = engine.index("function starteSlideshow()")
    block = engine[startet : startet + 900]
    assert "if (slideshowLaeuft()) return;" in block, (
        "starteSlideshow ohne Lauf-Guard — zweiter Klick baut ein "
        "Doppelinterval"
    )


def test_wechsel_stoppt_die_show_vorhersagbar():
    """Filter-/Albumwechsel während der Schau stoppt sie SAUBER (Naht =
    committiereEinstellungen; dokumentierte Entscheidung: besser
    vorhersagbar als Weiterlaufen in eine neue Menge)."""
    js = _viewer_js()
    naht = js.index("async function committiereEinstellungen()")
    block = js[naht : naht + 4000]
    ende = js.index("\n  async function rueckeSpracheNach", naht)
    block = js[naht:ende]
    assert "stoppeSlideshow()" in block, (
        "Filter-/Albumwechsel stoppt die laufende Diaschau nicht (Naht "
        "committiereEinstellungen)"
    )


def test_nichts_laeuft_nach_logout():
    js = _viewer_js()
    abmelden = js.index('ELEMENT["knopf-abmelden"].addEventListener')
    block = js[abmelden : abmelden + 600]
    assert "stoppeSlideshow()" in block, (
        "Abmelden stoppt die Diaschau nicht (TimerHygiene, Ticket #42)"
    )


# ═══════════════ (4): Pause-Hook — eine zentrale Naht ═════════════════════


def test_pausen_hook_aus_blaettere_und_oeffnezone_gespeist():
    js = _viewer_js()
    assert "function notiereInteraktion()" in js, (
        "zentraler Pausen-Hook notiereInteraktion fehlt"
    )
    blaettere_koerper = js[js.index("function blaettere("):]
    blaettere_koerper = blaettere_koerper[
        : blaettere_koerper.index("\n  function ", 1)
    ]
    # Ticker-Pfad (leise) zählt bewusst NICHT als Interaktion — sonst
    # bremste die 20-s-Ruhe den Produktdefault-Takt (3 s) aus.
    assert "if (!leise) notiereInteraktion();" in blaettere_koerper, (
        "blaettere füttert den Pausen-Hook nicht bedarfsgerecht (entweder "
        "fehlt der Hook oder der leise-Takter zählt als Interaktion)"
    )
    oeffne_koerper = js[js.index("async function oeffneZone("):]
    oeffne_koerper = oeffne_koerper[
        : oeffne_koerper.index("\n  async function ", 1)
    ]
    assert "notiereInteraktion()" in oeffne_koerper, (
        "oeffneZone füttert den Pausen-Hook nicht (Zonenöffnen pausiert "
        "nicht)"
    )


def test_prädikate_leben_in_slideshow_logik_ohne_dom():
    logik = SLIDESHOW_LOGIK_JS.read_text(encoding="utf-8")
    for name in ("PAUSE_MS", "sollLaufen", "naechsterIndex", "dauerMs"):
        assert name in logik, f"slideshow-logik.js fehlt {name}"
    assert "window.SlideshowLogik =" in logik, (
        "Prädikate sind nicht für den node-Logik-Test exponiert"
    )
    assert "getElementById" not in logik and "querySelector" not in logik, (
        "slideshow-logik.js fasst ins DOM — reine Prädikate bleiben "
        "subprozess-testbar"
    )
    assert "20000" in logik.replace("_", ""), (
        "Pausenruhe von 20 s (bindend) nicht als Konstante genagelt"
    )


def test_runtime_harness_seam_data_attribute_ablesbar():
    """Runtime-Proof-Hilfe: Takt und Pause sind per Data-Attribut
    ablesbar (Test-Setup), der Produktdefault bleibt unberührt."""
    js = _viewer_js()
    assert "dataset.slideshowTickMs" in js, (
        "Takt nicht per Data-Attribut ablesbar (Runtime-Proof-Seam fehlt)"
    )
    assert "dataset.slideshowPauseMs" in js, (
        "Pause nicht per Data-Attribut ablesbar (Runtime-Proof-Seam fehlt)"
    )


# ═══════════════════ (5): Aktivstil + i18n-Parität ════════════════════════


def test_knopf_aktivstil_per_aria_pressed_im_css():
    css = VIEWER_CSS.read_text(encoding="utf-8")
    assert re.search(r'#knopf-slideshow\[aria-pressed="true"\]', css), (
        "Aktivstil des Slideshow-Knopfes fehlt im CSS"
    )


def test_slideshow_textkeys_erweitert_eins_zu_eins():
    js = _viewer_js()
    for kurz, schluessel in (
        ("slideshow_start", "slideshow.start"),
        ("slideshow_stopp", "slideshow.stopp"),
        ("slideshow_dauer_label", "slideshow.dauer_label"),
    ):
        assert f'{kurz}: "{schluessel}"' in js, (
            f"TEXTE_KEYS fehlt {kurz} -> {schluessel}"
        )
    # TEXTE.slideshow_stopp schaltet das Label im Lauf wirklich um:
    start = js.index("function starteSlideshow()")
    stopp = js.index("function stoppeSlideshow()")
    assert "TEXTE.slideshow_stopp" in js[start:start + 600], (
        "Start setzt das Label nicht auf Stopp"
    )
    assert "TEXTE.slideshow_start" in js[stopp:stopp + 600], (
        "Stopp setzt das Label nicht auf Start zurück"
    )


def test_i18n_slideshow_keys_in_allen_vier_sprachen_syncron():
    for sprache in SPRACHEN:
        daten = json.loads(
            (I18N_ORDNER / f"{sprache}.json").read_text(encoding="utf-8")
        )
        flick = daten.get("slideshow")
        assert isinstance(flick, dict), f"{sprache}.json fehlt Namespace slideshow"
        for schluessel, wert in flick.items():
            assert isinstance(wert, str) and wert.strip(), (
                f"{sprache}.json slideshow.{schluessel} leer"
            )
        assert set(flick) == {"start", "stopp", "dauer_label"}, (
            f"{sprache}.json slideshow-Keymenge: {sorted(flick)}"
        )


def test_bootstrap_beschriftet_knopf_und_select_nach_i18n():
    js = _viewer_js()
    assert "beschrifteSlideshow()" in js, (
        "Bootstrap beschriftet den Slideshow-Knopf nicht (i18n-Mechanik: "
        "Template-Text ist nur Fallback vor der Sprachdatei)"
    )
    beschr = js.index("function beschrifteSlideshow()")
    block = js[beschr : beschr + 700]
    assert "slideshow_dauer_label" in block, (
        "Dauer-Select erhält kein i18n-aria-label"
    )
    boot = js.index("(async function boot()")
    boot_block = js[boot : boot + 700]
    assert "beschrifteSlideshow()" in boot_block, (
        "beschrifteSlideshow wird im Boot nicht gerufen"
    )
