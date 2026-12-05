# Lastenheft (Spec) – ICE-Image-Viewer v2

**Stand:** 2026-12-05 · **Status:** Vom Produkteinhalber im Grilling (Runde 1–7) bestätigt · **Entscheidungen:** ADR-0001 … 0008

## 1. Zweck
Familien-Fotobetrachter. Familie wohnt extern, Zugriff über eigene Domain. Produktionsserver (~20.000 Bilder, parallel zu Jellyfin), Dev-System lokal. Später geplant: native iPhone-App → deshalb API-first.

## 2. Authentifizierung & Autorisierung (ADR-0003)
1. Benutzerportal: Admin hinterlegt E-Mails vorab oder genehmigt Anmeldeversuche; freigegebene Nutzer erhalten Code/Link → dauerhaftes **Gerätetoken**.
2. Rechte als **Flags pro Benutzer**: `download`, `upload`, `rotate`, `mark_private`, `edit_description`, `edit_capture_date` (+ `admin`).
3. Geräte pro Konto verwaltbar (Selbst-Logout, Admin-Trennung).
4. Ohne Recht: Bedienelement **ausgegraut** mit Tooltip.

## 3. Medien (ADR-0004, 0006)
1. Nur Fotos (jpg/png/gif/webp), keine Videos, keine PDFs (später erweiterbar).
2. **Rotation** = EXIF-Orientation in Originaldatei; **Aufnahmedatum mutierbar** (DateTimeOriginal/CreateDate) – wichtig für eingescannte Negative.
3. Nach EXIF-Mutation: Cache-Buster-Reload.
4. **Keine Thumbnails** – Paging/Infinite-Scroll + Lazy Loading.
5. Kein Bild-Löschen; stattdessen **Privat-Markierung** (nur Markierer + Admin sehen das Bild; Entmarkieren durch Admin oder Markierer).

## 4. UI (ADR-0005)
1. Drei Zonen um das **aktuelle Bild** (Zentrum, Vollbild/fensterfüllend): **Einstellungen oben**, **Metadaten & Beschreibung unten**, links Chronik / rechts Warteschlange (**Filmstreifen**).
2. Mobile Gesten: unten wischen → Einstellungen (bildüberdeckend), oben wischen → Metadaten, links/rechts → blättern mit **Wrap-around + Hinweis**.
3. **Speichern-beim-Zurückkehren:** Beim Zuklappen einer Zone werden ihre Änderungen committed/wirksam.
4. Filterwechsel springt zum ersten Treffer.
5. **Einstellungen:** Filter & Sortierung, Slideshow (3/5/10/30 s), Dark Mode, Sprache (DE/EN/FR/**Schweizerdeutsch**), Upload, Privat, Download, Profil (= ehemaliges Benutzerportal), Abmelden.
6. **Metadaten:** Aufnahmedatum*, Kameratyp, Dateiname, Größe, Orientierung+Drehbuttons*, Favorit-Checkbox, Beschreibung* (* nur bei Flag aktiv).
7. **PWA** (iOS-Home-Screen) als Vorstufe der späteren nativen App.

## 5. Nutzerstatus & Filter (ADR-0006)
1. Pro Nutzer: **gesehen** (automatisch beim Anzeigen), **Favorit**, letzter Filter (pro Gerät).
2. Filter: Ungesehen/Gesehene/Favoriten/(Privat-Sicht)/Alle; Sortierung nach Datum auf/ab.
3. Default ohne gespeicherten Filter: „neueste ungesehene“; leeres Ergebnis: Bestätigungshinweis + Rückfall auf gespeicherten Filter.

## 6. Upload (ADR-0007)
1. Zielalbum `Uploads/<Benutzer>-<JJJJ-MM-TT>`; Uploader sieht es sofort, andere nach Admin-Freigabe.
2. Duplikate per Namenssuffix; Mime/Größen-Validierung; Pfadschutz.

## 7. Technik & Betrieb (ADR-0008)
1. FastAPI + uvicorn, SQLite, Jinja + Vanilla JS, exiftool im Container.
2. Docker Compose, Bildordner als Volumes, Media-Pfad als Parameter; Prestart-Check „Medium gefüllt“.
3. API dokumentiert (OpenAPI) – Basis für die spätere iOS-App.
4. Deutsch, Englisch, Französisch, Schweizerdeutsch (JSON-i18n, Benutzereinstellung, Default: Accept-Language).

## 8. Nicht-Ziele (v2)
TV-Kopplung · Thumbnails · Suche · Bildlöschung · Deduplication · Videos/PDF · Autos-Slideshow im TV-Browser.
