# GEO Video clipping

Van de eigen opnames van een pand naar korte clips voor social media,
binnen dezelfde vier poorten als de productie: Capture, Check, Produce en
Review. De tool knipt en snijdt alleen bij. Er wordt geen beeld gegenereerd of
aangepast, dus alles in een clip staat ook in de eigen opname.

Nodig: Python 3 met numpy, en ffmpeg met ffprobe. Geen netwerk.

## Stappen

```
python3 geo_clip.py analyse  BRONMAP WERKMAP      # meten
python3 geo_clip.py kies     WERKMAP              # Check: kiezen en afkeuren
python3 geo_clip.py render   WERKMAP              # Produce: knippen en bijsnijden
open WERKMAP/review.html                          # Review: bekijken
python3 geo_clip.py goedkeuren WERKMAP --clip c01 --door NAAM --locks-bevestigd
python3 geo_clip.py afkeuren   WERKMAP --clip c02 --door NAAM --opmerking "signage valt weg"
python3 geo_clip.py oplever  WERKMAP              # alleen goedgekeurde clips
python3 geo_clip.py controleer WERKMAP/oplevering # hashes narekenen
```

**Analyse.** Meet elk bronbestand vier keer per seconde op 160 pixels breed:
scherpte, belichting, uitgebeten pixels en camerabeweging. Een harde knip in een
bestand wordt een nieuw shot. Staande telefoonopnames worden herkend aan de
rotatie-metadata.

**Kies.** Zoekt per shot het beste stuk van de gevraagde lengte en keurt een
shot af als geen enkel stuk voldoet. De redenen staan in `kandidaten.json` en
onderaan `review.html`.

- *Onscherp:* scherpte onder 35 procent van de scherpste opnames van hetzelfde
  project. Dat is relatief, dus een project dat helemaal onscherp is, wordt
  daarop niet afgekeurd.
- *Schudt:* schokken in de camerabeweging boven 3 pixels per meting. Een rustige
  pan geeft een gelijkmatige beweging en telt niet als schudden.
- *Belichting:* meer dan 30 procent van de metingen te donker, te licht of
  uitgebeten.

**Render.** Maakt per clip 9:16, 1:1 en 16:9 zonder op te schalen, en een
duimnagel van het bronbeeld met de drie uitsnedes als gekleurde kaders. Een
uitsnede die kleiner is dan twee derde van het doelformaat krijgt de melding
"lage resolutie". De uitvoer is bij dezelfde invoer byte-gelijk.

**Review.** Bij goedkeuren bevestigt de beoordelaar dat de uitsnede deze locks
niet misleidend wegsnijdt of verandert: gevel-footprint, entreelocatie,
signage, parkeer-layout en kleuren. De goedkeuring legt de hash van elk
goedgekeurd bestand vast.

**Oplever.** Kopieert alleen goedgekeurde clips naar `oplevering/`, met
`clip_receipt.json`: hashes, bron en tijdcode per clip, wie goedkeurde en
wanneer. Is een clip na goedkeuring veranderd, dan wordt er niets opgeleverd.

## Bijsturen

- *Uitsnede verschuiven:* pas `uitsnede` per formaat aan in `kandidaten.json`
  (`x` en `y` van 0 = links of boven tot 1 = rechts of onder) en draai `render`
  opnieuw. Een al gegeven goedkeuring vervalt dan, omdat de hash verandert.
- *Categorie:* de bestandsnaam bepaalt de categorie uit het shotplan, zoals
  `gevel_01.mp4` of `entree-2.mov`. Andere namen worden `onbekend`.
- *Drempels:* zie `python3 geo_clip.py kies --help`.

## Proef

`./test_geo_clip.sh` maakt synthetische opnames (scherp en onscherp, schudden en
rustig pannen, te donker, een harde knip en een staande opname) en controleert
de keuzes, de herhaalbaarheid en de poortregels. Het duurt een paar minuten.

De drempels zijn alleen op die synthetische beelden afgesteld. Draai de tool
eerst op een echte set eigen opnames en kijk of de afkeuringen kloppen voordat
je erop vertrouwt.
