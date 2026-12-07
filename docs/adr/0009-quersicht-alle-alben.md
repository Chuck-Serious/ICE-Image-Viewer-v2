# ADR-0009: Quersicht „Alle Alben" als eigener paginierter Endpoint

**Datum:** 2026-12-07 · **Status:** Angenommen (Ticket TB-17)

## Kontext
Im Album-Dropdown soll neben den Einzelalben auch „Alle Alben" wählbar sein —
quer über den ganzen Bestand blättern, kombinierbar mit den bestehenden
Ansichtsfiltern (ungesehen, Favoriten, Privat) und Sortierung. Bislang ist die
Bildliste strikt pro Album (GET /api/albums/{name}/images, Sortierung nach
path_rel innerhalb des Albums); Filter laufen clientseitig über
`sichtbareItems()`. Bei ~20.000 Bildern ist eine Quersicht nur sauber
lösbar, wenn der Server sie unterstützt: Pagination muss über
Albumgrenzen hinweg stabil bleiben, und der clientseitige Filter „ungesehen"
verliert ohne Serverunterstützung seine Bedeutung (der Client lädt nur
Fenster, nie den ganzen Bestand).

## Entscheidung
- **Eigener Endpoint GET /api/images/all?page=&page_size=** statt einer
  `'%'-Album-Konvention` im bestehenden Einzelalbum-Endpoint. Die Quersicht
  hat eigene Semantik (albumübergreifende Sortierung, #root-Ausschluss,
  Deckel-Meta), die nicht durch Album-Parameter-Sonderfälle verbogen werden
  soll; die Route ist bewusst VOR der `{path_rel:path}`-Catch-all-Bildroute
  registriert, damit `all` dort nicht verschluckt wird.
- **Sortierung & Pagination:** alle aktiven, für den Betrachter sichtbaren
  Bilder, sortiert nach `(album, path_rel)`, sauber paginiert (page_size
  weiter auf 200 gekappt) — KEIN „alles laden" bei einmal; der Client bleibt
  beim 200er-Chunks-Laden.
- **Deckel-Semantik für „ungesehen":** der Ansichtsfilter bleibt — wie im
  Einzelalbum — clientseitig. Damit er in der Quersicht dennoch Bedeutung
  hat, übergibt der Server zusätzlich nur die ERSTEN 1000 ungegesehenen
  Kandidaten (gleiche Sichtbarkeits-/Sortierregeln, `image_views`-LEFT-JOIN
  pro Betrachter; ohne Session gilt jedes sichtbare Bild als ungegesehen).
  Die Gesamtzahl wird daneben ehrlich weitergezählt; Deckel, Gesamtzahl,
  Kürzungsvermerk und Erklärung stehen im Response-Meta unter
  `meta.ungesehen` (`deckel`, `kandidaten`, `gesamt`, `gekuerzt`, `hinweis`).
- **`#root` bleibt außen vor:** der Technikordner (Stamm, Logo.png,
  User-Entscheid 2026-12-07) taucht in der Quersicht nicht auf
  (`album != '#root'`). Die Einzelalbum-Adresse `%23root` bleibt davon
  unangetastet.
- **Index:** zusammengesetzter Index `idx_images_album_path_rel (album,
  path_rel)` in `catalog.SCHEMA_SQL` ergänzt (idempotent) — die LIKE-freie,
  albumungebundene Querliste läuft darüber als Indexbereichs-Scan statt
  per Sortier-Temporärdatei.
- **Privatsphäre 1:1 (ADR-0006):** derselbe `NOT EXISTS`-Sichtbarkeitsfilter
  wie im Einzelalbum zieht durch Body, `total` UND die Kandidatenmenge im
  Meta — private Bilder bleiben für Nicht-Berechtigte vollständig
  ausgeblendet, ihre Existenz ist auch über Meta-Auszählungen nicht ratbar
  (nur kleinere neutrale Zahlen, keine Ids).

## Konsequenzen
- Zwei Bildlisten-Endpoints mit getrennter Semantik (Einzelalbum /
  Quersicht): jede Sicht ihre eigene, klar benannte Adresse statt
  Magic-Werte im Albumnamen.
- Das Meta wächst um die Kandidatenliste (bis zu 1000 Pfade) — begrenzt und
  nur in der Quersicht; Einzelalbum-Antworten bleiben schlank.
- Die 1000er-Grenze ist eine Zahl im Code (`UNGESEHEN_KANDIDATEN_DECKEL`);
  sie definiert, wo „ungesehen" in der Quersicht praktisch endet — größerer
  Bestand braucht später Nebenaufträge (z. B. Serverfilter), nicht mehr
  Candidate-Transport.
- FE: Dropdown trägt den Pseudoeintrag `ALLE_ALBEN`, Bildwechsel innerhalb
  der Quersicht markieren Albumwechseln in den Neighbor-Captions
  (Album-Präfix ab dem 2. Album, nur auf den `position:absolute`-Captions;
  die Mittenzelle bleibt beschriftungsfrei).
