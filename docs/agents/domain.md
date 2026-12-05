# Domain-Dokumente (Single Context)

## Layout

- `GLOSSARY.md` (Repo-Root): Begriffe des Projekts (Album, Logo, Orientation, Cache-Buster ...)
- `docs/adr/`: Architecture Decision Records, Nummerierung fortlaufend (`NNNN-titel.md`)

## Consumer-Regeln

1. Beim Schreiben von Code, Tickets oder Specs **zuerst** `GLOSSARY.md` konsultieren; unbekannte Termini dort nachschlagen, bevor Rückschlüsse aus den Namen gezogen werden.
2. Neue fachliche Begriffe gehören **sofort** ins Glossar (ein Absatz: Definition + warum es ihn gibt).
3. Architekturentscheidungen mit längerer Reichweite (Tech-Stack, Deployment, Datenhaltung) bekommen einen **ADR** – Format: Kontext → Entscheidung → Konsequenzen.
4. ADRs sind unveränderlich; Änderungen = neuer ADR, der den alten als "ersetzt" markiert.

## Bounded Context

Ein einziger Kontext: "Bildbetrachter" (Verzeichnisse → Alben → Bilder → Anzeige/Rotation). Keine Aufteilung nötig.
