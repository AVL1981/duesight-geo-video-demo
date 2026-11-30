# Overdracht

Bijgewerkt: 2026-11-30

## Stand

- De site staat live via GitHub Pages vanaf `main`: vier pagina's, de
  galerij en tien varianten. Alle 126 hashes in de 12 receipts kloppen.
- Tickets: de geplande taak "Tickets duesight-geo-video-demo" kijkt om de
  twee uur (07:43 tot 21:43 Nederlandse tijd) naar issues met `ready`.
- `tools/geo-clipping/`: offline clipping van eigen opnames naar 9:16, 1:1
  en 16:9, met tekst via HyperFrames, goedkeuring en een clip-receipt.

## Laatste wijziging

Open punten bijgewerkt en volgende stappen voor de clipping-tool vastgelegd.

## Open punten

1. PR #3 (issue #2) heeft een conflict in dit bestand. Merge `main` in die
   branch, houd deze versie en werk alleen "Laatste wijziging" bij. De
   wijziging in `.claude/CLAUDE.md` geeft geen conflict.
2. De ticketronde draait steeds in dezelfde sessie, "Ticket-verdeler
   duesight-geo-video-demo". Die groeit elke ronde en wordt dus steeds
   duurder, ook zonder tickets. Voorstel: drie rondes per dag en elke week
   een verse sessie, of een GitHub-trigger op het label. Die laatste kan
   alleen de eigenaar aanmaken, op claude.ai/code/routines.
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
