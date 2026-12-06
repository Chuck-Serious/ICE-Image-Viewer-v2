# Review-Dossier (Eingabe für strukturierten Review-Termin)

Stand: 2026-12-06 · entwickelt in Session vom 05.–06.12. · **Termin: offen (User-Entscheid, evtl. mit frischem Kontext-Window)**

## Scope des Reviews

Diff-Basis: `8f3ece3` (Integration TB-3/5/6/7) … `HEAD` auf `develop`.
Enthalten: TB-8-Merge (`c501562`) + sechs Prototyp-Hotfix-Commits + Support-Infrastruktur.

## Entscheidungen, die der User bereits getroffen hat

1. **Build-Badge bleibt** (sichtbarer Hash unten im Viewer, `{{ statik_v }}`).
2. **Review später, gebündelt** — keine weiteren Spot-Fixes vor dem Review ohne User-Rücksprache.
3. Alben-Galerie als echte Ebene → TB-11-Scope (im ADR-0005 vermerkt), keine Umlotung auf TB-8.
4. Immer Echo an den User: aktueller Build-Hash im Freigabe-Bericht, Abgleich mit dem Badge im Browser.

## Hotfix-Trail seit `8f3ece3` (chronologisch, mit Klassifikationsvorschlag)

| Commit | Inhalt | Vorschlag |
|---|---|---|
| `5247af5` | `check_same_thread=False` (SQLite-Thread-Race unter Browser-Parallelität, 500er auf `seen`/Bilddatei) + Regressionstest | behalten — echter Produktionsbug, Test fehnesserviert das FastAPI-Dependency-Muster |
| `0641a42`/`072bec5`/`067b4c4` | Test-Handshake geschärft, Typisierung, Import | behalten |
| `ca4332e` | `?v=<Inhaltshash>`-Cache-Breaking für /static + Ungesehen-Fallback (leere Ungesehen-Menge → „alle" + Toast) | behalten; **ADR-Lücke:** Fallback-Regel nur im Code, SPEC/ADR-0005 nicht ergänzt |
| `13805e5` | Cache-Policies-Middleware: HTML `no-cache`, `/api/*` `no-cache` (setdefault), `/static` immutable; + Header-Regressionstests | behalten — wars die transportseitige Lösung des Loops |
| `dfc1161`/`2174b8b` | Diagnostik-Spur in `zeigeLeerzustand` (Caller-Stack sichtbar im Overlay) | **zur Diskussion:** Remove-Datum setzen oder in dezente Debug-Flags überführen |
| `5de47c0` | `/diagnose`-Route (Browser-Selbstauskunft, unbeobachtet nacktes HTML) | **zur Diskussion:** Behalten für Support, aber in Begrenzungszone (nur DEV-ENV) oder entfernen |
| `6fa8158` | **Der Kernfix:** `[hidden]{display:none !important}`-Reset in viewer.css — `#leerzustand{display:flex}` hatte seit TB-8 das Overlay dauerhaft deckend über den funktionierenden Streifen gestellt | behalten; Regressionstest `test_css_respektiert_hidden_attribut` nagelt die Regel |

## Strukturelle Schulden (vom Review zu adressieren)

1. **Doppel-`require_admin`:** Header-Token-Variante (`routes_admin`, `X-Admin-Token`) vs. Konto-basierte Variante (`app/guards.py`). Konsolidierungsbedarf — Zweck trennen (CLI/Ops-Auth vs. Benutzerkontext) und dokumentieren, oder zusammenführen.
2. **`current_user.py` / `current_user_helper.py`:** parallèle Reste aus geteiltem-Checkout-Kriege (TB-3/5/6/7-Welle). Prüfen: noch referenziert? Sonst löschen.
3. **ADR-Lücken:** Ungesehen-Fallback (s.o.) und Cache-Policies als Betriebs-Entscheidung (evtl. ADR-0008-Ergänzung).
4. **`taken_at` NULL by design** bis TB-7-Lese-API — Metadatenzone zeigt Platzhalter; bei Review beachten, kein Bug.
5. **Testkultur:** 95 passed / 5 skipped. Bundle-Beschaffenheit der 5 skipped prüfen (welche Nahtstellen bleiben ungetestet?).
6. **Diagnoseseite/Badge/Spur:** Produktionswürdigkeit (s. Tabelle oben).

## Loop-Post-mortem (3 Fehldiagnosen, 1 Wurzel)

Runde 1: Benutzer existierte nicht (stummer 404) → Runde 2: SQLite-Thread-Race (echter Fix) → Runde 3: Browser-Caching (echte Fixes, 2 Schichten) → **Wurzel: CSS-`[hidden]`-Override.** Lehre (jetzt im Skill fixiert): Per Property nicht genug — computed Style/Screenshot ist die Wahrheit; Wert der DevTools-Nachrichten des Users früh ernst nehmen (User nannte zuerst die richtigen Symptome).

## Offene Punkte für den Review-Termin

- [ ] Issue #8 (TB-8) schließen (diesmal批次 abrechnen mit #9-#12-Mapping)
- [ ] Nächste Ticket-Welle: TB-9 (Filter/Sortierung Backend-Verankerung)? Priorisierung mit User sprechen
- [ ] Demo-Mediums-Besonderheiten: Mini-JPEG/PNG-Platzhalter → Realfoto-Vorschau vor User-Rollout nötig
- [ ] SLA der Skipped-Tests klären

---
## Review-Ergebnis (2026-12-06 Abend, zwei unabhängige Prüfer)

Verdikt: beidseitig `passed:false` (fail-closed) — 2 Security-Fundstücke, 3 Logikfehler, 12 Schulden.
P0-Sofort-Remediation gleicher Abend erledigt (@ `4995ece` ROT/GRÜN + `82a92f6`):

| Befund (Quelle) | Remediation | Status |
|---|---|---|
| Zonen permanent display:none (Frontend, empirisch) — URSPRUNCH: meine `[hidden]!important`-Regel + Stub `zeigeZoneAngemessen` | oeffneZone/schliesseZone setzen `zone.hidden`; Stub entfernt; ROT/GRÜN-Commit; browserverifiziert (alle 4 Übergänge) | ✅ erledigt |
| boot() lässt Initialisierungsfehler still versinken | try/catch um Ladekaskade → Leerzustand+console.error | ✅ erledigt |
| Gesten-Spurhygiene: pointercancel/doppelter down → Phantomgesten + Map-Leak | Spurverwurf bei cancel + bei erneutem down; frischer Start | ✅ erledigt |
| /diagnose innerHTML-XSS + Cache-Header-Lücken (/diagnose, /favicon.ico) | textContent/replaceChildren; no-cache erweitert; Header-Smoke grün | ✅ erledigt (Produkt-Flag-Beschluss offen) |
| dev_login unauthentifiziert ohne Rate-Limit (Backend, fail-Grund) | Env-Gate schützt; für PROD: Rate-Limit oder Shared-Secret | ⏳ beschließen |
| /diagnose ungeschütztes Info-Leak-Endpoint | Proto ok; Prod: ENV-Flag/Auth | ⏳ beschließen |

Offene Schuldenliste (bewusst NICHT im Sofortlauf, für Ticket-/Refactoring-Welle):
Connection-Factory ×3 konsolidieren; Cookie-Helper extrahieren; require_admin umbenennen
(Konto vs. Header); statik_version() cachen (mtime); Zonen-Toggle-Zentralisierung;
STATUS-Entkopplung (SEITENGROESSE-Hardcodes); Warn-Log bei gesetztem DEV_AUTOLOGIN.

---
## GUI-Verhalten-Backlog (User, Abend 2026-12-06 — arbeitet MORGEN nach großem Review strategisch ab, mit Matt-Pocock-Skills)

1. Metadaten bleiben aufgeklappt beim Albumwechsel in ein 'alles gesehen'-Album mit Filter 'ungesehen' → sollten schließen (kein Bild → keine Metadaten).
2. Metadaten müssen KONDITIONELL automatisch schließen: bei Öffnen der Einstellungen ODER wenn der Streifen leer wird — aber NICHT wenn der Nutzer sie aktiv zum Favorisieren-Mehrfachmarkieren nutzt (Intent-Unterscheidung nötig!).
3. User-Selbstreflexion: „Dieses GUI-Verhalten gibt noch vieles zu Bedenken" → eigener Strategy-Termin: Zonen-Lebenszyklen (öffnen/schließen/auto-schließen/Edge-States) als zusammenhängendes Design-Thema (Kandidat: eigenes ADR oder Update ADR-0005), NICHT als Einzelfixes.
4. Kreis状的 Fix-Muster der Session (Overlay→Zonen→Greifer→Hotspots→…) belegt: UI-State-Machine braucht formale Modellierung (Zustände: logged-out, film-aktiv, film-leer-gesehen, leer-album; Übergänge: hotspots/greifer/keys/swipe/badge — Ereignismatrix statt inkrementeller Guards).
