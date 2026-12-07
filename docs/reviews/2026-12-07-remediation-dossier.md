# Review-Dossier: Remediation-Welle TB-13/14/17

Datum: 2026-12-07
Diff-Basis: `888c60c` (Handoff Runde 3) → Head `1855acd` (develop, gepusht)
Vorgaenger: `docs/reviews/2026-12-06-review-input.md`, `2026-12-07-second-pass.md`
(SCOPE-REGEL: Dieser Durchgang umfasst GENAU die Diff-Aenderungen seit 888c60c — die drei Feature-Merges TB-14/TB-13/TB-17 und die Remediation-Ketten. Altlasten aus den Vorgaenger-Dossiers sind hier NICHT enthalten.)

## Scope

3 Feature-Commits + 3 Merge-Commits (TB-14, TB-13, TB-17),
darauf Remediation: 4 Commits Backend (ROT/GRUEN/DOKU) + 2 Commits Frontend (ROT/GRUEN) + 1 Merge.
Suite: 153 passed / 5 skipped / 0 failed (Baseline 141).

## Review-Setup

Zwei-Achsen-Review (Parallele Subagents, frische Kontexte):
- Standards-Achse: 0 harte Verstoesse, 8 Judgement Calls (Fowler-Baseline + ADR/GLOSSARY-Pruefung).
- Spec-Achse: 3 partielle Anforderungen, 5 Scope-Creep-Items, 3 'falsch wirkend'-Warnungen (Quellen: Issues #13/#14/#17).

## Hotfix-/Remediation-Tabelle

| Finding (Review) | Achse | Massnahme | Commit | Status |
|---|---|---|---|---|
| Watcher verharrt in `medienstamm-fehlt` ohne Self-Heal (LUKS-Fall) | Spec c | Event-basierte Recovery via Eltern-Observer auf `dirname(MEDIA_PATH)`, isdir-Beweis, Nachhol-Scan; Kante 'Eltern fehlt auch' dokumentiert (ADR-0012) | b143597 | ERL.
| Guarded-Rescan-Scaffold dreifach kopiert | Standards 2 | Kern `app/medienstamm.py::guarded_rescan(medienziele, herkunft)`, alle 3 Aufrufer migriert, doppelte MEDINSTAMM_FEHLT-Blockstelle entfiel | b143597 | ERL.
| WHERE-Fragment/Query 4x in `list_all_images_page`, Kandidatenquery doppelt | Standards 1 | Gemeinsame Queryform `_quersicht_anfrage()`, alle 4 Statements ableiten | b143597 | ERL.
| page_size-Clamp copy-pasted | Standards 3 | Helper `clamp_page_size()`, exakte Grenzsemantik, beide Stellen nutzen ihn | b143597 | ERL.
| Data Clump (media_path, db_path) | Standards 5 | NamedTuple `Medienziele` in Kern + Watcher + CLI | b143597 | ERL.
| Mysterious Name QUERSICHT_ROOT_AUSGESCHLOSSEN | Standards 6 | Rename `ROOT_PSEUDOALBUM` (Wert '#root' unveraendert) | b143597 | ERL.
| Env-Override WATCHER_DEBOUNCE_SEKUNDEN (Scope Creep) | Spec b | Env-Lesepfad entfernt; Default 3,0 s bewusst (User-Entscheid), Konstruktorparam bleibt fuer Tests | b143597 | ERL.
| _DynamicStderrHandler nur fuer pytest | Spec b | Normaler StreamHandler(stderr), Test auf caplog umgestellt | b143597 | ERL.
| healthz-Zaehler ueber AC hinaus | Spec b | /healthz schlank: status/service/media_path/medien_watcher | b143597 | ERL.
| Debounce 3,0 s abweichend von Issue '~1-2 s' | Spec a | **Bewusste Entscheidung** (User 2026-12-07): 3,0 s bleibt, Abweichung in ADR-0012 dokumentiert | d4428da | BEWOHRT.
| FE Caption-Praefix schon bei unbekanntem Album | Spec c | Helper `brauchtAlbumPraefix()`: Praefix nur bei bekanntem Album + echtem Wechsel | 6a6ebc6 | ERL.
| CSS `.strippe-bildunterschrift` wirkt im Einzelalbum (Creep) | Spec b | Scoping `body.quersicht`; Einzelalbum-Rendering identisch zu 888c60c (Diff-geprueft) | 6a6ebc6 | ERL.
| Dead State `ungesehenQuersicht` | Standards 4 | Entfernet samt Meta-Auswertungsrest | 6a6ebc6 | ERL.
| Extra-Toast `quersicht_gewechselt` | Spec b | Entfernet samt TEXTE-Key; Albumwechsel nutzt `TEXTE.album_gewechselt` | 6a6ebc6 | ERL.

## Runtime-Proof

- Dauerstand restartet auf 1855acd: healthz `{"status":"ok","medien_watcher":"aktiv"}`.
- Watcher Live-Test an echten Daten (Trial vor Remediation): Copy in Album Triumph → nach 4 s im Katalog (542→543); Loeschung → nach 4 s soft-delete (→542).
- Serve/Watcher/CLI-RESKIP-Pfad durch gemeinsamen Kern getestet (RECISKI: Exit 0, kein Mut, Logzeile).

## Schulden (bewusst, NICHT im Sofortlauf)

1. conn-DI-Param des rescan-Endpunkts bleibt (bytekompatibel), Bundling beim naechsten Routes-Kontakt.
2. Watcher-Debounce-Konstante zieht spaeter nach `app/config.py` (ADR-0010/0012-Orientierung).
3. Move-Semantik der Flags = Ticket #15 (AD-Rueckstand dokumentiert).
4. 5 skipped Tests: SLA ungeklaert (Altbestand, ausserhalb dieses Scopes).
5. Serve-Rescan loggt neu auch RESCAN_STATISTIK (Journal-Gewinn, dokumentiert) — kein Defekt.
6. Runtime-Optik Quersicht-Captions (Ellipsis) im echten Browser nur serverseitig verifiziert; visuell pruefbar beim naechsten UI-Termin.

## Post-mortem (kurz)

Warum lief es diesmal glatt? Kollisionpraevention via Worktrees+Dateibudget griff: nullMerge-Konflikte
ausser trivialem GLOSSARY (3x, semantisch loesbar). Was besser: TB17-Agent verschob den
Haupt-Worktree eigenmaechtig auf seinen Branch — Worktree-Pflicht fuer ALLE Agents ist bei
Parallelfaehrten zustaendig (bereits diesmal praktiziert, beim TB17-Run nachgeholt).
Zweiter Punkt: 'bestehender 1000er-Deckel im Einzelalbum' aus Issue #17 existierte im Code
nicht — Spec-Issues koennen Faehigkeiten referenzieren, die noch nicht gebaut sind; Frontaer-
Lesepflicht vor Ticketabgabe.

## Offene Tickets nach dieser Welle

TB-9, TB-10, TB-11, TB-12 (Basics), TB-15 (Move), TB-16 (Admin 'Nur Geloeschte'),
#18 (Mouse/Keyboard-Bedienung neben Wischgesten) — Frontier-Empfehlung siehe naechstes Ticketgespraech.
NEU UMRISS (noch ohne Tickets): Admin-Panel (Benutzerverwaltung + Betriebs-Selbstheilung inkl. Timer-Ensure, Mount-Event-Verifizierung) — als naechste Spec-Einheit zu grillen/to-speccen.
