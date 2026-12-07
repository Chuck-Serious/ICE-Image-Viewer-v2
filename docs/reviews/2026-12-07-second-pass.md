# Second-Pass-Review 2026-12-07 (Hotfix-Welle nach dem Erst-Review)

Scope: Diff `82a92f6` (Ende P0-Remediation 06.12.) … `3a3b141`, HEAD `develop` bei Reviewbeginn.
Methode: zwei unabhängige Prüfer (Subagents), fail-closed; beide Verdikte: **failed**.
Die zwischen Reviewbeginn und Konsolidierung gelandeten Punkt-Fixes (User-Meldung „Bildangabe
überdeckt ‚Nächstes‘") sind nachträglich zugeordnet und im Status vermerkt.

## Consolidierte Befunde

| # | Prio | Befund (Konsens beider Prüfer wo ✕) | Verursachender Commit | Status |
|---|------|--------------------------------------|------------------------|--------|
| 1 | P1 ✕ | **Build-Badge überdeckt Figcaption „Nächstes"** (z-60 fixed bottom-right vs. `bottom:6px; right:8px`); wegen `pointer-events:auto` frisst das Badge zusätzlich Klicks in der Ecke. Überhang-Bonusfund: Streifensumme 76% + 2×(12%−3px) + 2 Gaps ≈ 100%+6px → rechte Zelle dauerhaft angeschnitten. | `c20b639`/`75baff2` | ✅ erledigt `dd54550`+`4d6272c` (Captions bottom:24px, Streifensumme exakt 100%, Browser-messend + Screenshot verifiziert) |
| 2 | P1 ✕ | **Enter-Doppelauslösung:** Globale Keydown-Behandlung schließt die Einstellungszone auch dann, wenn ein interaktives Element (Button/Select/Input) Fokus hält — natives Aktivieren UND `schliesseZone` feuern mit einem Tastendruck; betrifft auch Editieren in Metadaten bei gleichzeitig offener Einstellungen. Bestätigt im Browser: Enter auf „Profil" zeigte Profilinfo UND schloss die Zone. | `152980b` | ✅ erledigt `50b63f4`+`51da385` (Ausschluss erweitert; Runtime-Verifikation: Button-Fokus hält Zone offen, nacktes Enter schließt) |
| 3 | P1 | **„Alles gesehen"-Übergang lässt offene Metadaten-Zone mit Altbestand über dem Overlay stehen** (`leer-gesehen`-Zweig räumt `offen-metadaten`/`dargestellterPfad` nicht ab; Zone z-56 > Overlay z-50). Entspricht Dossier-Backlog GUI-Pkt 1/2. | `152980b`/`3be6f2b` | ✅ erledigt `539e071`+`c3e8f53` — User-Entscheid 2026-12-07 (Mobile-Landscape-Screenshot): **Paneele schließen sich gegenseitig, nie beide offen** (auch Desktop); `oeffneZone()` awaietet `schliesseZone(Gegenzone)`, beide Leerzweige räumen `offen-metadaten` ab. Browser-verifiziert 756×574. |

## Nachtrag 2026-12-07 (User-Befund Mobile Landscape, Build 5d6248f549)

Screenshot-Befund „beide Paneele gestapelt, Sortierung abgeschnitten" = Befund #3, jetzt
geschlossen. Damit sind die GUI-Backlog-Punkte 1 (Meta schließt beim Albumwechsel in
alles-gesehen) und 2 (konditionelles Auto-Schließen) im Kern implementiert; der
Strategy-Termin hat noch: Zustandsnamen/State-Matrix formalisieren, Fokus-Management
beim Öffnen/Schließen (Schulde 2), `leer-gesehen`-Symmetrie bei leerem `favoriten`-Filter.

## Schulden (Union beider Prüfer, dedupliziert)

1. **Zonen-Lebenszyklus formal modellieren** (Strategy-Termin-Kern): State-Matrix statt inkrementeller Guards; Übergangs-Bug #3 als erster Prüfstein; Symmetrie-Frage „welche Leerzustände tragen `leer-gesehen`?" ( Klasse persistiert bei leerem `favoriten`-Filter inkonsistent).
2. **Enter-Handler-Hygiene:** Neben dem Guard (erledigt) nutzt der Zweig `getElementById` statt der ELEMENT-Karte; Fokus-Rückgabe nach Zonenschließen ist undefiniert (activeElement fällt auf body). Kandidat für die Zonen-Toggle-Zentralisierung.
3. **`blaettere` × Album-Commit:** unveröffentlichte Albumwahl wird beim Blättern committet, danach läuft die laufende Blätter-Bewegung vom neuen Index weiter — Nutzer landet auf Bild 2 statt auf dem Nachbarn. Randfall; in die State-Matrix.
4. **Neue Tests prüfen Strings, nicht Verhalten** (beide Prüfer): Substring-/Regex-Asserts gegen viewer.js/-css; anfällig für Schreibweisen-Drift und Regel-Reihenfolge. Suite allein hätte die Bildschirm-Regression #1 nicht gefangen — Browser-Gegenlesen bleibt nötig. Mittelfristig: Laufzeit-Tests (Headless-DOM) für Enter-/Auto-Schließen-Pfade.
5. **ADR-Lücken wachsen weiter** (bekanntes Muster): Zonenbreite `min(100%, max(60%,420px))` + Mittigkeit (4587dec), beschriftungsfreie Mittenzelle (33c7ce7), Enter=Bestätigen/Auto-Schließen (152980b), Badge-Position/Kopierbarkeit (c20b639/75baff2) — keine davon in SPEC/ADR-0005 verankert. Nebenkosten-Fund: Besitzer-Korrektur „Dateiname aus Mittenzelle" ist `33c7ce7`, nicht `d39729c` (Letzteres ist das Dossier selbst).
6. **Desktop-Wisch durch nativen Image-Drag gekappt:** Bilder sind draggabel → Drag auf einem Bild endet in `pointercancel`, Gesten-Spur verworfen, kein Blättern. Fix günstig (`draggable="false"`/CSS `user-drag`), in die nächste Ticket-Welle.
7. **`?debug=0` aktiviert die Debug-Spur** (Gate prüft nur `has('debug')`) — beide Prüfer unabhängig. Einzeiler, beizulegen mit next ticket wave.
8. **Fallback-Titel „Kein Bild im Streifen"** dient auch für Boot-Fehler/devlogin-aus — unterscheidbare Zustandsnamen (Lehre aus 2a593ed/E2E).
9. **ARIA/Fokus-Härtung** (Prüfer 2): Leerzustand ohne `role`/`aria-live` (Titelwechsel unverkündet), generischer Alt-Text „Aktuelles Bild", Fokus-Verlust nach Zonenschließen. Eigenes kleines Ticket neben TB-12.
10. **Zonenbreite-Grenzfall schmales Fenster:** ab ~<760px reicht die offene untere Zone bis in die rechte Nachbarzelle und kann „Nächstes" ebenfalls überdecken (zweiter Anteil am Originalsymptom, nicht vermessen).

## Weiter offen (Fortbestand vom Erst-Review, unverändert)

/diagnose-Prod-Flag · dev_login Rate-Limit · Connection-Factory ×3 · require_admin-Benennung
(Konto vs. Header) · current_user.py/helper-Reste · statik_version()-Caching (mtime) ·
SLA der 5 skipped Tests · Issue #8 schließen inkl. #9–#12-Mapping.

## Fazit

Kein neues P0. Beide P1 sind am Reviewtag punktfixiert und runtime-verifiziert; der Rest ist
ehrlich als Review-Rückstand gelistet. Der Strategy-Termin (Zonen-Lebenszyklen/State-Matrix,
Kandidat ADR-0005-Update) ist jetzt der richtige nächste Schritt — dafür liegen die
Einzelfälle (#3, Schulden 1–3) als Belegmaterial bereit.
