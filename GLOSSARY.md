# Glossar – ICE-Image-Viewer v2

Fachbegriffe des Projekts. Neue Begriffe sofort ergänzen (Consumer-Regeln: `docs/agents/domain.md`).

| Begriff | Bedeutung |
|---|---|
| **Album** | Ein Unterverzeichnis unterhalb des Bildstammverzeichnisses; die zentrale Navigationseinheit. |
| **Bildstammverzeichnis (image root)** | Der im Container eingebundene Ordner (`/app/images`), der per Bind-Mount auf einen Host-Pfad zeigt (klassisch `/mnt/Daten/Pictures`). |
| **Logo** | Kleingrafik, klassisch unter `Logos/` separat einge.mountet; in v0.1 doppelt gemountet (siehe ADR-Backup) |
| **Orientation** | EXIF-Tag, das die hardware-/kameraseitige Rotation eines Bildes beschreibt; die App setzt es **direkt in der Originaldatei** (exiftool `-overwrite_original`). |
| **Cache-Buster** | Zeitstempel in URL/Session, der Clients (bes. Cloudflare) zwingt, frisch gedrehte Bilder neu zu laden statt aus dem Cache. |
| **Tracer Bullet** | Ticket-Typ: vertikal durch alle Schichten gehender Minimal-Schnitt (nach Matt Pocock `to-tickets`). |
| **Legacy** | Der v0.1-Code, unverändert unter `legacy/` archiviert als Referenz für den Neubau. |
| **Gerätetoken** | Langlebiges Authentifizierungs-Token pro Gerät, nach einmaliger Code-Einlösung im Benutzerportal hinterlegt (ADR-0003). |
| **Einösecode (Invite-Code)** | Kurzlebiger Einmalcode, den der Admin nach Freigabe/Voreintrag weitergibt; dessen Einlösung (`/auth/redeem`) erzeugt das Gerätetoken (ADR-0003). |
| **Flag** | Einzelne Benutzerberechtigung (`download`, `upload`, `rotate`, `mark_private`, `edit_description`, `edit_capture_date`) – kein Rollensystem (ADR-0003). |
| **Admin-Bypass** | Vereinbarung (TB-3, ADR-0003): `is_admin = 1` impliziert sämtliche Flags **wirksam**, auch wenn die Flag-Spalten der DB auf 0 stehen; Guards und Flags-Serialisierung bilden das identisch ab. |
| **Filmstreifen** | Horizontale Bildfolge um das aktuelle Bild: links Chronik, rechts Warteschlange gemäß Filter/Sortierung (ADR-0005). |
| **Einstellungen (Zone)** | Obere UI-Zone oberhalb des Bildes; mobil perSwipe nach unten bildüberdeckend (ADR-0005). |
| **Metadaten-Zone** | Untere UI-Zone: EXIF-Daten, Orientierung, Favorit, Beschreibungstext; mobil perSwipe nach oben (ADR-0005). |
| **Speichern-beim-Zurückkehren** | Regel: Änderungen einer Zone werden beim Zuklappen committed und wirksam (ADR-0005). |
| **Privat** | Globaler Bildstatus: sichtbar nur für Markierer und Admin; Ersatz fürs Löschen (ADR-0006). |
| **Ungesehen** | Pro-Benutzer-Status (automatisch beim Anzeigen); Basis des Default-Filters „neueste ungesehene“ (ADR-0006). |
| **Wrap-around** | Blättern über die Filtergrenze: letztes → erstes Bild (und zurück) mit Hinweis (ADR-0005). |
| **Nacht-Rescan (Sicherheits-Rescan)** | Planmäßiger Gesamtabgleich des SQLite-Katalogs mit dem Dateisystem, nächtlich per systemd-User-Timer (TB-14, ADR-0011); ruft dieselbe Ingest-Logik wie `/api/admin/rescan` direkt (kein HTTP) und schreibt seine Statistik (`RESCAN_STATISTIK added/updated/deleted_soft`) in den Logger `ice.resilienz`. |
| **RESKIP** | Saubere Abkürzung des Nacht-Rescans, wenn `MEDIA_PATH` kein Verzeichnis ist (LUKS unmontiert): WARNING `MEDINSTAMM_FEHLT … RESKIP …`, Exit-Code 0, keine DB-Mutation, niemals Soft-Deletes (ADR-0011). |
| **Medien-Watcher** | Live-Erkennung neuer/geänderter/gelöschter Medien via inotify (`watchdog`); läuft im FastAPI-Lifespan, löst nach einer Quiet-Periode denselben idempotenten Ingest aus wie der manuelle Rescan (Ticket #13, ADR-0010). |
| **Debounce (Quiet-Periode)** | Zeitfenster (Default 3,0 s — bewusst abweichend vom Issue-Wunsch ~1–2 s, ADR-0012), nach dessen Ablauf ohne weitere FS-Ereignisse genau ein Katalog-Abgleich feuert — schubsweise Dateiströme erzeugen einen, nicht viele Scans (ADR-0010). Verstellbar nur via Konstruktorparameter (Tests); ein früherer Env-Override (`WATCHER_DEBOUNCE_SEKUNDEN`) wurde entfernt (ADR-0012). |
| **Quersicht (Alle Alben)** | Albumübergreifende Bildsicht (TB-17, ADR-0009): eigener Endpoint `GET /api/images/all`, alle sichtbaren Bilder über alle Alben sortiert nach (album, path_rel), paginiert — kein `'%'-Album-Trick` im Einzelalbum-Endpoint; `#root` bleibt ausgespart. |
| **Gesperrt (Benutzer)** | Sperrzustand pro Benutzer als Spalte `users.gesperrt` (INTEGER NOT NULL DEFAULT 0, TB-19b/Issue #20): Gesperrte werden beim LOGIN abgewiesen (`/auth/redeem` und `/dev/login`, Antwort nur `{'key': 'anmeldung.gesperrt', 'platzhalter': {'email'}}` nach TB-23-Platzhalter-Policy) und ihre laufenden Sessions sterben beim nächsten Request (zentraler Check im Sitzungs-Resolver `sitzung_aus_cookie`); Marks und Gerätezeile bleiben unberührt — KEIN Hartlöschen (=TB-19d); Entsperren stellt den Zugang wieder her. Toggle: `POST /admin/sperren/{id}` (Panel-Session, 404 'Not Found' für Nicht-Admins/unbekannte IDs nach ADR-0006-Ratbarkeit). |
| **Hartlöschen (Benutzer)** | Geschützter Sonderpfad `DELETE /admin/users/{id}?marker_mit=0|1` (TB-19d/Issue #22, Panel Benutzerverwaltung, ADR-0013): Warnung mit Marker-ZÄHLER (GET `/admin/users/{id}/marker`; image_views/favorites/private_marks, nur Zahlen), Checkbox 'Marker mitlöschen'; Variante (a) = nur Nutzer, Marker bleiben bewusste Waisen (tote user_id, nie wiederbelebt, Sichtungen ignorieren sie), Variante (b) = Nutzer + seine Marker-Zeilen; Kontoinfrastruktur (devices/invite_codes) fällt immer, `pending_requests` bleibt (Wiederanlauf); Letzter-Admin-Schutz 409 (Key `admin.users.letzter_admin`, Muster TB-19c); gesperrte/pending-Nutzer löschbar; Keyspace `admin.users.loeschen.*` in allen vier Sprachdateien. |
| **Benutzerliste (Panel)** | `GET /admin/users` (TB-19b, Panel-Session): JSON mit `pending` (offene Zugangsanfragen) als ERSTEM Schlüssel (Prominenz-Vertrag, FE rendert den Block oberhalb der Tabelle) und `nutzer` (alle Konten mit id, email, wirksamen Flags inkl. Admin-Bypass, is_admin, gesperrt, pending-Kennzeichen). Panel-Freigabe läuft über `POST /admin/freigaben` durch denselben `freigabe_kern` wie das bestehende Token-gesicherte `POST /admin/approve` (ein Codepfad, zwei Türen). |
| **i18n-Mechanismus (TB-23a)** | Sprachneutraler Textmechanismus (Issue #26): vier JSON-Dateien `app/static/i18n/{de,fr,en,de-ch}.json` mit Namespaced-Keys (Dot-Notation `anmeldung.titel`) und Platzhalter-Syntax `{pfad}`; de.json ist die Extraktionsquelle des ehemaligen `TEXTE`-Literals. FE (`i18n.js`) lädt NUR die aktive Sprache (fetch + in-memory Cache, `?v=`-Inhaltshash via `data-statik-v`), `document.documentElement.lang` = Ergebnis der Resolver-Kette; `TEXTE` in viewer.js ist ein Proxy-Wrapper (`TEXTE_KEYS`-Mapping → `I18N.t`), API für Aufrufstellen unverändert. |
| **Boot (Viewer-Start)** | Der Ladevorgang des Viewers im Browser nach dem Seitenaufruf: HTML laden, angemeldeten Benutzer ermitteln (`/auth/me`), Albenliste holen, Startalbum (erstes nicht-leeres) und dessen erstes Bild aufbauen. |
| **Leerzustand** | Bildfreie Overlay-Fläche, solange kein Bild geladen ist: Anmeldemaske, Hinweise/Fehlerdialoge (z. B. Medienordner nicht erreichbar), „Alles gesehen“. Der Admin-Einstieg „Administration öffnen“ (nur mit Admin-Session gerendert) lebt hier dauerhaft sichtbar. |
| **Ansichtsfilter** | Auswahl in der Einstellungs-Zone (Alle/Ungesehen/Gesehen/Favoriten, für Admins u. Markierer zusätzlich Nur-Privat/Nur-Gelöschte), die den Filmstreifen streng SELEKTIERT: Filterwechsel bestimmt die sichtbare Menge neu und springt zum ersten Treffer. Filter sind Selektionen, keine Positionshilfen (User-Entscheid 2026-12-08). |
| **Admin-Panel** | Verwaltungsoberfläche unter `/admin` (Benutzer, Flags, Betrieb, Logos). Einstieg: Leerzustand der Anmeldemaske sowie Eintrag in der Einstellungs-Zone — beide nur mit Adminrechten sichtbar. |

### Eltern-Observer (Watcher-Recovery)

Zweiter `watchdog`-Watch des Medien-Watchers auf das **Elternverzeichnis** des Medienstamms (`os.path.dirname` von `MEDIA_PATH.rstrip('/')`, produktiv `/mnt/Daten` — existiert auch bei unmountetem LUKS). Fehlt der Stamm beim Start, wartet der Watcher im Degrade `medienstamm-fehlt` mit diesem Eltern-Observer; ein dort ankommendes Ereignis provoziert lediglich einen Beweis per `os.path.isdir(MEDIA_PATH)` (nie der Ereignistyp selbst). Bei positivem Beweis: Zustand `aktiv`, Stamm-Observer (re-)registriert, Nachhol-Scan — ohne Polling-Schleife. Existiert auch das Elternverzeichnis nicht, bleibt der Degrade mit `WATCHER_RECOVERY_BLOCKIERT`-Warnlog; Recovery dann erst beim nächsten Lifespan-Neustart (ADR-0012).

### guarded_rescan (Mutationskern)

Einzigartige Mutationsstelle für den Katalog-Abgleich (`app.medienstamm.guarded_rescan`): bindender isdir-Guard (nie Soft-Deletes bei fehlendem Stamm), dann der bestehende `scan_images`+`ingest`-Fluss, Commit und `RESCAN_STATISTIK`-Log auf `ice.resilienz`. Alle drei Aufrufer — `/api/admin/rescan` (`herkunft=serve`), Nacht-Rescan-CLI (`cli`), Medien-Watcher (`watcher`) — reichen ihre Identität herein; `None` als Rückgabe bedeutet RESKIP bzw. fehlenden Stamm (ADR-0012).
