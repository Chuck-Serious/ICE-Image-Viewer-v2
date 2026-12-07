"""i18n-Mechanismus, Backendhälfte (TB-23a, Issue #26).

Der Mechanismus ist sprachneutral: Vier JSON-Dateien unter
``app/static/i18n/`` ({de,fr,en,de-ch}.json, Namespaced-Keys in
Dot-Notation), das FE lädt NUR die aktive Sprache nach. Diese Modul
stellt den BINDENDEN Resolver bereit (Issue #26):

  (1) users.sprache, wenn gesetzt UND ∈ Angebotsprachen
  (2) Accept-Language-Match gegen das Angebot (q-Werte beachtet)
  (3) Fallback 'de'

Außerdem den Antwortvertrag für nutzersichtbare Fehlertexte:
Backend-Antworten liefern NUR ``{"key": …, "platzhalter": {…}}`` — den fertigen
Text rendert ausschließlich das FE aus seiner geladenen Sprachdatei;
das Backend liefert niemals einen Fertigtext in einer festen Sprache.
"""

from typing import Final

#: Angebotene Sprachen (bindend, Issue #26/Wellen-Spec): de-ch ist EIGENE
#: Übersetzung, kein de-Ableich.
ANGEBOT_SPRAECHEN: Final[frozenset[str]] = frozenset(
    {"de", "fr", "en", "de-ch"}
)

#: Endstufe der Resolver-Kette (bindend).
SPRACHE_STANDARD: Final[str] = "de"


def _normalisiere(marke: str) -> str:
    """Sprachmarke(Vergleichsform): getrimmt, klein, '_'-Varianten ('de_CH')
    auf BCP-47-Bindestrich gebracht."""
    return marke.strip().lower().replace("_", "-")


def _accept_language_rangfolge(kopf: str) -> list[tuple[str, float]]:
    """Zerlegt einen Accept-Language-Header in (Marke, q)-Paare.

    Sortiert nach q abwärts; gleichstufige Marken bleiben in Header-
    Reihenfolge (stabile Sortierung = frühere Angabe gewinnt). Kaputte
    Angebot. Kaputte Fragmente (Unsinn) werden übersprungen, nicht
    verstanden. Der Wildcard '*' wird bewusst NICHT angeboten — zu
    profillos, um eine konkrete Angebotsprache zu rechtfertigen; er fällt
    damit in den Fallback.
    """
    paare: list[tuple[str, float]] = []
    for stück in kopf.split(","):
        teile = stück.strip().split(";")
        if not teile or not teile[0].strip():
            continue
        marke = _normalisiere(teile[0])
        if not marke or marke == "*":
            continue
        q = 1.0
        for parameter in teile[1:]:
            name, _, wert = parameter.partition("=")
            if name.strip().lower() == "q":
                try:
                    q = float(wert.strip())
                except ValueError:
                    q = 0.0
        paare.append((marke, q))
    paare.sort(key=lambda paar: -paar[1])
    return paare


def _passt_zu(markenbereich: str, angebot: str) -> bool:
    """Range-Match einer Accept-Language-Marke auf eine Angebotsprache.

    Exakter Match gewinnt implizit (wird an anderer Stelle vorrangig
    behandelt); sonst genügt Passung auf dem primären Teilstrich
    ('fr-CH' passt zu 'fr', 'en-US' passt zu 'en') — de-ch bleibt davon
    unberührt, denn niemand schreibt 'de-' allein und meint die Schweizer
    Variante; 'de' trifft 'de-ch' NICHT (Eigenübersetzung, kein Ableich).
    """
    if markenbereich == angebot:
        return True
    return (
        markenbereich.startswith(angebot + "-")
        and angebot.count("-") == 0
    )


def loese_sprache(nutzer_sprache: str | None, accept_language: str | None) -> str:
    """Resolver-Kette (bindend, Issue #26) — siehe Moduldokumentzeile.

    ``nutzer_sprache`` ist der Wert aus ``users.sprache`` (oder None),
    ``accept_language`` der ROHE Request-Kopf (oder None).
    """
    # (1) Gespeicherte Nutzersprache — nur bei angebotenem, wohlgeformtem Wert.
    if nutzer_sprache:
        marke = _normalisiere(nutzer_sprache)
        if marke in ANGEBOT_SPRAECHEN:
            return marke

    # (2) Accept-Language: q-Abstieg, innerhalb gleicher q exakt vor Präfix.
    if accept_language:
        bereiche = _accept_language_rangfolge(accept_language)
        # Exakt-Matches zuerst (alle q-Stufen), dann Präfix-Matches —
        # sonst schlüge ein Präfixpass des zweitrangigen Bereichs einen
        # exakten Pass des nächsthöheren.
        for bereich, _q in bereiche:
            if bereich in ANGEBOT_SPRAECHEN:
                return bereich
        for bereich, _q in bereiche:
            for angebot in sorted(ANGEBOT_SPRAECHEN):
                if _passt_zu(bereich, angebot):
                    return angebot

    # (3) Fallback.
    return SPRACHE_STANDARD


def fehlertext(schluessel: str, platzhalter: dict[str, str] | None = None) -> dict:
    """Fehlertext-Nachricht im Antwortvertrag des Issues: NUR Key +
    Platzhalter-Dict. Der FE löst ``key`` gegen die aktive Sprachdatei auf
    und ersetzt ``{name}``-Platzhalter — der Backend liefert niemals einen
    Fertigtext in einer bestimmten Sprache."""
    return {"key": schluessel, "platzhalter": dict(platzhalter or {})}


def anfangssprache(accept_language: str | None) -> str:
    """INIT einer NEUANGELEGTEN users-Zeile (TB-23b, Issue #27).

    Stufe 2 der Resolver-Kette, bewusst OHNE Stufe 1: Es gibt (noch) keine
    gespeicherte Wahl des Benutzers — matcht der Accept-Language-Kopf des
    anlegenden Requests, bekommt die Zeile diesen Wert; ohne Kopf gilt der
    Fallback 'de'. Für BESTEHENDE Zeilen (users.sprache gesetzt oder NULL)
    greift diese Funktion nicht — NULL bewusst zu belassen ist die bessere
    Wahl: der Renderer fällt dynamisch auf den Kopf des JEWEILIGEN Abrufs
    zurück statt auf eine einmal geratene Konstante.
    """
    return loese_sprache(None, accept_language)
