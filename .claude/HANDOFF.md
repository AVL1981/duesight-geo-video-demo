# Overdracht

Bijgewerkt: 2026-11-30

## Stand

- De site staat live via GitHub Pages vanaf `main`: vier pagina's, de
  galerij en tien varianten.
- Alle 126 hashes in de 12 receipts kloppen (nagerekend op 2026-11-30).
- Ticket-werkwijze: werkafspraken in `.claude/CLAUDE.md`, een issue-sjabloon,
  een GitHub Action die de receipts narekent en een geplande taak die om de
  twee uur naar open issues met het label `ready` kijkt.
- `tools/geo-clipping/`: offline clipping-workflow van eigen opnames naar
  clips in 9:16, 1:1 en 16:9, met menselijke goedkeuring, locks-bevestiging
  en een clip-receipt. Tekst-overlays via HyperFrames (vastgepind op
  0.9.106) vragen eenmalig `npm install` in die map.

## Laatste wijziging

Issue #2: de werkafspraken onder Tickets beschrijven de tweeuurlijkse ronde
en de labels `ready` en `bezig`. Aan de site zelf is niets veranderd.

## Open punten voor de eigenaar

1. Beslissen hoe tickets over site-inhoud lopen. Nu geldt: Claude voert ze
   niet uit en meldt welke herbouw nodig is, omdat de builder niet in deze
   repo staat.

## Bekend

- De clipping-drempels zijn alleen op synthetische beelden afgesteld.
- GitHub Pages publiceert `tools/` mee, omdat de hele hoofdmap online staat.
- `vendor/` (scripts en fonts) staat in geen enkele receipt, terwijl de
  README zegt dat de hashes over elk bestand gaan.
- Elke receipt waarschuwt dat witte CTA-tekst op de accentkleur de 4,5:1
  voor contrast niet haalt: 3,68:1 bij de hoofdsite, de galerij en
  middernacht, lager bij de andere negen varianten (tot 1,53:1). Dat vraagt
  een herbouw; de uitwerking staat in issue #4.
- Er is geen preview per pull request, omdat de site op GitHub Pages staat.
