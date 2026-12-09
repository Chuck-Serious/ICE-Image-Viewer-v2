"""TB-23a (#26): JSON-Keyspace — Schema-Vertrag der vier Sprachdateien.

Issue #26 (bindend): app/static/i18n/{de,fr,en,de-ch}.json, Namespaced-
Keys in Dot-Notation ('anmeldung.titel'), Platzhalter-Syntax '{pfad}'.
Genagelt: ALLE VIER Dateien haben EXAKT dieselbe (geflattete) Key-Menge —
fr/en/de-ch sind erstmaschinelle agentische Übersetzungen, Feinschliff
kommt später in TB-23c; die Key-Identität darf dabei NIE kippen.
"""

import json
import pathlib
import re

I18N_ORDNER = pathlib.Path(__file__).resolve().parents[1] / "app" / "static" / "i18n"
SPRACHEN = ("de", "fr", "en", "de-ch")

#: Dot-Notation, Namespaces klein, Segmente [a-z0-9_] ('de-ch' betrifft
#: DATEInamen, nicht Keys); mind. ein Punkt = mind. 2 Ebenen.
KEY_MUSTER = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")

#: Platzhalter-Syntax im Textwert: '{pfad}', Namen wie Keys.
PLATZHALTER_MUSTER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def _flach(objekt, praefix: str = "") -> dict[str, str]:
    """Nested-Dict → {dotted.key: wert}; Blätter MÜSSEN Strings sein."""
    flach: dict[str, str] = {}
    for schluessel, wert in objekt.items():
        pfad = f"{praefix}{schluessel}"
        if isinstance(wert, dict):
            flach.update(_flach(wert, pfad + "."))
        else:
            flach[pfad] = wert
    return flach


def _lade(sprache: str) -> dict:
    return json.loads(
        (I18N_ORDNER / f"{sprache}.json").read_text(encoding="utf-8")
    )


def test_alle_vier_dateien_existieren_und_sind_schluesselobjekte():
    for sprache in SPRACHEN:
        datei = I18N_ORDNER / f"{sprache}.json"
        assert datei.is_file(), f"Sprachdatei fehlt: {datei.name}"
        inhalt = _lade(sprache)
        assert isinstance(inhalt, dict) and inhalt, (
            f"{datei.name} ist kein nichtleeres Objekt"
        )


def test_alle_vier_dateien_haben_exakt_gleiche_key_menge():
    mengen = {
        sprache: set(_flach(_lade(sprache)))
        for sprache in SPRACHEN
    }
    basis = mengen["de"]
    assert basis, "de.json hat keine Keys (Extraktionsquelle leer?)"
    for sprache in SPRACHEN[1:]:
        fehlen = basis - mengen[sprache]
        zusaetzliche = mengen[sprache] - basis
        assert not fehlen and not zusaetzliche, (
            f"Key-Menge von {sprache}.json weicht von de.json ab "
            f"(fehlen: {sorted(fehlen)}, zusätzliche: {sorted(zusaetzliche)})"
        )


def test_keys_sind_namespaced_dot_notation():
    for sprache in SPRACHEN:
        for schluessel in _flach(_lade(sprache)):
            assert KEY_MUSTER.fullmatch(schluessel), (
                f"Key '{schluessel}' in {sprache}.json ist keine "
                "Namespaced-Dot-Notation"
            )


def test_werte_sind_nichtleere_strings_mit_sauberer_platzhalter_syntax():
    mengen = {sprache: _flach(_lade(sprache)) for sprache in SPRACHEN}
    # Platzhalter-NAMEN je Key sind sprachübergreifend identisch (FE
    # ersetzt '{name}' aus einemDict — dictsingatur muss konstant sein):
    namen_pro_key: dict[str, set[str]] = {}
    for sprache, flach in mengen.items():
        for schluessel, wert in flach.items():
            assert isinstance(wert, str) and wert.strip(), (
                f"Wert von '{schluessel}' in {sprache}.json leer/kein String"
            )
            namen = set(PLATZHALTER_MUSTER.findall(wert))
            if sprache == "de":
                namen_pro_key[schluessel] = namen
            else:
                assert namen == namen_pro_key[schluessel], (
                    f"Platzhalter von '{schluessel}' weichen in {sprache}.json ab"
                )


#: TB-26b (#31): der neue Keyspace der Ansichtsoption 'Nur Geloeschte'
#: samt Restore-Aktion — Identität in ALLEN VIER Sprachen via dem
#: allgemeinen Keymengen-Test oben sichergestellt; dieser Test nagelt
#: zusaetzlich das VORHANDENSEIN (Verschwinden soll laut schlagen).
GELOESCHTE_KEYS = frozenset({
    "geloeschte.option",
    "geloeschte.knopf",
    "geloeschte.hinweis_datei_fehlt",
    "geloeschte.tooltip",
    "geloeschte.wiederherstellen_ok",
})


def test_geloeschte_keyspace_in_allen_vier_sprachen():
    for sprache in SPRACHEN:
        keys = set(_flach(_lade(sprache)))
        fehlen = GELOESCHTE_KEYS - keys
        assert not fehlen, f"{sprache}.json fehlt: {sorted(fehlen)}"


def test_polish_08_keys_in_allen_vier_sprachen():
    """POLISH 0.8: ansicht.ok (OK-Knopf der Einstellungszone) und
    admin.nav.zum_panel (Admin-Einstieg im Viewer + auf der Anmeldemaske)
    existieren SYNCHRON in allen vier Sprachdateien — die Key-Identität
    der vier Dateien bleibt unangetastet (Test darüber)."""
    for sprache in SPRACHEN:
        keys = _flach(_lade(sprache))
        assert keys["ansicht.ok"] == "OK", (
            f"ansicht.ok fehlt/verstümmelt in {sprache}.json")
        assert keys["admin.nav.zum_panel"].strip(), (
            f"admin.nav.zum_panel fehlt/leer in {sprache}.json")


#: #40 Teil 2 (Welle 6b): Keyspace Download-/Share-Knopf + Varianten-Dialog
#: ('JPG oder HEIC?', Default-Vorschlag JPG). Presence-Nagel im
#: GELOESCHTE_KEYS-Muster — die Vier-Sprach-Identität nagelt der
#: allgemeine Keymengen-Test oben; Verschwinden soll hier laut schlagen.
TEILEN_VARIANTE_KEYS = frozenset({
    "teilen.knopf",
    "download.knopf",
    "variante.frage",
    "variante.jpg",
    "variante.heic",
    "variante.abbrechen",
})


def test_teilen_und_varianten_keyspace_in_allen_vier_sprachen():
    for sprache in SPRACHEN:
        keys = set(_flach(_lade(sprache)))
        fehlen = TEILEN_VARIANTE_KEYS - keys
        assert not fehlen, f"{sprache}.json fehlt: {sorted(fehlen)}"
        # Kollisionsschutz: die Fragen-Stelle ist GENAU der eine
        # Varianten-Dialogtext (kein generisches 'Nach format fragen').
        assert _lade(sprache)["variante"]["frage"].strip()
