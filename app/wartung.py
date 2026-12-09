"""Wartungsmodus (#36, Welle 6b, Block 3) — Voll-503-Gatter an EINEM Ort.

Spec-Konvention (bindend, Welle-6b-Spec Block 3 / Übergangs-Erfahrung
im Skill): während des nächtlichen Pflegefensters läuft das Paket
(checkpoint/optimize/quick_check/foreign_key_check) nur SAUBER, wenn
kein Anwendungsverkehr konkurrierend schreibt — 'lesend bedienbar' ist
bei einem DB-Pflegefenster eine Fehlklassifikation (die Bildanzeige
selbst schreibt den gesehen-UPSERT). Darum:

- Voll-503 über ALLE App-Routen (Variante B), Ausnahmen bewusst
  minimal: /healthz (Liveness + Wartungs-Flag für den Self-Reload-
  Poll) und statische Assets (/static/*, /favicon.ico) — damit der
  Wartungsbildschirm sich selbst rendert, seine Sprache nachlädt und
  per sanftem Healthz-Poll (~10 s + Jitter) nach Modus-Ende
  SELBSTÄNDIG neu lädt.
- ZENTRAL an EINEM Ort (Middleware), nicht je Route verstreut.
- CRASH-SAFE: das Modus-Bit ist eine Dateimarke neben der DB
  (``<db_path>.wartung``); der Pflege-Lauf hebt sie im ``finally`` auf
  und der App-BOOT-Räumer (lifespan) hebt hängengebliebene Marken beim
  Neustart aus — kein Dauer-Aussperrzustand.

Kein Env-Override, keine zweite Schaltstelle (Creep-Regel): gesetzt und
gehoben wird die Marke ausschließlich vom Pflege-Lauf
(:mod:`app.pflege_cli`) bzw. beim Boot-Räumen.
"""

import logging
from pathlib import Path

from fastapi.responses import HTMLResponse

from app.i18n import loese_sprache

#: Logger wie die Serve-Resilienz (journalfreundliche Erkennungs-Marke).
RESILIENZ_LOGGER = logging.getLogger("ice.resilienz")

#: Endung der Modus-Marke neben der DB-Datei (konventionell erkennbar).
MARKE_ENDUNG = ".wartung"

#: Ausnahmen des Gatters — bewusst MINIMAL (Spec): Liveness und die
#: statischen Assets des Wartungsbildschirms.
HEALTHZ_PFAD = "/healthz"
STATISCH_PRAEFIX = "/static/"
FAVICON_PFAD = "/favicon.ico"

#: Sanfter Healthz-Poll des Wartungsbildschirms (Spec: ~10 s + Jitter).
POLL_BASIS_MS = 10000
POLL_JITTER_MS = 2000


def wartungs_marke(db_pfad: str) -> str:
    """Pfad der Modus-Marke: konventionsstabil neben der DB-Datei."""
    return f"{db_pfad}{MARKE_ENDUNG}"


def ist_wartungsmodus_aktiv(db_pfad: str) -> bool:
    """Modus-Bit lesen (Dateimarke vorhanden)."""
    return Path(wartungs_marke(db_pfad)).exists()


def setze_wartungsmodus(db_pfad: str) -> str:
    """Marke anlegen (idempotent); Liefert den Markenpfad."""
    marke = Path(wartungs_marke(db_pfad))
    marke.parent.mkdir(parents=True, exist_ok=True)
    marke.touch(exist_ok=True)
    return str(marke)


def hebe_wartungsmodus_aus(db_pfad: str, *, protokolliere_rest: bool = False) -> bool:
    """Marke entfernen (idempotent, crash-safe: fehlende Marke ist OK).

    ``protokolliere_rest`` (Boot-Räumer/Finally-Aufhebung): eine noch
    bestehende Marke geht als journalfreundliche Zeile auf
    ``ice.resilienz`` — der Admin sieht, dass ein Rest aufgeräumt wurde.
    """
    marke = Path(wartungs_marke(db_pfad))
    bestand = marke.exists()
    if bestand:
        marke.unlink()
        if protokolliere_rest:
            RESILIENZ_LOGGER.warning(
                "WARTUNGMODUS_REST_BEREINIGT marke=%s", marke
            )
    return bestand


