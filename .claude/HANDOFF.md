# Overdracht

Bijgewerkt: 2026-11-30

## Stand

- De site staat live via GitHub Pages vanaf `main`: vier pagina's, de
  galerij en tien varianten. Alle 126 hashes in de 12 receipts kloppen.
- Tickets: de sessie "Ticket-verdeler duesight-geo-video-demo" kijkt om
  08:43, 13:43 en 19:43 Nederlandse tijd naar issues met `ready`.
- `tools/geo-clipping/`: offline clipping van eigen opnames naar 9:16, 1:1
  en 16:9, met tekst via HyperFrames, goedkeuring en een clip-receipt.

## Laatste wijziging

Ticketronde van acht naar drie keer per dag; open punten bijgewerkt.

## Open punten

1. PR #3 (issue #2) heeft een conflict in dit bestand en noemt nog de oude
   tijden. Merge `main` in die branch, houd deze versie en zet de nieuwe
   tijden in `.claude/CLAUDE.md`.
2. De verdeler groeit elke ronde en wordt zo duurder. Plan: een vaste sessie
   start elke week een nieuwe verdeler, zet de geplande taak om (eerst
   testen) en archiveert de oude. Dat kan alleen vanuit een chat in
   Auto-modus: alleen een sessie in Auto kan een verdeler in Auto starten.
3. Clipping: eerst de drempels afstellen op echte opnames, dan de stappen
   onder "Volgende stappen" in `tools/geo-clipping/README.md`.
4. Issue #4 (contrast van de CTA-knop): kiezen tussen donkere knoptekst en
   een donkerder accent per build. Beide vragen een herbouw.
5. Beslissen hoe tickets over site-inhoud lopen. Nu voert Claude ze niet uit
   en meldt welke herbouw nodig is, omdat de builder niet in deze repo staat.

## Bekend

- GitHub Pages publiceert ook `tools/`, omdat de hele hoofdmap online staat.
- `vendor/` staat in geen enkele receipt, terwijl de README zegt dat de
  hashes over elk bestand gaan.
