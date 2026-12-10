"""T7/S6c — Journal-Reiter-UI (Spec-6c, bindend: Zeit·Quelle·Text,
Kategoriefilter, Default letzte 100 mit Mehr-laden-Knopf; Grundsatz
schlicht-funktional). Nägel gegen admin.html (Inline-JS-Hauskonvent)."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _html() -> str:
    return (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")


def test_journal_reiter_markup_struktur():
    """Der Journal-Slot trägt die Ladesteuerung: Quelle-Filter (ALLE +
    vier Katalogkategorien), Einträge-Liste, Mehr-laden-Knopf und die
    Leermeldung — bewusst schlicht (Tabelle, kein Karten-Fancy)."""
    html = _html()
    slot = html[html.index('id="slot-journal"'):]

    for id_teil in (
        "journal-filter",
        "journal-liste",
        "journal-mehr",
        "journal-leer",
        "journal-status",
        # User-Befund 10.12.: Eigenscrollbehälter statt Ganzseiten-Rolle
        "journal-scroll",
    ):
        assert f'id="{id_teil}"' in slot, f"Fehlt: {id_teil}"

    # Die Tabelle lebt INNERHALB des Scrollbehälters (Markup-Nest):
    behaelter = slot[slot.index('id="journal-scroll"'):]
    tabelle = behaelter[:behaelter.index("</div>")]
    assert 'id="journal-liste"' in tabelle

    # CSS: der Behälter rollt in sich (feste Höhe), Kopf bleibt stehen:
    stil_anfang = html.index("#journal-scroll {")
    stil = html[stil_anfang:html.index("}", stil_anfang)]
    assert "overflow-y: auto" in stil
    assert "max-height:" in stil
    assert "position: sticky" in html[html.index("#journal-scroll thead"):]

    filter_anfang = slot.index('id="journal-filter"')
    filter_block = slot[filter_anfang:filter_anfang + 900]
    for katalog in ("rescan", "outbox", "nachtlauf", "admin"):
        assert f'value="{katalog}"' in filter_block, (
            f"Filteroption {katalog} fehlt")


def test_journal_js_ladesteuerung_und_hook():
    """Inline-JS lädt über GET /admin/journal (Offset-Buchhaltung für
    Mehr-laden), registriert den S6a-Aktivierungshook (Rückkehr = frisch)
    und rendert Zeit·Quelle·Text als TEXTKNOTEN (kein innerHTML-Bypass,
    XSS-Disciplin wie in baueNutzerzeile)."""
    js = _html()

    journeal_abschnitt = js[js.index("function ladeJournal"):]
    assert '"/admin/journal?' in journeal_abschnitt
    assert "offset" in journeal_abschnitt
    assert "AdminReiterAktivierung.journal" in journeal_abschnitt
    assert "createElement" in journeal_abschnitt
    # schlicht-funktional: Mehr-laden versteckt sich, wenn die Charge
    # kleiner als die Seitenzahl ausfällt (Ende erreicht):
    mehr_abschnitt = journeal_abschnitt[
        :journeal_abschnitt.index("function ", 10)]
    assert "hidden" in mehr_abschnitt