def bau_wartungsseite(sprache: str, statik_v: str) -> str:
    """Der Wartungsbildschirm: eigenständiges HTML mit deutschem
    Default-Text (Hauskonvention der servergerenderten Labels) und
    I18N-Nachladen der aktiven Sprache (wartung.*-Keys, vier Locales);
    sanfter Healthz-Poll als Timeout-Kette mit EINEM Handle (keine
    setInterval-Drift), Self-Reload nach Modus-Ende."""

    template = """<!doctype html>
<html lang="$sprache" data-statik-v="$statik_v">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wartung</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         font-family: system-ui, sans-serif; background: #f4f1ec; color: #1c1b19; }
  #wartung { text-align: center; padding: 2rem; max-width: 32rem; }
  #wartung h1 { font-size: 1.4rem; margin: 0 0 .75rem; }
  #wartung p { line-height: 1.5; }
  #wartung button { margin-top: 1rem; padding: .5rem 1.25rem; font-size: 1rem;
         border-radius: .5rem; border: 1px solid #999; cursor: pointer; }
  .still { color: #777; font-size: .9rem; }
</style>
</head>
<body>
<main id="wartung">
  <h1 id="wartung-titel">Wartung</h1>
  <p id="wartung-hinweis">Der Bilderserver wird gerade gewartet – diese
     Seite lädt von selbst neu, sobald die Wartung abgeschlossen ist.</p>
  <button id="wartung-knopf" type="button">Neu laden</button>
  <p class="still">Poll ~10 s + Jitter · 503</p>
</main>
<script src="/static/js/i18n.js?v=$statik_v"></script>
<script>
(() => {
  "use strict";

  /* Sanfter Healthz-Poll: Timeout-Kette mit GENAU EINEM Handle
     (UI-Periodik-Konvention), Jitter gegen Taschensynchronisierung. */
  const POLL_BASIS_MS = $poll_basis_ms;
  const POLL_JITTER_MS = $poll_jitter_ms;
  let handl = null;

  function plane_fort() {
    const verzoegerung = POLL_BASIS_MS +
      Math.round(Math.random() * POLL_JITTER_MS);
    handl = setTimeout(tick, verzoegerung);
  }

  async function tick() {
    try {
      const antwort = await fetch("/healthz", { cache: "no-store" });
      if (antwort.ok) {
        const zustand = await antwort.json();
        if (zustand && zustand.wartung === false) {
          window.location.reload();
          return;
        }
      }
    } catch (fehler) {
      /* Poll-Aussetzer sind legitim (Netzspinne); weiter im Takt. */
    }
    plane_fort();
  }

  window.addEventListener("beforeunload", () => {
    if (handl) clearTimeout(handl);
  });

  document.getElementById("wartung-knopf")
    .addEventListener("click", () => window.location.reload());

  /* Anmeldehinweis vier-sprachig (wartung.*-Keys in allen Locales);
     der deutsche Default bleibt stehen, falls das Nachladen scheitert. */
  const bereit = window.I18N && window.I18N.bereit;
  if (bereit) {
    bereit.then(() => {
      const tue = [
        ["wartung-titel", "wartung.titel"],
        ["wartung-hinweis", "wartung.hinweis"],
        ["wartung-knopf", "wartung.knopf"],
      ];
      for (const [id, schluessel] of tue) {
        const element = document.getElementById(id);
        if (element) element.textContent = window.I18N.t(schluessel);
      }
    }).catch(() => {});
  }

  plane_fort();
})();
</script>
</body>
</html>
"""
    from string import Template

    return Template(template).substitute(
        sprache=sprache,
        statik_v=statik_v,
        poll_basis_ms=POLL_BASIS_MS,
        poll_jitter_ms=POLL_JITTER_MS,
    )


def installiere_wartungsgatter(app) -> None:
    """EIN Mittlerer Ort des Voll-503-Gatters (Spec-Pflichtteil).

    Registriert die Http-Middleware ALS LETZTE — damit sitzt sie
    außen und schneidet den Verkehr ab, bevor die Cache-Policy-
    Middleware der Web-Schiene oder irgend ein Router läuft.
    """

    @app.middleware("http")
    async def wartungsgatter(request, call_next):
        # Die Marke wird JE Request frisch gelesen — prozessübergreifend
        # zum Pflege-Lauf (Datei ist die Schaltstelle, kein App-State).
        db_pfad = request.app.state.settings.db_path
        if not ist_wartungsmodus_aktiv(db_pfad):
            return await call_next(request)

        pfad = request.url.path
        if (
            pfad == HEALTHZ_PFAD
            or pfad == FAVICON_PFAD
            or pfad.startswith(STATISCH_PRAEFIX)
        ):
            return await call_next(request)

        sprache = loese_sprache(None, request.headers.get("accept-language"))
        statik_v = _statik_v_gedaempft()
        return HTMLResponse(
            bau_wartungsseite(sprache, statik_v), status_code=503
        )


#: Der Inhalts-Hash der Statics wird PRO PROZESS einmal gerechnet
#: (SHA-256 über alle Assets) — der Wartungsbildschirm ist selten Gast,
#: die Antworthöhe trotzdem nicht pro Request hashing.
_CACHED_STATIK_V: list[str] = []


def _statik_v_gedaempft() -> str:
    if not _CACHED_STATIK_V:
        try:
            from app.routes_web import statik_version

            _CACHED_STATIK_V.append(statik_version())
        except Exception:  # noqa: BLE001 — Anzeige-Rückfall, kein Crash
            _CACHED_STATIK_V.append("")
    return _CACHED_STATIK_V[0]
