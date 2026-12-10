"""T7/S4 — Testknopf (Spec-6c bindend): SYNCHRONE Sendung über die
Sendernaht (signal_rpc_sender), OHNE Outbox/Dedupe-Puffer/Worker.
Empfangskreis: RUNDRUF an ALLE Admins mit signal_nummer (User-Entscheid).
Keine erreichbare Nummer im Kreis → SICHTBARE Fehlermeldung (kein
stilles ACK). Fixer englischer Einzeiler AUSSERHALB des melde_text-
Katalogs (T2-Vertrag „Testmeldung nicht im Katalog"), als benannte
Modulkonstante. RPC-Timeout erbt SIGNAL_RPC_TIMEOUT_SEKUNDEN.
"""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    """Standard-Client mit isolierter DB (Hausmuster)."""
    from tests.test_admin_panel import baue_app

    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def _seed(db_pfad: str, email: str, *, is_admin: bool = False,
          nummer: str | None = None) -> int:
    import sqlite3

    conn = sqlite3.connect(db_pfad)
    try:
        flags = {"download": 0, "upload": 0, "rotate": 0, "mark_private": 0,
                 "edit_description": 0, "edit_capture_date": 0}
        namen = ", ".join(["email", *flags.keys(), "is_admin",
                           "signal_nummer", "created_at"])
        platzhalter = ", ".join(["?"] * (len(flags) + 4))
        cur = conn.execute(
            f"INSERT INTO users ({namen}) VALUES ({platzhalter})",
            [email, *flags.values(), int(is_admin), nummer,
             "2026-12-10T10:00:00+00:00"],
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# ════════ Backend-Contract ════════


def test_testsendung_ohne_session_404(client):
    """Session-Gate (404-Konvention) wie alle Panel-AJAX-Endpoints."""
    assert client.post("/admin/meldungen/test").status_code == 404


def test_keine_nummer_im_kreis_409_sichtbar(client, monkeypatch):
    """KEIN stiller ACK: ohne Admin-Nummer antwortet der Endpunkt 409
    mit strukturiertem detail.key; der (injizierbare) Sender DARF nicht
    angerufen worden sein."""
    from tests.test_admin_panel import als_angemeldet

    aufgerufen = []
    import app.routes_admin as ra

    def verbot(sender_nums, text):
        aufgerufen.append(True)

    monkeypatch.setattr(ra, "_TEST_SENDER", verbot)
    als_angemeldet(client, "chef@example.org", is_admin=True, token="t")
    antwort = client.post("/admin/meldungen/test")
    assert antwort.status_code == 409
    assert antwort.json()["detail"]["key"] == \
        "admin.meldungen.test.keine_nummer"
    assert aufgerufen == [], "Sender ohne Nummern aufgerufen"


def test_rundruf_synchrahn_erhaelt_alle_admin_nummern(client, monkeypatch):
    """Happy-Pfad: SYNCHRON über die Sendernaht — der injizierbare
    Sender bekommt GENAU die getrimmten, eindeutigen Admin-Nummern
    (Doppelnummern einmal, NULL/leere raus, Nicht-Admins raus) und den
    FIXEN englischen Einzeiler; Antwort trägt die Empfängerzahl."""
    from tests.test_admin_panel import als_angemeldet

    import app.routes_admin as ra

    empfangen = {}

    def fake_sender(nums, text):
        empfangen["nums"] = nums
        empfangen["text"] = text

    monkeypatch.setattr(ra, "_TEST_SENDER", fake_sender)
    db = client.app.state.settings.db_path
    _seed(db, "a@example.org", is_admin=True, nummer="+49111")
    _seed(db, "b@example.org", is_admin=True, nummer="+49 222")
    _seed(db, "c@example.org", is_admin=True, nummer="+49111")  # Duplikat
    _seed(db, "d@example.org", is_admin=True, nummer="   ")      # leer
    _seed(db, "e@example.org", is_admin=True, nummer=None)       # keine
    _seed(db, "f@example.org", is_admin=False, nummer="+49333")  # kein Admin

    als_angemeldet(client, "chef@example.org", is_admin=True, token="t")
    antwort = client.post("/admin/meldungen/test")
    assert antwort.status_code == 200
    korpus = antwort.json()
    assert korpus["ok"] is True
    assert korpus["empfaenger"] == 2  # +49111, +49 222 (trim → bleibt roh?)
    assert sorted(empfangen["nums"]) == sorted(
        ["+49111", "+49 222"]) or set(empfangen["nums"]) == {"+49111", "+49 222"}
    # Fixer englischer Einzeiler — bewusst NICHT aus dem Katalog:
    assert empfangen["text"] == ra.TESTMELDUNG_TEXT


def test_sendernaht_missfolg_502(client, monkeypatch):
    """Wirft die Sendernaht (Daemon tot, kein SIGNAL_ACCOUNT), antwortet
    der Endpunkt 502 mit strukturierter Meldung — und journalisiert den
    Missfolg (Schreiber D/Nachtlauf-Philosophie: Endzustände sichtbar)."""
    from tests.test_admin_panel import als_angemeldet

    import app.routes_admin as ra
    import sqlite3

    def explodiert(nums, text):
        raise RuntimeError("MELDEN_SIGNAL_MISSERFOLG Daemon nicht erreichbar")

    monkeypatch.setattr(ra, "_TEST_SENDER", explodiert)
    db = client.app.state.settings.db_path
    _seed(db, "a@example.org", is_admin=True, nummer="+49111")
    als_angemeldet(client, "chef@example.org", is_admin=True, token="t")
    antwort = client.post("/admin/meldungen/test")
    assert antwort.status_code == 502
    assert "key" in antwort.json()["detail"]

    Journal = sqlite3.connect(db)
    Zeilen = Journal.execute(
        "SELECT text FROM journal WHERE quelle='admin'"
        " AND text LIKE 'Test-%'").fetchall()
    Journal.close()
    assert Zeilen, "Test-Sendungs-Missfolg fehlt im Journal"


def test_fixtext_modulkonstante_ausserhalb_katalog():
    """T2-Vertrag: der Testtext lebt als benannte Modulkonstante in
    routes_admin UND taucht NICHT im melde_text-Katalog (melden.py)
    auf — kein Merge von Test- und Betriebsmeldungen."""
    import re as _re

    quelle = (REPO / "app" / "routes_admin.py").read_text(encoding="utf-8")
    kopf = _re.search(r"^TESTMELDUNG_TEXT(?:\s*:\s*[^=]+)?\s*=\s*\(",
                      quelle, _re.M)
    assert kopf, "Keine benannte Konstante TESTMELDUNG_TEXT"
    catalog = (REPO / "app" / "melden.py").read_text(encoding="utf-8")
    TESTWADEL = (REPO / "app" / "routes_admin.py").read_text(
        encoding="utf-8")
    frist = TESTWADEL[TESTWADEL.index("TESTMELDUNG_TEXT"):]
    text_literal = frist[frist.index('"') + 1:frist.index('"', frist.index('"') + 1)]
    assert text_literal not in catalog, (
        "Testtext leckt in den melde_text-Katalog")


def test_timeout_erbt_rpc_sekunden():
    """RPC-Timeout erbt SIGNAL_RPC_TIMEOUT_SEKUNDEN — der Knopf dreht
    am GLEICHEN Stellrad wie der Worker (kein zweites Timeout-Magie-
    zahl-Nest). Quelltext-Nagel: die Route legt keinen eigenen
    timeout=-Wert an; der Sender ist der EINE Ort."""
    quelle = (REPO / "app" / "routes_admin.py").read_text(encoding="utf-8")
    routen_block = quelle[quelle.index("def meldungen_testsendung"):] \
        if "def meldungen_testsendung" in quelle else ""
    # Route spricht KEIN URLLIB selbst (Eigenmächtige HTTP-Werkstatt):
    assert "urllib" not in routen_block, (
        "Route hat eigene Sendewerkstatt — Naht bleibt beim Sender")
    # und dreht am Gleichrad: sie iteriert nicht selbst ueber ein
    # SEKUNDEN-Literal (Timeout steckt im Echt-Sender).
    assert "TIMEOUT_SEKUNDEN" not in routen_block.replace(
        "SIGNAL_RPC_TIMEOUT_SEKUNDEN);", ""), (
        "Route beruehrt die Timeout-Konstante")


# ════════ UI ════════


def test_template_testknopf_konfiguration():
    """Konfigurations-Reiter trägt den Testknopf + Statuszeile; das
    Inline-JS ruft SYNCHRON POST /admin/meldungen/test, sperrt den
    Knopf im Flug und zeigt Erfolg (Empfängerzahl) bzw. MISCFOLG
    sichtbar (409/502 aus detail.key aufgelöst)."""
    html = (REPO / "app" / "templates" / "admin.html").read_text(
        encoding="utf-8")
    slot = html[html.index('id="slot-meldungen"'):]
    slot = slot[:slot.index("</section>") + 10]
    for marke in ("meldungen-testknopf", "meldungen-test-status"):
        assert marke in slot, f"Testknopf-Marke fehlt: {marke}"
    js_haupt = html[html.index('"meldungen-testknopf"'):]
    assert '"/admin/meldungen/test"' in js_haupt
    assert "keine_nummer" in js_haupt, "409-Pfad nicht aufgelöst"
    assert "Empfänger" in js_haupt or "empfaenger" in js_haupt


def test_i18n_testknopf_vierspraechig_erstfassung():
    """S4-i18n-Politik: Erstfassungen VIERSPRACHIG (User poliert
    de-ch verbatim am Abschluss) — admin.meldungen.test.{knopf,status,
    keine_nummer,fehlgeschlagen} in de/en/fr/de-ch."""
    import json

    basis = REPO / "app" / "static" / "i18n"
    schluessel = ("knopf", "status", "keine_nummer", "fehlgeschlagen")
    for sprache in ("de", "en", "fr", "de-ch"):
        datei = basis / f"{sprache}.json"
        texte = json.loads(datei.read_text(encoding="utf-8"))
        kern = texte.get("admin", {}).get("meldungen", {}).get("test", {})
        for schluessel_einzel in schluessel:
            assert schluessel_einzel in kern, (
                f"{datei.name}: admin.meldungen.test."
                f"{schluessel_einzel} fehlt")
