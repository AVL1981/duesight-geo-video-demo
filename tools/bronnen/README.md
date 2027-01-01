# Bronnen: feiten opzoeken zonder taalmodel

Een opdrachtregelprogramma dat openbare bronnen rechtstreeks bevraagt. Het
zoekt op een vaste sleutel, zoals een KVK-nummer, pakketversie of wetsartikel.
Voor open vragen blijft gewoon zoeken nodig.

## Installeren

```
python -m venv venv
venv/Scripts/python -m pip install -r requirements.txt     # Linux: venv/bin/python
venv/Scripts/python bronnen.py ververs                     # lokale tabellen ophalen, ruim 110 MB op schijf
venv/Scripts/python bronnen.py zelftest                    # welke bronnen werken hier?
```

Gegevens staan in `~/.cache/bronnen`, of in de map uit `BRONNEN_MAP`.

## Gebruiken

```
python bronnen.py cve:CVE-2021-44228 pypi:jinja2@3.1.4 "koers:USD 2026-12-30"
python bronnen.py soorten
```

Zet een vraag met een spatie tussen aanhalingstekens. Alle vragen lopen
tegelijk, met samen hooguit tien seconden (`--tijd`). Met `--mooi` is de
uitvoer voor mensen leesbaar.

Laat je een taalmodel het antwoord lezen, gebruik dan `--kort`. Dat geeft
gewone tekst met dezelfde waarden, waarschuwingen en bronadressen, maar zonder
veldnamen van de bron en tijden. Op zestien proefvragen was dat 38% korter.

| Soort | Bronnen |
|---|---|
| `cve` | CVE-lijst, CISA-lijst met bewezen misbruik, EPSS |
| `pypi`, `npm` | pakketregister en OSV |
| `levensduur`, `github`, `model` | endoflife.date, GitHub, Hugging Face |
| `medicijn` | Nederlands register, EMA-register en EMA-tekorten |
| `doi`, `pmid`, `studie` | Crossref, PubMed, Retraction Watch, ClinicalTrials.gov |
| `kvk`, `btw`, `adres` | GLEIF, open KVK-set, VIES, PDOK en BAG |
| `domein`, `koers` | RDAP, DNS, ECB |
| `wet`, `ecli` | Basiswettenbestand, Rechtspraak.nl |

## Het antwoord lezen

- **`gevonden`**: het gevraagde record, met alle verplichte velden.
- **`onvolledig`**: het record is er, maar `ontbreekt` noemt wat mist.
- **`niet_gevonden`**: de bron antwoordde dat dit record er niet staat.
- **`onbekend`**: geen bruikbaar antwoord. Zoek dan zelf verder.

`zeker` is alleen waar als elke gebruikte bron vers is en op deze computer in
de laatste dertig dagen de zelftest heeft gehaald. Draai `zelftest` dus
minstens elke maand, en `ververs` een paar keer per dag.

## Grenzen

- De open KVK-set bevat alleen bv's en nv's, zonder naam of adres, en staat één
  vraag per minuut toe.
- Een lege lekkenlijst bewijst niet dat een pakket veilig is.
- Medische en juridische uitkomsten zijn gegevens uit een register, geen advies.
- Vragen en antwoorden staan leesbaar in `http.sqlite`, tot ze verlopen zijn en
  `ververs` is gedraaid.

## Toetsen

```
python -m unittest discover -s toetsen -p "test_[mrz]*.py"   # zonder netwerk
python -m unittest discover -s toetsen -p "test_w*.py"       # met netwerk, na ververs
```
