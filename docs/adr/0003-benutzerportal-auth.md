# ADR-0003: Eigenes Benutzerportal mit Gerätetokens ersetzt Cloudflare-Access

**Datum:** 2026-12-05 · **Status:** Angenommen (Grilling-Runde 2–3)

## Kontext
Bisher authentifiziert Cloudflare Access per E-Mail. Gefordert: Benutzerverwaltung mit granularen Berechtigungen (Download/Upload/Drehen/Privat/Beschreibung/Editieren-Datum), Ablösung der CF-Auth.

## Entscheidung
- **Benutzerportal**: Admin hinterlegt E-Mails vorab oder genehmigt Anmeldeversuche. Genehmigt erhält der Nutzer einen Code/Link → Geräte-Token (langlebig, Cookie/localStorage) wird auf dem Gerät hinterlegt. Keine Passwörter.
- **Autorisierung per Flag pro Benutzer** (keine Rollen): `download`, `upload`, `rotate`, `mark_private`, `edit_description`, `edit_capture_date`, Admin-Schalter separat.
- **Geräteverwaltung**: Der Nutzer sieht und kann seine Geräte im Portal (innerhalb der Einstellungen) abmelden; der Admin kann jedes Gerät trennen.
- **Logout** dezent oben in den Einstellungen; die eigentlich wirksame Kontrolle ist das Gerätetoken-Management.
- Keine Kopplungsfunktion TV↔Handy (gestrichen): TVs nutzen Screen-Mirroring vom Handy/Browser.

## Konsequenzen
- App valideirt Gerätetoken bei jedem Request; Abrufscheine short-lived für Datei-URLs.
- Cloudflare-Access kann parallel weiterlaufen (Netzschutz) oder wegfallen – App ist auth-seitig unabhängig.
