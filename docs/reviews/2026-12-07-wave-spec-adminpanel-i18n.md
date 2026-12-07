# Wellen-Spec: Admin-Panel, Mehrsprachigkeit, Bedien-Parität (Dezember 2026)

Diese Spec entsteht aus dem Grilling vom 07.12.2026 (User-Interview, 4 Runden).
Sie ETHALT nur die gebaute Welle; globale Rahmendokumente bleiben `../SPEC.md` (Lastenheft) + ADRs.

## W0 · Gültige Entscheide (verbindlich)

1. **15 kleine Tickets statt großen Blöcken** — granular, je einzeln überprüfbar.
2. **Vier vollwertige Sprachen**: `de`, `fr`, `en`, `de-ch` (de-ch ist EIGENE Übersetzung, keine Ableitung). Erstmaschinen-Übersetzung liefert der Agent, User feinschliff später.
3. **Sprachauflösung**: (a) `users.sprache` (explizite Wahl) → (b) bei NEUEN Nutzern initial: `Accept-Language`-Match gegen die vier Angebotssprachen → (c) Fallback `de`. Backend sends *Key + Platzhalter*, FE rendert lokalisiert.
4. **Admin-Panel-Zugang**: Separate Server-Route `/admin`, gleiche Auth-Infrastruktur (Session + `is_admin`), KEINE separate Session-Art. Der Anmeldeseite zeigt den Panel-Button **NUR wenn** eine gültige Session mit `is_admin` existiert (conditional render).
5. **Panelfunktionen** (Verwaltungsfläche, KEIN Blätter-/Browse-Kontext):
   - Benutzerverwaltung: Liste, Ansicht, Freigabe (Pending-Anmeldungen), Sperren, Hartlöschen über geschützten Sonderpfad (Warnung + optional Marker miträumen), Flag-Editierung.
   - Betriebsbereich: Watcher-Livezustand, Rescan-Button + Anzeige letzter `RESCAN_STATISTIK`, Timer-Ensure-Tripel (Aktivieren/Deaktivieren/Status; User-Systemd, kein sudo).
   - Logo-Verwaltung: View/Upload/Delete von Bildern **im MEDIA_PATH-Root (#root)**, echtes Datei-Löschen (Trash-frei, Systemadmin reguliert auf OS-Ebene).
6. **Logo-Rendering**: Pool = Bilddateien direkt im Root (#root) — Upload via App oder Dateisystem (inotify erkennt beides). Anmeldemaske wählt **pro Seitenladen zufällig/rotierend ein Pool-Bild**; kein Cache-Buster, stattdessen `ETag` + `Cache-Control: no-cache` + 304-Abgleich. Logo klein (≤ ~120px) **oberhalb** des Anmeldeformulars; Seitenhintergrund = CSS-Blur **derselben Bilddatei** (kein serverseitiges Blur-Artefakt). Supersedet: Fixname `Logo.png` aus 17dcdfb.
7. **Mehrsprachigkeit-Mechanismus**: JSON-Dateien `app/static/i18n/{de,fr,en,de-ch}.json`, Namespace-Keys (`anmeldung.titel`), dynamisches Nachladen (nur aktive Sprache), `<html lang>` dynamisch, FE-rendering via Key+Platzhalter.
8. **TB-16-Integration**: Admin-Filter „Nur Gelöschte“ im VIEWER (Filtergruppe, nur `is_admin` sichtbar), nicht im Panel. Plus: **`deleted_at`-Guard in der Bild-Serve-Route** (soft-gelöschte → 404) und minimaler **Restore**-Button (nur klickbar wenn Datei existiert; sonst Hinweis „Datei fehlt“).
9. **#18 Bedien-Parität**: Tastatur `Home`/`End` (Wrap), `f` Favorit toggle, `i` Metadaten-Zone, `e` Einstellungs-Zone; Maus Doppelklick=Favorit, Wheel down/up=blättern, Drag=wischgeste (bestehend), Rechtsklick unverändert.
10. **TB-7-Nacherfüllung**: EXIF-Mutations-Fehlerfälle (readonly medium, fs-full, generic) → Modal im `zeigeMedienWegDialog`-Muster, Text via `TEXTE`-Namespace-Key + `{pfad}`-Platzhalter, Backend liefert stabilen Fehlercode.

## W1 · Ticketgraph (15 Tickets, GitHub Issues)

### Faden ADMIN-PANEL
- **TB-19a** Route+Template+Schutz `/admin` (leerer Wirt, conditional Panel-Button auf Anmeldeseite)
- **TB-19b** Benutzerliste + Freigabe (pending/approve) + Sperren
- **TB-19c** Flag-Editor pro Benutzer
- **TB-19d** Hartlöschen mit Sonderpfad (Marker-Warnung, selektives Räumen)
- **TB-19e** Betriebsbereich: Watcher-Status + Rescan-Button + letzte Statistik
- **TB-19f** Timer-Ensure-Tripel (Installieren/Enable/disable/Status, user-Systemd via subprocess)
- **TB-19g** Logo-Verwaltung (View/Upload/Delete im Root; Grenzen: ≤5 MB, png/jpg/webp per Magic-Byte, Filename-Normalisierung auf `logo_<random>`-Konvention für ON-DISK-Klarheit, Serving durch Pool-Selector)

### Faden I18N
- **TB-23a** Mechanismus: JSON-Loading, Key-Lookup mit Platzhalter, `<html lang>`, Resolver-Kette (1)-(3)
- **TB-23b** Nutzerwahl-UI in Einstellungszone + Persistenz in `users.sprache` + Accept-Language-Initialisierung
- **TB-23c** Vollübersetzungen `de` (extrahiert aus TEXTE), `fr`, `en`, `de-ch` (Erstfassung agentisch, feinschliffig durch User)
- **TB-23d** TB-7-Fehlerdialoge mehrlsprachig (Codes → Keys, Modal mit `{pfad}`)

### Faden VIEWER
- **TB-26a** Admin-Filter „Nur Gelöschte“ Backend (Endpoint-Extension, Serve-`deleted_at`-Guard) 
- **TB-26b** FE-Filteroption + Restore-Aktion

### Faden BEDIENUNG
- **TB-27a** Tastatur-Belegung (Home/End/f/i/e) mit Zonen-State-Interlocked Guards
- **TB-27b** Maus: Doppelklick-Favorit, Wheel-Blättern (Drag bestehend, Tests strukturieren es explizit)

Blocking-Edges: 19a→19b→19c→19d; 19a→19e→19f; 19a→19g; 23a→23b; 23a→23c→23d; 26a→26b; 27a, 27b unabhängig.

## W2 · Explizit Nicht-Ziel dieser Welle (zurückgestellt)

- PWA/App-Icons (bleibt bei zurückgestelltem TB-12), Bildbearbeitung-Scaling-Features, Log-Viewport, zoom/concepti viewer-Features, Server-side Blur-Artefakte, Impressum-i18n, Touchspezifika jenseits bestehender Gesten.
- TB-15 (Move-Endpoint) und restliche TB-12-PWA bleiben zurückgestellt.

## W3 · Nachweis

Je Ticket: TDD (ROT→GRUEN), integration in `develop`, Merge-Kette mit Suite je Merge, Runtime-Checks am Dauerstand (127.0.0.1:8000) + echtes Browser-Frontcheck bei FE-Tickets. KeinTicket gilt als erledigt ohne Push auf GitHub + Issue-Close.
