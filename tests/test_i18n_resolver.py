"""TB-23a (#26): Backend-Sprach-Resolver-Kette — Bindende Kette als Units.

Issue #26 (bindend):
  (1) users.sprache, wenn gesetzt UND ∈ Angebotsprachen {de, fr, en, de-ch}
  (2) Accept-Language-Match gegen das Angebot, q-Werte beachtet
  (3) Fallback 'de'

Der Seam ist rein funktional (`app.i18n.loese_sprache`): Die Kette bekommt
den gespeicherten Nutzerwert bzw. den ROHEN Accept-Language-Header als
Parameter — kein DB- oder Request-Mocking nötig, der Aufrufer (Templates/
API) zieht die Werte aus Sitzung bzw. Requestkopf. Zusätzlich genagelt:
das Backend-Fehlertext-Format „NUR Key + Platzhalter-Dict“ (FE rendert,
TB-23a-Mechanismus), damit spätere Tickets (#29/#31) am Vertrag kleben.
"""

from app.i18n import (
    ANGEBOT_SPRAECHEN,
    SPRACHE_STANDARD,
    fehlertext,
    loese_sprache,
)


def test_resolverschritt_1_gespeicherte_nutzersprache_gewinnt():
    """(1) users.sprache gesetzt und angeboten → sie gewinnt gegen JEDEN
    Header. Gesetzt, aber NICHT angeboten (Wert verwaist, älterer Export) →
    die Kette fällt sauber weiter zum Header."""
    assert ANGEBOT_SPRAECHEN == frozenset({"de", "fr", "en", "de-ch"})
    assert loese_sprache("fr", "en-US,en;q=0.9") == "fr"
    assert loese_sprache("de-ch", "en") == "de-ch"
    # Groß-/Kleinschreibung im gespeicherten Wert ist selten, aber harmlos:
    assert loese_sprache("DE-CH", "en") == "de-ch"
    # gesetzt, aber nicht angeboten → Schritt (2):
    assert loese_sprache("es", "fr-CH,fr;q=0.9,en;q=0.8") == "fr"


def test_resolverschritt_2_accept_language_matcht_mit_q_werten():
    """(2) Kein gespeicherter Wert → Accept-Language gegen das Angebot.

    - Höchster q-Wert gewinnt, NICHT die Reihenfolge im Header.
    - Exakte Markenmatch schlägt Präfixmatch (de-ch ist EIGENE Sprache,
      kein de-Ableich — Wellen-Spec).
    - Fallunterschiede im Header werden normalisiert.
    """
    assert loese_sprache(None, "fr-CH,fr;q=0.9,en;q=0.8") == "fr"
    assert loese_sprache(None, "en;q=0.3,de;q=0.9") == "de"
    assert loese_sprache(None, "de-CH,de;q=0.5") == "de-ch"
    assert loese_sprache(None, "EN-us,en;q=0.7") == "en"
    # Nur Präfixpassung ('fr-CH' → Angebot 'fr'):
    assert loese_sprache(None, "fr-CH") == "fr"


def test_resolverschritt_3_fallback_de():
    """(3) Weder gespeicherter Wert noch passende Kopfmarke → 'de'."""
    assert SPRACHE_STANDARD == "de"
    assert loese_sprache(None, None) == "de"
    assert loese_sprache("", "") == "de"
    assert loese_sprache(None, "es,it;q=0.5") == "de"
    assert loese_sprache("es", "") == "de"


def test_backend_fehlertext_traegt_nur_key_und_platzhalter_dict():
    """Backend-Antworten mit nutzersichtbaren Fehlertexten liefern NUR
    Key + Platzhalter-Dict (Issue #26) — das FE rendert den Text aus
    seiner geladenen Sprachdatei. Kein serverseitiger Fertigtext."""
    nachricht = fehlertext(
        "fehler.medium_nicht_lesbar", {"pfad": "Urlaub/bild.jpg"}
    )
    assert nachricht == {
        "key": "fehler.medium_nicht_lesbar",
        "platzhalter": {"pfad": "Urlaub/bild.jpg"},
    }
    # Ohne Platzhalter: leeres Dict (Contract stabil, FE kann .platzhalter
    # bedingungslos lesen).
    assert fehlertext("fehler.allgemein") == {
        "key": "fehler.allgemein",
        "platzhalter": {},
    }
