# Overdracht

Bijgewerkt: 2027-01-01

## Stand

- De site staat live via GitHub Pages vanaf `main`: vier pagina's, de
  galerij en tien varianten. Alle 126 hashes in de 12 receipts kloppen.
- Tickets: de sessie "Ticket-verdeler duesight-geo-video-demo" kijkt om
  08:43, 13:43 en 19:43 Nederlandse tijd naar issues met `ready`.
- `tools/geo-clipping/`: offline clipping van eigen opnames naar 9:16, 1:1
  en 16:9, met tekst via HyperFrames, goedkeuring en een clip-receipt.
- `tools/bronnen/`: zoekt feiten op in openbare bronnen, zonder taalmodel.

## Laatste wijziging

`tools/bronnen/` toegevoegd: 17 soorten vragen, 29 bronnen en 157 toetsen.
Op een pc (Windows) slaagden op 1 januari 2027 alle 29 bronnen.

## Open punten

1. De verdeler groeit elke ronde en wordt zo duurder. Plan: een vaste sessie
   start elke week een nieuwe verdeler, zet de geplande taak om (eerst
   testen) en archiveert de oude. Dat kan alleen vanuit een chat in
   Auto-modus: alleen een sessie in Auto kan een verdeler in Auto starten.
2. Clipping: eerst de drempels afstellen op echte opnames, dan de stappen
   onder "Volgende stappen" in `tools/geo-clipping/README.md`.
3. Issue #4 (contrast van de CTA-knop): kiezen tussen donkere knoptekst en
   een donkerder accent per build. Beide vragen een herbouw.
4. Beslissen hoe tickets over site-inhoud lopen. Nu voert Claude ze niet uit
   en meldt welke herbouw nodig is, omdat de builder niet in deze repo staat.
5. `tools/bronnen/` 0.3.1 is hier nagemaakt naar de versie op de pc: zelfde
   bedoeling ("niet zeker" per bron), niet hetzelfde bestand. De pc is leidend.

## Bekend

- GitHub Pages publiceert ook `tools/`, omdat de hele hoofdmap online staat.
- `vendor/` staat in geen enkele receipt, terwijl de README zegt dat de
  hashes over elk bestand gaan.
