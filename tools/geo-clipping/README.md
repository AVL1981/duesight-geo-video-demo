# GEO Video clipping

Van de eigen opnames van een pand naar korte clips voor social media,
binnen dezelfde vier poorten als de productie: Capture, Check, Produce en
Review. De tool knipt en snijdt bij en zet er hooguit tekst overheen. Er wordt
geen beeld gegenereerd of aangepast, dus alles in een clip staat ook in de
eigen opname.

Nodig: Python 3 met numpy, en ffmpeg met ffprobe. Voor tekst op de clips ook
Node.js 22 of nieuwer en eenmalig `npm install` in deze map; dat installeert
[HyperFrames](https://github.com/heygen-com/hyperframes) 0.9.106 (Apache 2.0).
Tijdens het werk is geen netwerk nodig.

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

**Tekst (HyperFrames).** Vul in `kandidaten.json` per clip `tekst.titel` en
eventueel `tekst.onderschrift` in en draai `render` opnieuw. Die clips gaan via
HyperFrames: de geknipte clip wordt de achtergrond van een HTML-compositie met
de titel en het onderschrift in Space Grotesk, het lettertype van de site. De
tekst schuift in na 0,3 seconde en verdwijnt in de laatste 0,4 seconde. Bij 9:16
staat de tekst hoger, boven de knoppen en bijschriften van TikTok en Reels.
Clips zonder tekst gaan zoals voorheen alleen via ffmpeg.

- *Geen drone-claims:* een tekst met "drone", "luchtopname", "luchtbeeld" of
  "luchtfoto" wordt geweigerd. Eigen opnames zijn telefoonbeelden, en de
  bewijspagina belooft dat GEO Video nooit claimt dat beelden met een drone
  zijn gefilmd.
- *Lengte:* titel tot 48 tekens, onderschrift tot 90.
- *Offline:* het lettertype en GSAP worden lokaal meegegeven en HyperFrames
  draait met telemetrie en updatecontrole uit. Met `--browser` of
  `HYPERFRAMES_BROWSER_PATH` gebruik je een eigen Chrome of Chromium; anders
  kiest HyperFrames zelf, en dat kan de eerste keer een download zijn.
- *Review:* `review.html` toont een beeld uit de eindclip met de tekst erop.
  Een goedkeuring geldt voor de clip inclusief tekst, en de tekst komt in het
  clip-receipt.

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
de keuzes, de herhaalbaarheid en de poortregels. Is HyperFrames geïnstalleerd,
dan test hij ook de tekst: een drone-claim wordt geweigerd, de tekst staat
zichtbaar in de clip en in het receipt, en ook clips met tekst zijn bij een
tweede render byte-gelijk. Het duurt een paar minuten.

Die herhaalbaarheid met tekst is gemeten in de Linux-omgeving van de test.
HyperFrames garandeert zelf alleen in zijn Docker-modus gelijke uitvoer over
verschillende machines; op een andere computer kan een clip met tekst dus net
anders uitvallen. De goedkeuring legt daarom de hash van het bestand vast dat
de beoordelaar echt heeft gezien.

De drempels zijn alleen op die synthetische beelden afgesteld. Draai de tool
eerst op een echte set eigen opnames en kijk of de afkeuringen kloppen voordat
je erop vertrouwt.

## Volgende stappen

Uit een vergelijking met andere clipping-tools (november 2026) komen deze
stappen, de meeste waarde voor de minste moeite eerst:

1. *Drempels op echte opnames.* Zie hierboven; elke keuze van de tool hangt
   ervan af.
2. *4:5.* Een formaat van 1080 bij 1350 in `FORMATEN`, voor de feed van
   Instagram.
3. *Veilige zones en een lock voor de omgeving.* Bij 9:16 houdt de tekst
   opzij 71 pixels vrij, terwijl TikTok rechts ongeveer 120 pixels voor zijn
   knoppen gebruikt. Bij betaalde advertenties op Meta moet de onderste 35
   procent vrij blijven, en daar staat de tekst nu in. Een extra lock
   "omgeving en zicht" laat de beoordelaar bevestigen dat de uitsnede geen
   drukke weg, hoogspanningskabel of buren wegsnijdt en een uitzicht niet
   dichterbij laat lijken.
4. *Een stap `reeks`.* Voegt goedgekeurde clips samen tot één video van 15
   tot 30 seconden, met het sterkste shot vooraan.
5. *Stabilisatie als keuze.* Met vid.stab in ffmpeg, maar alleen binnen de
   marge van de uitsnede: `optzoom=0`, `zoom=0` en `crop=black`, en afkeuren
   zodra er een zwarte rand in beeld komt. Met de standaardinstellingen vult
   vid.stab randen met beeld van eerdere momenten of zoomt het in, en inzoomen
   is opschalen. Test eerst of twee runs byte-gelijk blijven.

Bewust niet:

- *Generatief opvullen, AI-upscaling of een andere lucht:* dan staat er beeld
  in de clip dat niet in de eigen opname zit.
- *Onderwerpen volgen met YOLO via Ultralytics:* AGPL-licentie, en de
  modelbestanden komen bij de eerste run van internet.
- *Q-Align als kwaliteitsscore:* vraagt een zware grafische kaart, en de
  licentie op GitHub staat alleen niet-commercieel gebruik toe.
- *DOVER als poort:* de score verschilt per run en de licentie is nog niet
  opgehelderd. Als advies op de reviewpagina kan het later, met vaste seeds.

De maten voor veilige zones komen uit blogs van leveranciers, niet van de
platforms zelf. Controleer ze op een echte telefoon voordat je de tekst
verplaatst.
