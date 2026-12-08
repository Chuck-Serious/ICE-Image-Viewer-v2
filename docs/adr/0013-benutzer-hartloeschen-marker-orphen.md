# ADR-0013: Benutzer-Hartlöschen — Marker-Orphen und FK-Integrität

- **Status:** Angenommen (TB-19d, Issue #22, 2026-12-08)
- **Kontext:** ADR-0003 (Portal-Auth), ADR-0006 (Datenmodell/Ratbarkeit)

## Kontext

`Sperren` (TB-19b, `users.gesperrt`) ist die Primäraktion gegen unerwünschte
Konten. Für das endgültige Entfernen existiert ein geschützter Sonderpfad
(`DELETE /admin/users/{id}?marker_mit=0|1`, Panel: Benutzerverwaltung) mit
ausdrücklicher Entscheidung über die Bildmarker des Kontos (`image_views`,
`favorites`, `private_marks`), nie stillschweigend.

## Prüfung: Sind FOREIGN KEYs aktiv?

**Nein.** `app/db.open_database` schaltet ausschließlich
`PRAGMA journal_mode=WAL` — `PRAGMA foreign_keys` bleibt auf dem
SQLite-Default `OFF`. Die in `catalog.SCHEMA_SQL` /
`views_state._SCHEMA_SQL` / `schema._PORTAL_SCHEMA` deklarierten
`REFERENCES users(id)`-Klauseln sind also überall Deklaration, nicht
Erzwingung; ein `DELETE FROM users` scheitert heute Nirgendwo, produziert
aber faktisch Waisenzeilen in allen Referenztabellen.

## Entscheidung

1. **Variante (a) `marker_mit=0` — Orphen ist gewollt.** Nur die
   `users`-Zeile fällt; die drei Marker-Zuordnungstabellen bleiben
   zeilengenau wie zuvor. Begründung:
   - *Kein Datenverlust ohne Opt-in*: Die Warnung im Panel nennt den
     Zähler; die Checkbox ist der Opt-in für Variante (b). Was der Admin
     nicht explizit wählt, wird nicht zerstört.
   - *Trägheit, nicht Wiederbelebung*: Jede Markerabfrage läuft über die
     Sitzung/gelisteten Nutzer — Waisenzeilen an einer toten `user_id`
     sind in allen Sichtungen unsichtbar. Ein Wiederanlauf-Konto mit
     derselben E-Mail bekommt eine NEUE id (AUTOINCREMENT) und erbt die
     Waisen NICHT (getestet: `test_variante_a_waisen_sind_traege_
     nicht_wiederbelebt`).
   - *Bewusste Ausnahme `private_marks`*: Die Zeile trägt das globale
     Bildmerkmal 'privat' mit `marked_by` als Historie; sie überlebt in
     Variante (a), das Bild bleibt damit privat mit einem Verweis auf ein
     gelöschtes Konto. Das ist akzeptiert: dieses Detail ist datenbank-
     konsistent (kein FK-Bruch möglich), und Variante (b) bietet den
     sauberen Weg ('Bild wird wieder öffentlich').
   - Aufräumverantwortung für echte Altlasten (Waisen toter Konten)
     gehört in die DB-Pflege (Issues #35/#36), nicht in diesen Pfad.

2. **Variante (b) `marker_mit=1` — expliziter Raumlauf.** `DELETE FROM
   image_views/favorites WHERE user_id = ?` und `DELETE FROM private_marks
   WHERE marked_by = ?` vor dem Nutzer-DELETE; die `images`-Zeilen selbst
   bleiben unangetastet (Zuordnungen fallen, Katalog nicht).

3. **Kontoinfrastruktur fällt in BEIDEN Varianten**: `devices` (Sitzungen
   sterben faktisch — der Join in `sitzung_aus_cookie` findet keine
   Nutzerzeile mehr) und ungenutzte `invite_codes`. `pending_requests`
   bleibt bewusst: Anfragen leben auf E-Mail-Ebene; ihre Freigabe
   erzeugt das Wiederanlauf-Konto.

## Ratebarkeit (ADR-0006)

Die Marker-Zähler (einschließlich der Existenz privater Markierungen)
liegen ausschließlich hinter `erfordere_panel_admin` (404 für Nicht-Admins,
gleicher Körper wie eine unbekannte Route) — Admin-only-Insight im Panel
ist ausdrücklich ok.

## Konsequenzen

- Der Sonderpfad verlässt sich NICHT auf DB-Erzwingung: Der Waisen-Entscheid
  ist im Endpunkt und in `tests/test_hartloeschen.py` abgesichert.
- Sollte `PRAGMA foreign_keys=ON` später nachgerüstet werden (DB-Pflege-
  Paket), wird Variante (a) nur mit Vorarbeit wahr: entweder
  `ON DELETE SET NULL`/`CASCADE`-Umbau oder Pflege-Räumer. Bis dahin gilt
  dieser ADR als Legitimation für beide Waisenquellen (historische und
  neue).
