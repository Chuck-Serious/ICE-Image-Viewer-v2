"""Wartungsmodus-Gatter (#36, Welle 6b, Block 3) — Voll-503 an EINEM Ort.

Abgedeckte Nahtstellen:
(G) Modus-Gating: Mitte-Sektion anonym (wie angemeldet — das Gate sitzt
    VOR jeder Sessionauflösung): App-Routen 503 (HTML-Wartungsseite),
    Ausnahmen MINIMAL /healthz + statische Assets (200), nach
    Modus-Ende 200 (Feld wartung am /healthz-Gattung spiegelt das Bit).
(H) CRASH-SAFE / BOOT-Räumer: hängengebliebene Marke stirbt beim
    App-Neustart (lifespan), ohne Handmaßnahme.
(I) Wartungsbildschirm: deutsche Default-Texte + I18N-Naht
    (wartung.*-Keys, vier Locales), sanfter Healthz-Poll
    (~10 s + Jitter) mit EINEM Timeout-Handle, Self-Reload nach
    Modus-Ende, 'Neu laden' nur für Ungeduldige.
"""

import pathlib

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.wartung import (
    hebe_wartungsmodus_aus,
    ist_wartungsmodus_aktiv,
    setze_wartungsmodus,
    wartungs_marke,
)


def _settings(wurzel: pathlib.Path) -> Settings:
    medien = wurzel / "images"
    medien.mkdir(parents=True, exist_ok=True)
    return Settings(
        media_path=str(medien),
        db_path=str(wurzel / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
    )


def test_marke_rundreise_ist_idempotent(tmp_path):
    db_pfad = str(tmp_path / "viewer.sqlite3")
    assert ist_wartungsmodus_aktiv(db_pfad) is False
    erste = setze_wartungsmodus(db_pfad)
    zweite = setze_wartungsmodus(db_pfad)
    assert erste == zweite == wartungs_marke(db_pfad)
    assert ist_wartungsmodus_aktiv(db_pfad) is True
    assert hebe_wartungsmodus_aus(db_pfad) is True
    assert hebe_wartungsmodus_aus(db_pfad) is False  # fehlende Marke ist OK
    assert ist_wartungsmodus_aktiv(db_pfad) is False


def test_gate_sperrt_app_routen_oeffnet_minimal_ausnahmen(tmp_path):
    """Voll-503 über ALLE App-Routen (Variante B, bindend) — anonym wie
    angemeldet, denn das Gate sitzt VOR jeder Sessionauflösung.
    Ausnahmen bewusst minimal: /healthz + /static/* + /favicon.ico."""
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings=settings))
    with client:
        # Ohne Marke: alles offen (Gesamtregression des Gatters):
        assert client.get("/").status_code == 200
        assert client.get("/api/albums").status_code == 200

        # Modus an:
        setze_wartungsmodus(settings.db_path)

        # Lesende wie schreibende App-Routen komplett gesperrt:
        for pfad in ("/", "/admin", "/api/albums"):
            antwort = client.get(pfad)
            assert antwort.status_code == 503, f"{pfad} nicht gesperrt"
            assert "text/html" in antwort.headers["content-type"]
        # Schreibende App-Routen ebenfalls gesperrt (Post-Hitmuster):
        antwort = client.post("/api/images/x/seen")
        assert antwort.status_code == 503

        # Ausnahmen:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["wartung"] is True
        assert client.get("/static/js/i18n.js").status_code == 200
        assert client.get("/favicon.ico").status_code == 200

        # Modus aus — selbst wieder bedienbar (Poll-Hebel wirkt):
        hebe_wartungsmodus_aus(settings.db_path)
        assert client.get("/").status_code == 200
        assert client.get("/healthz").json()["wartung"] is False


def test_wartungsseite_traegt_sprache_poll_naht_und_reload(tmp_path):
    settings = _settings(tmp_path)
    client = TestClient(create_app(settings=settings))
    setze_wartungsmodus(settings.db_path)
    try:
        # Deutsch (Fallback-Resolver ohne Kopf):
        deutsch = client.get("/", headers={})
        assert deutsch.status_code == 503
        assert 'lang="de"' in deutsch.text

        # Französisch über den Accept-Language-Kopf (Präfixpass des
        # Resolvers — bewusst OHNE exakt angebotene Marke im Kopf):
        franz = client.get("/", headers={"Accept-Language": "fr-FR"})
        assert 'lang="fr"' in franz.text

        # Poll-Naht: sanfter Takt (~10 s + Jitter), i18n-Naht, Self-Reload:
        for naht in (
            "POLL_BASIS_MS = 10000",
            "POLL_JITTER_MS = 2000",
            "setTimeout(tick",
            "window.location.reload()",
            "wartung.hinweis",
            "/static/js/i18n.js",
        ):
            assert naht in deutsch.text, f"Poll-/I18N-Naht fehlt: {naht}"
    finally:
        hebe_wartungsmodus_aus(settings.db_path)


def test_boot_raeumer_hebt_haengengebliebenen_modus(tmp_path):
    """CRASH-SAFE-Pflichtteil: eine hängengebliebene Marke (Crash im
    Pflege-Lauf) stirbt beim App-Neustart — kein Dauer-Aussperrzustand."""
    settings = _settings(tmp_path)
    setze_wartungsmodus(settings.db_path)
    assert pathlib.Path(wartungs_marke(settings.db_path)).exists()

    with TestClient(create_app(settings=settings)) as client:
        assert pathlib.Path(wartungs_marke(settings.db_path)).exists() is False
        assert client.get("/healthz").json()["wartung"] is False
