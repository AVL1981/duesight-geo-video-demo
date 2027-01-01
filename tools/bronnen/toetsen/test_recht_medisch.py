"""Toets van wet, rechtspraak, crossref, pubmed, studie, endoflife, epss, osv en github. Draait zonder netwerk.

    BRONNEN_PY=<map met bronnen.py> python test_recht_medisch.py

Klassen `Goed*` horen te slagen; klassen `Defect*` tonen een fout en falen tot die is hersteld.

Bronnen van de nagebouwde antwoorden (raw = https://raw.githubusercontent.com):
  [M]  raw/MinBZK/regelrecht/main/packages/harvester/src/manifest.rs (tests, TODAY = 2026-12-21)
  [Z]  raw/MinBZK/regelrecht/main/packages/harvester/tests/fixtures/zorgtoeslag/content.xml (echte BWB-XML)
  [F]  raw/MinBZK/regelrecht/main/packages/harvester/tests/fixtures/formule/artikel22a_lid1.xml (echte BWB-XML)
  [R]  raw/MinBZK/regelrecht/main/packages/harvester/src/registry/config.rs (namen van BWB-elementen)
  [X]  raw/MinBZK/regelrecht/main/packages/harvester/src/xml/utils.rs (artikel in bijlage)
  [S]  raw/MinBZK/regelrecht/main/packages/harvester/src/splitting/engine.rs (tests)
  [C]  raw/MinBZK/regelrecht-corpus/main/regulation/nl/wet/algemene_wet_bestuursrecht/2026-01-01.yaml
  [RS] pypi.org/project/rechtspraak-extractor 1.7.3, rechtspraak_metadata.py (elementnamen, meervoudige velden)
  [CR] raw/CrossRef/rest-api-doc/master/api_format.md; updated-by: community.crossref.org/t/.../15884
  [PM] raw/ualibweb/UALIB_ScholarlyAPI_Cookbook/main/src/python/pubmed.ipynb (echt ESummary-antwoord)
  [CT] raw/cyanheads/clinicaltrialsgov-mcp-server/main/src/services/clinical-trials/types.ts
  [E]  raw/endoflife-date/endoflife.date/master/api_v1/openapi.yml en products/{python,ubuntu,macos}.md
  [EP] https://www.first.org/epss/api (omslag: status, status-code, total, data[])
  [O]  raw/google/osv.dev/master/docs/api/post-v1-query.md
  [G7] raw/github/advisory-database/main/advisories/github-reviewed/2019/07/GHSA-jf85-cpcp-j695/GHSA-jf85-cpcp-j695.json
  [GH] raw/github/rest-api-description/main/descriptions/api.github.com/api.github.com.yaml (examples/release)
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

_map = tempfile.TemporaryDirectory()
os.environ["BRONNEN_MAP"] = _map.name
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BRONNEN_PY", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import bronnen as b  # noqa: E402
import requests  # noqa: E402

b.TUSSENTIJD.clear()
REPO = "https://repository.officiele-overheidspublicaties.nl/bwb"


class Antw:
    def __init__(self, inhoud, code=200, url=None):
        self.status_code = code
        self.text = inhoud if isinstance(inhoud, str) else json.dumps(inhoud)
        self.content = self.text.encode()
        self.url, self.cache_key, self.from_cache, self.created_at = url, None, False, None

    def json(self):
        return json.loads(self.text)


class Nep:
    """Vervangt bronnen.sessie(); geeft per url een vast antwoord en onthoudt elke aanroep."""
    def __init__(self, gids):
        self.gids, self.vragen = gids, []
        self.cache = self

    def delete(self, *a, **k):
        pass

    def request(self, methode, url, **opties):
        self.vragen.append((methode, url, opties))
        r = self.gids(methode, url, opties) if callable(self.gids) else self.gids.get(url, Antw("Not found", 404))
        if isinstance(r, Exception):
            raise r
        if not isinstance(r, Antw):
            r = Antw(r)
        r.url = r.url or url
        return r


class Basis(unittest.TestCase):
    def setUp(self):
        self.oud = b.sessie, b.nu
        b.nu = lambda: datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        (b.MAP / "zelftest.json").write_text(json.dumps({f.__name__: {"geslaagd": True} for f in b.ZELFTEST}))

    def tearDown(self):
        b.sessie, b.nu = self.oud

    def bron(self, gids):
        self.nep = Nep(gids)
        b.sessie = lambda: self.nep
        return self.nep

    def draai(self, functie, waarde, gids):
        self.bron(gids)
        return b.draai(functie, waarde)

    def vraag(self, v, gids):
        self.bron(gids)
        return b.vraag([v])[0]


# ------------------------------------------------------------------ wet

def expr(label, begin, eind="9999-12-31", z1=None, z2=None, weg=False):
    zicht = f"<zichtdatum_start>{z1}</zichtdatum_start>" if z1 else ""
    zicht += f"<zichtdatum_eind>{z2}</zichtdatum_eind>" if z2 else ""
    return (f'<expression label="{label}"><metadata><datum_inwerkingtreding>{begin}</datum_inwerkingtreding>'
            f'<einddatum>{eind}</einddatum>{zicht}</metadata><manifestation label="xml">'
            f'<item label="x_{label}.xml" _deleted="{str(weg).lower()}" /></manifestation></expression>')


def manifest(*expressies, work=""):
    return (f'<?xml version="1.0" encoding="utf-8"?><work label="x" _latestItem="x"><metadata>{work}</metadata>'
            + "".join(expressies) + "</work>")


def art(nr, inhoud):
    return f'<artikel status="goed"><kop><label>Artikel</label><nr status="officieel">{nr}</nr></kop>{inhoud}</artikel>'


def toestand(inhoud, na=""):
    return ('<?xml version="1.0" encoding="UTF-8"?><toestand><wetgeving><intitule>Testwet</intitule><wet-besluit>'
            f'<wettekst>{inhoud}</wettekst></wet-besluit>{na}</wetgeving></toestand>')


def wetgids(bwb, man, teksten):
    g = {f"{REPO}/{bwb}/manifest.xml": Antw(man)}
    for label, xml in teksten.items():
        g[f"{REPO}/{bwb}/{label}/xml/{bwb}_{label}.xml"] = Antw(xml) if isinstance(xml, str) else xml
    return g


# [Z] letterlijk, ingekort tot intitule, citeertitel en artikel 8.
META = ('<meta-data><brondata><oorspronkelijk><publicatie effect="nieuwe-regeling" soort="Stb" urlidentifier="stb-2005-369">'
        '<publicatiejaar>2005</publicatiejaar><publicatienr>369</publicatienr><uitgiftedatum isodatum="2005-07-26">26-07-2005'
        '</uitgiftedatum><ondertekeningsdatum isodatum="2005-06-16">16-06-2005</ondertekeningsdatum><dossierref dossier="29762">'
        '29762</dossierref></publicatie></oorspronkelijk></brondata></meta-data>')
ZORG = ('<?xml version="1.0" encoding="UTF-8"?><toestand bwb-id="BWBR0018451" inwerkingtreding="2025-01-01"><wetgeving soort="wet">'
        '<intitule status="goed">Wet van 16 juni 2005, houdende regels inzake de aanspraak op een financiële tegemoetkoming in de '
        'premie van een zorgverzekering vanwege een laag inkomen (Wet op de zorgtoeslag)' + META + '</intitule>'
        '<citeertitel status="officieel">Wet op de zorgtoeslag ' + META + '</citeertitel><wet-besluit><wettekst>'
        '<artikel label="Artikel 8" status="goed"><kop><label>Artikel</label><nr>8</nr></kop>'
        '<al>Deze wet wordt aangehaald als: Wet op de zorgtoeslag.</al> ' + META + '</artikel></wettekst></wet-besluit></wetgeving></toestand>')

# [F] letterlijk, ingekort; het lid bevat de formule alleen als plaatje.
FORMULE = ('<artikel label="Artikel 22a" status="goed"><kop><label>Artikel</label><nr status="officieel">22a</nr>'
           '<titel status="officieel">Kostendelersnorm</titel></kop><lid><lidnr status="officieel">1</lidnr>'
           '<al>Indien de belanghebbende van 21 jaar of ouder een of meer kostendelende medebewoners heeft, is de norm per '
           'kalendermaand voor de belanghebbende:</al><plaatje><illustratie id="256403" formaat="png" type="tekst" '
           'naam="256403.png"/></plaatje><al>Hierbij staat:</al><lijst level="single" type="expliciet"><li><li.nr>•</li.nr>'
           '<al>A voor het aantal kostendelende medebewoners; en</al></li><li><li.nr>•</li.nr><al>B voor de norm, bedoeld in '
           'artikel:</al><lijst><li><li.nr>a.</li.nr><al><intref>21, onderdeel b</intref>, indien jonger;</al></li></lijst></li>'
           '</lijst></lid></artikel>')

# [M] RETROACTIVE_MANIFEST: op 1 juli gewijzigd met terugwerkende kracht tot 1 januari.
RETRO = manifest(expr("2026-01-01_0", "2026-01-01", "2026-06-30", "2026-01-01", "2026-06-30"),
                 expr("2026-07-01_0", "2026-07-01", "9999-12-31", "2026-07-01", "9999-12-31"),
                 expr("2026-01-01_1", "2026-01-01", "2026-06-30", "2026-07-01", "9999-12-31"))
W = "BWBR0000001"


class GoedWet(Basis):
    def wet(self, waarde, man, teksten):
        return self.draai(b.wet, waarde, wetgids(waarde.split()[0], man, teksten))

    def test_terugwerkende_wijziging(self):
        t = {x: toestand(art("1", f"<al>{x}</al>")) for x in ("2026-01-01_0", "2026-01-01_1", "2026-07-01_0")}
        r = self.wet(f"{W} 1 2026-03-01", RETRO, t)
        self.assertEqual((r["status"], r["velden"]["tekst"]), ("gevonden", "2026-01-01_1"))
        self.assertEqual(self.wet(f"{W} 1", RETRO, t)["velden"]["tekst"], "2026-07-01_0")
        self.assertEqual([m for m, _, _ in self.nep.vragen], ["GET", "GET"])

    def test_volgnummer_is_een_getal_en_toekomst_telt_niet(self):
        man = manifest(expr("2024-01-01_10", "2024-01-01"), expr("2024-01-01_9", "2024-01-01"),
                       expr("2027-01-01_0", "2027-01-01"))  # [M] test_resolve_compares_the_sequence_as_a_number
        r = self.wet(f"{W} 1", man, {"2024-01-01_10": toestand(art("1", "<al>tien</al>"))})
        self.assertEqual(r["velden"]["tekst"], "tien")
        self.assertEqual(self.wet(f"{W} 1 2027-01-01", man, {})["status"], "onbekend")

    def test_vervallen_wet_met_einddatum_en_wet_zonder_tekst(self):
        # [M] test_resolve_date_after_withdrawal en test_parse_manifest_withdrawn_law_classified
        man = manifest(expr("2006-01-01_0", "2006-01-01", "2007-06-30"))
        self.assertEqual(self.wet("BWBR0002089 1", man, {})["status"], "onbekend")
        leeg = '<work label="BWBR0025304"><metadata><datum_intrekking>2013-01-01</datum_intrekking></metadata></work>'
        self.assertEqual(self.wet("BWBR0025304 1", leeg, {})["status"], "onbekend")

    def test_artikelnummers(self):
        xml = toestand("".join(art(n, f"<al>tekst {n}</al>") for n in ("3:4", "2.10", "2.1", "1a", "1", "8:36c")))
        for n in ("3:4", "2.10", "2.1", "1a", "1", "8:36c", "1A"):
            r = self.wet(f"{W} {n}", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": xml})
            self.assertEqual(r["velden"]["tekst"], f"tekst {n.lower()}")
        r = self.wet(f"{W} 99", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": xml})
        self.assertEqual(r["status"], "niet_gevonden")

    def test_zelfde_nummer_in_bijlage_is_onvolledig(self):
        xml = toestand(art("1", "<al>wet</al>"), "<bijlage><kop><nr>1</nr></kop>" + art("1", "<al>bijlage</al>") + "</bijlage>")
        r = self.wet(f"{W} 1", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": xml})
        self.assertEqual((r["status"], r["velden"]["tekst"]), ("onvolledig", "wet"))

    def test_geneste_lijst_en_vervallen_lid(self):
        # [S] nested_marked_list en vervallen_lid
        inhoud = ('<lid><lidnr>1.</lidnr><al>In deze wet:</al><lijst><li><li.nr>a.</li.nr><al>zaak:</al><lijst><li>'
                  '<li.nr>1°</li.nr><al>een ding</al></li></lijst></li></lijst></lid>'
                  '<lid><lidnr>2.</lidnr><al><redactie type="vervanging">Vervallen.</redactie></al></lid>')
        r = self.wet(f"{W} 5", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": toestand(art("5", inhoud))})
        self.assertEqual(r["velden"]["tekst"], "1. In deze wet:\na. zaak:\n1° een ding\n2. Vervallen.")

    def test_storing_en_kapotte_xml(self):
        for a in (Antw("<work>"), Antw("x", 503), Antw("x", 429), requests.TooManyRedirects(), requests.Timeout()):
            self.assertEqual(self.draai(b.wet, f"{W} 1", lambda *_, a=a: a)["status"], "onbekend")
        self.assertEqual(self.draai(b.wet, f"{W} 1", {})["status"], "niet_gevonden")


class DefectWet(GoedWet):
    """Erft alleen de hulpmethode; de goede tests worden hier niet herhaald."""

    def test_ingetrokken_wet_met_open_tekst(self):
        # [M] test_a_repealed_law_has_ended_although_its_text_has_not: "BWB does not always end the last text of a repealed law".
        man = manifest(expr("2019-05-01_0", "2019-05-01"), work="<datum_intrekking>2024-01-01</datum_intrekking>")
        self.bron(wetgids(W, man, {"2019-05-01_0": toestand(art("1", "<al>Oude regel.</al>"))}))
        r = b.vraag([f"wet:{W} 1"])[0]
        self.assertFalse(r["zeker"], f"ingetrokken per 2024-01-01, maar: {r['bronnen'][0].get('velden')}")

    def test_formule_als_plaatje_wordt_gemeld(self):
        # [R]: "so an article whose norm is stated as a picture does not read as complete".
        self.bron(wetgids("BWBR0015703", manifest(expr("2022-01-01_0", "2022-01-01")), {"2022-01-01_0": toestand(FORMULE)}))
        r = b.vraag(["wet:BWBR0015703 22a"])[0]
        self.assertFalse(r["zeker"] and "formule" not in r["bronnen"][0]["velden"]["tekst"].lower(),
                         r["bronnen"][0]["velden"]["tekst"][:190])

    def test_artikel_alleen_in_bijlage(self):
        # [C]: de Awb zelf kent alleen nummers als 8:5; artikel 4 staat alleen in bijlage 2 (B2:4). [X] bijlage/artikel.
        xml = toestand(art("8:5", "<al>1 Geen beroep kan worden ingesteld.</al>"),
                       "<bijlage><kop><label>Bijlage</label><nr>2</nr></kop>" + art("4", "<al>Tegen een besluit, genomen op grond van "
                       "een in dit artikel genoemd voorschrift, kan beroep worden ingesteld bij het College van Beroep voor het "
                       "bedrijfsleven.</al>") + "</bijlage>")
        self.bron(wetgids("BWBR0005537", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": xml}))
        r = b.vraag(["wet:BWBR0005537 4"])[0]
        self.assertFalse(r["zeker"] and "bijlage" not in json.dumps(r).lower(), r["bronnen"][0].get("velden"))

    def test_titel_zonder_publicatiegegevens(self):
        r = self.wet("BWBR0018451 8", manifest(expr("2025-01-01_0", "2025-01-01")), {"2025-01-01_0": ZORG})
        self.assertEqual(r["velden"]["wet"], "Wet op de zorgtoeslag")

    def test_tabel_houdt_kolommen(self):
        # CALS-tabel; `row` en `entry` staan ook in de module. Waarden: Wet IB 2001 art. 2.10, 2026-01-01; tweede cel leeg gemaakt.
        rij = "".join(f"<entry>{c}</entry>" for c in ("<al>€ 78.426</al>", "", "<al>€ 18.001</al>", "<al>49,50%</al>"))
        tabel = f"<table><tgroup cols=\"4\"><tbody><row>{rij}</row></tbody></tgroup></table>"
        r = self.wet(f"{W} 2.10", manifest(expr("2026-01-01_0", "2026-01-01")),
                     {"2026-01-01_0": toestand(art("2.10", tabel))})
        regel = r["velden"]["tekst"].split("\n")[0]
        self.assertRegex(regel, r"€ 78\.426\s*\S+\s*\S*\s*€ 18\.001.*49,50%", "rij valt uiteen en de lege cel verdwijnt: "
                         + repr(r["velden"]["tekst"]))

    def test_superscript_en_noot_veranderen_getal_niet(self):
        # [R] registreert sup, sub, noot en nootref als BWB-elementen.
        r = self.wet(f"{W} 1", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": toestand(
            art("1", "<al>een kans van 10<sup>6</sup> en een bedrag van € 21<noot><noot.nr>1</noot.nr></noot> per jaar</al>"))})
        t = r["velden"]["tekst"]
        self.assertNotIn("106", t)
        self.assertNotIn("211", t)

    def test_verwijderd_bestand_overslaan(self):
        # [M] test_resolve_skips_deleted_expressions; "Deleted items return redirect loops instead of 404s".
        man = manifest(expr("2026-01-01_0", "2026-01-01"), expr("2026-01-15_0", "2026-01-15", weg=True))
        g = wetgids("BWBR0029244", man, {"2026-01-01_0": toestand(art("1", "<al>goed</al>")),
                                         "2026-01-15_0": requests.TooManyRedirects()})
        r = self.draai(b.wet, "BWBR0029244 1", g)
        self.assertEqual(r["status"], "gevonden", r.get("reden"))

    def test_ontbrekend_tekstbestand_is_geen_niet_gevonden(self):
        r = self.wet(f"{W} 1", manifest(expr("2026-01-01_0", "2026-01-01")), {})
        self.assertEqual(r["status"], "onbekend", r.get("reden"))

    def test_nummer_alleen_in_label(self):
        # regelrecht harvester.rs, parse_articles: zonder kop/nr geldt het attribuut label.
        xml = toestand('<artikel label="Artikel 5" status="goed"><al>tekst</al></artikel>')
        r = self.wet(f"{W} 5", manifest(expr("2026-01-01_0", "2026-01-01")), {"2026-01-01_0": xml})
        self.assertNotEqual(r["status"], "niet_gevonden")

    def test_nederlandse_dag(self):
        b.nu = lambda: datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)  # in Nederland 1 januari 2027, 00:30
        man = manifest(expr("2026-01-01_0", "2026-01-01", "2026-12-31"), expr("2027-01-01_0", "2027-01-01"))
        r = self.wet(f"{W} 1", man, {"2026-01-01_0": toestand(art("1", "<al>oud</al>")),
                                     "2027-01-01_0": toestand(art("1", "<al>nieuw</al>"))})
        self.assertEqual(r["velden"]["tekst"], "nieuw")


for _n in [n for n in vars(GoedWet) if n.startswith("test_")]:
    setattr(DefectWet, _n, None)


# ------------------------------------------------------------------ rechtspraak

def ecli_xml(ecli, extra="", datum="<dcterms:date rdfs:label=\"Uitspraakdatum\">2019-12-20</dcterms:date>"):
    # [RS] elementnamen; waarden van ECLI:NL:HR:2019:2006 (zaaknummer 19/00135, uitspraak 20-12-2019, civiel recht)
    return ('<?xml version="1.0" encoding="utf-8"?><open-rechtspraak xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            'xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:psi="http://psi.rechtspraak.nl/"><rdf:RDF><rdf:Description>'
            f'<dcterms:identifier>{ecli}</dcterms:identifier><dcterms:format>text/xml</dcterms:format>'
            '<dcterms:modified>2020-01-13T10:00:00</dcterms:modified><dcterms:issued>2019-12-20</dcterms:issued>'
            '<dcterms:creator>Hoge Raad</dcterms:creator>' + datum + '<psi:zaaknummer>19/00135</psi:zaaknummer>'
            '<dcterms:type>Uitspraak</dcterms:type><dcterms:subject>Civiel recht</dcterms:subject>' + extra +
            '</rdf:Description><rdf:Description><dcterms:identifier>http://deeplink.rechtspraak.nl/uitspraak?id='
            f'{ecli}</dcterms:identifier><dcterms:format>text/html</dcterms:format></rdf:Description></rdf:RDF></open-rechtspraak>')


HR = "ECLI:NL:HR:2019:2006"


class GoedRechtspraak(Basis):
    def test_uitspraak_en_aanvraag(self):
        r = self.draai(b.rechtspraak, HR.lower(), lambda *_: ecli_xml(HR))
        self.assertEqual(r["status"], "gevonden")
        self.assertTrue(b.ZELFTEST[b.rechtspraak][1](r["velden"]))
        self.assertEqual(r["velden"]["zaaknummer"], "19/00135")
        self.assertEqual(self.nep.vragen[0][1], f"https://data.rechtspraak.nl/uitspraken/content?id={HR}&return=META")

    def test_andere_leeg_ontbrekend_en_storing(self):
        self.assertEqual(self.draai(b.rechtspraak, HR, lambda *_: ecli_xml("ECLI:NL:HR:2019:2007"))["status"], "onbekend")
        self.assertEqual(self.draai(b.rechtspraak, HR, lambda *_: "<open-rechtspraak/>")["status"], "onbekend")
        self.assertEqual(self.draai(b.rechtspraak, HR, lambda *_: ecli_xml(HR, datum=""))["status"], "onvolledig")
        self.assertEqual(self.draai(b.rechtspraak, HR, lambda *_: Antw("x", 429))["status"], "onbekend")
        self.assertEqual(self.draai(b.rechtspraak, HR, {})["status"], "niet_gevonden")


class DefectRechtspraak(Basis):
    def test_meer_zaaknummers_en_rechtsgebieden(self):
        # [RS] MULTIPLE_VALUE_FIELDS = {"subject", "zaaknummer"}
        xml = ecli_xml(HR, "<psi:zaaknummer>19/00136</psi:zaaknummer><dcterms:subject>Bestuursrecht</dcterms:subject>")
        r = self.draai(b.rechtspraak, HR, lambda *_: xml)
        self.assertTrue("19/00136" in json.dumps(r["velden"]) or r["status"] == "onvolledig", r["velden"])

    def test_reden_bij_niet_gepubliceerd(self):
        r = self.draai(b.rechtspraak, HR, {})
        self.assertIn("publiceer", r["reden"].replace("gepubliceerd", "publiceer"))


# ------------------------------------------------------------------ crossref

LANCET = "10.1016/S0140-6736(97)11096-0"


def werk(doi, **meer):
    # [CR] velden; melding in de vorm van DOI 10.1021/am300292v
    return {"status": "ok", "message-type": "work", "message-version": "1.0.0", "message": {
        "DOI": doi.lower(), "title": ["RETRACTED: Ileal-lymphoid-nodular hyperplasia"], "container-title": ["The Lancet"],
        "publisher": "Elsevier BV", "type": "journal-article", "issued": {"date-parts": [[1998, 2]]},
        "updated-by": [{"DOI": "10.1016/s0140-6736(10)60175-4", "type": "retraction", "label": "Retraction",
                        "source": "retraction-watch", "updated": {"date-parts": [[2010, 2, 2]]}, "record-id": "4050"}], **meer}}


class GoedCrossref(Basis):
    def test_artikel_met_intrekking(self):
        r = self.draai(b.crossref, LANCET, lambda *_: werk(LANCET))
        self.assertEqual((r["status"], r["velden"]["gepubliceerd"]), ("gevonden", "1998-02"))
        self.assertEqual(r["velden"]["meldingen_over_dit_artikel"][0]["soort"], "retraction")
        self.assertTrue(b.ZELFTEST[b.crossref][1](r["velden"]))
        self.assertEqual(self.nep.vragen[0][1], "https://api.crossref.org/works/10.1016%2FS0140-6736%2897%2911096-0")

    def test_lege_datum_titel_ander_en_storing(self):
        r = self.draai(b.crossref, LANCET, lambda *_: werk(LANCET, issued={"date-parts": [[None]]}))
        self.assertNotIn("gepubliceerd", r["velden"])
        self.assertEqual(self.draai(b.crossref, LANCET, lambda *_: werk(LANCET, title=[]))["status"], "onvolledig")
        self.assertEqual(self.draai(b.crossref, LANCET, lambda *_: werk("10.1000/1"))["status"], "onbekend")
        self.assertEqual(self.draai(b.crossref, LANCET, lambda *_: Antw("Too many", 429))["status"], "onbekend")
        self.assertEqual(self.draai(b.crossref, LANCET, lambda *_: Antw("Resource not found.", 404))["status"], "niet_gevonden")


class DefectDoi(Basis):
    def setUp(self):
        super().setUp()
        c = b.db()
        rec = {"Record ID": "4050", "Title": "Ileal-lymphoid-nodular hyperplasia", "Journal": "Lancet", "RetractionDate":
               "2/2/2010 0:00", "RetractionDOI": "10.1016/S0140-6736(10)60175-4", "RetractionNature": "Retraction", "Reason": ""}
        with c:
            c.execute("DELETE FROM rij"), c.execute("DELETE FROM record")
            c.execute("INSERT INTO record VALUES('retraction_watch',0,?)", (json.dumps(rec),))
            c.execute("INSERT INTO rij VALUES('retraction_watch',?,0)", (b.normaal(LANCET),))
            c.execute("INSERT OR REPLACE INTO stand VALUES('retraction_watch','',?,?,1)", ("x", b.iso(b.nu())))
        c.close()

    def bij(self, vraag):
        goed = "https://api.crossref.org/works/10.1016%2FS0140-6736%2897%2911096-0"
        r = self.vraag("doi:" + vraag, lambda m, u, o: werk(LANCET) if u.lower() == goed.lower() else Antw(
            "Resource not found.", 404) if "crossref" in u else {"records": [{"status": "error"}]})
        return {x["bron"]: x["status"] for x in r["bronnen"]}

    def test_controle_kale_doi(self):
        self.assertEqual(self.bij(LANCET)["intrekking_doi"], "gevonden")

    def test_gecodeerde_link(self):
        s = self.bij("https://doi.org/10.1016/S0140-6736%2897%2911096-0")
        self.assertNotIn("niet_gevonden", (s["crossref"], s["intrekking_doi"]), s)

    def test_punt_aan_het_eind(self):
        s = self.bij(LANCET + ".")
        self.assertNotIn("niet_gevonden", (s["crossref"], s["intrekking_doi"]), s)


# ------------------------------------------------------------------ pubmed

def esum(nr, **velden):
    return {"header": {"type": "esummary", "version": "0.3"}, "result": {"uids": [nr], nr: {"uid": nr, **velden}}}


class GoedPubmed(Basis):
    def test_ingetrokken(self):
        r = self.draai(b.pubmed, "9500320", lambda *_: esum("9500320", title="Ileal", fulljournalname="Lancet (London, England)",
                       pubdate="1998 Feb 28", sortpubdate="1998/02/28 00:00", pubtype=["Journal Article", "Retracted Publication"],
                       articleids=[{"idtype": "pubmed", "value": "9500320"}, {"idtype": "doi", "value": LANCET}]))
        self.assertTrue(b.ZELFTEST[b.pubmed][1](r["velden"]))
        self.assertEqual(r["velden"]["doi"], LANCET)
        self.assertIn("esummary.fcgi?db=pubmed&id=9500320&retmode=json", self.nep.vragen[0][1])

    def test_fouten(self):
        f = lambda *_: esum("999999999", error="cannot get document summary")
        self.assertEqual(self.draai(b.pubmed, "999999999", f)["status"], "niet_gevonden")
        for a in (Antw({"error": "API rate limit exceeded", "count": "4"}, 429), {"error": "API rate limit exceeded"},
                  {"header": {}, "esummaryresult": ["Empty id list - nothing todo"]}, esum("1", title="ander")):
            self.assertEqual(self.draai(b.pubmed, "33301246", lambda *_, a=a: a)["status"], "onbekend")


class DefectPubmed(Basis):
    def test_geen_dag_verzinnen(self):
        # UALIB-kookboek: 'pubdate': '2022 Jan' bij 'sortpubdate': '2022/01/01 00:00' (paar via zoekuittreksel); [PM], zelf gelezen: '2016',
        # sortpubdate '2016/11/23 00:00', met de opmerking "may not be equivalent to the publication date".
        r = self.draai(b.pubmed, "27933103", lambda *_: esum("27933103", title="t", pubdate="2022 Jan", sortpubdate="2022/01/01 00:00"))
        self.assertEqual(r["velden"]["gepubliceerd"], "2022 Jan")


# ------------------------------------------------------------------ studie

def ct(nct, **status):
    return {"protocolSection": {"identificationModule": {"nctId": nct, "briefTitle": "Vaccine Against COVID-19"},
            "statusModule": {"overallStatus": "RECRUITING", "startDateStruct": {"date": "2026-02", "type": "ACTUAL"},
                             "lastUpdatePostDateStruct": {"date": "2026-11-02", "type": "ESTIMATED"}, **status},
            "designModule": {"phases": ["PHASE2", "PHASE3"]}}, "hasResults": False}


class GoedStudie(Basis):
    def test_onderzoek(self):
        r = self.draai(b.studie, "nct04368728", lambda *_: ct("NCT04368728"))
        self.assertEqual((r["status"], r["velden"]["resultaten_geplaatst"]), ("gevonden", False))
        self.assertTrue(b.ZELFTEST[b.studie][1](r["velden"]))
        self.assertEqual(self.nep.vragen[0][1], "https://clinicaltrials.gov/api/v2/studies/NCT04368728")
        self.assertEqual(self.draai(b.studie, "NCT00000001", lambda *_: ct("NCT00000002"))["status"], "onbekend")
        self.assertEqual(self.draai(b.studie, "NCT99999999", {})["status"], "niet_gevonden")
        self.assertEqual(self.draai(b.studie, "NCT00000001", lambda *_: Antw("x", 403))["status"], "onbekend")
        leeg = {"protocolSection": {"identificationModule": {"nctId": "NCT00000001", "briefTitle": "t"}}}
        self.assertEqual(self.draai(b.studie, "NCT00000001", lambda *_: leeg)["status"], "onvolledig")


class DefectStudie(Basis):
    def test_verwachte_einddatum_is_herkenbaar(self):
        # [CT] DateStruct: "`type` is the ACTUAL/ESTIMATED qualifier"
        r = self.draai(b.studie, "NCT00000001", lambda *_: ct("NCT00000001", completionDateStruct={"date": "2028-05", "type": "ESTIMATED"}))
        self.assertRegex(json.dumps([r["velden"], r["let_op"]]).lower(), "estimated|verwacht")


# ------------------------------------------------------------------ endoflife

def eol(naam, **v):
    return {"schema_version": "1.2.0", "generated_at": "2026-12-21T00:00:00+00:00", "result": {
        "name": naam, "isLts": False, "isEol": False, "eolFrom": None, "isMaintained": True,
        "latest": {"name": naam + ".1", "date": "2026-12-01", "link": None}, **v}}


class GoedEndoflife(Basis):
    def test_versie(self):
        r = self.draai(b.endoflife, "python 3.8", lambda *_: eol("3.8", isEol=True, eolFrom="2024-10-07", isMaintained=False))
        self.assertEqual(r["status"], "gevonden")
        self.assertTrue(b.ZELFTEST[b.endoflife][1](r["velden"]))
        self.assertIs(r["velden"]["wordt_onderhouden"], False)
        self.assertEqual(self.nep.vragen[0][1], "https://endoflife.date/api/v1/products/python/releases/3.8")
        self.assertEqual(self.draai(b.endoflife, "python 3.8", lambda *_: eol("3.9"))["status"], "onbekend")
        self.assertEqual(self.draai(b.endoflife, "python 9.9", lambda *_: Antw("<html>", 404))["status"], "niet_gevonden")
        r = self.draai(b.endoflife, "x 1", lambda *_: eol("1", eolFrom="2030-01-01", latest=None))
        self.assertEqual(r["status"], "gevonden")


class DefectEndoflife(Basis):
    def test_betaald_onderhoud(self):
        # [E] ubuntu.md 20.04: eol 2025-05-31, eoes 2030-04-23. isMaintained: "can be any level of support, even extended support".
        r = self.draai(b.endoflife, "ubuntu 20.04", lambda *_: eol("20.04", isEol=True, eolFrom="2025-05-31", isEoes=False,
                                                                   eoesFrom="2030-04-23", isEoas=True, eoasFrom="2022-10-01"))
        self.assertRegex(json.dumps([r["velden"], r["let_op"]]).lower(), "2030-04-23|verlengd|extended", r["velden"])

    def test_geen_einddatum_bekend(self):
        # [E] macos.md 26: eol: false; openapi: eolFrom "is null when the date is not known".
        r = self.draai(b.endoflife, "macos 26", lambda *_: eol("26"))
        self.assertEqual(r["status"], "gevonden", r.get("ontbreekt"))


# ------------------------------------------------------------------ epss

class GoedEpss(Basis):
    def test_score(self):
        d = {"status": "OK", "status-code": 200, "version": "1.0", "access": "public", "total": 1, "offset": 0, "limit": 100,
             "data": [{"cve": "CVE-2021-44228", "epss": "0.944040000", "percentile": "0.999600000", "date": "2026-12-20"}]}
        r = self.draai(b.epss, "cve-2021-44228", lambda *_: d)
        self.assertEqual((r["status"], r["velden"]["kans_op_misbruik_30_dagen"]), ("gevonden", 0.94404))
        self.assertTrue(b.ZELFTEST[b.epss][1](r["velden"]))
        self.assertEqual(self.nep.vragen[0][1], "https://api.first.org/data/v1/epss?cve=CVE-2021-44228")
        self.assertEqual(self.draai(b.epss, "CVE-2026-99999", lambda *_: {**d, "total": 0, "data": []})["status"], "niet_gevonden")
        self.assertEqual(self.draai(b.epss, "CVE-2021-44229", lambda *_: d)["status"], "onbekend")


class DefectEpss(Basis):
    def test_antwoord_zonder_data_is_geen_antwoord(self):
        for d in ({}, {"status": "ERROR", "status-code": 500, "message": "storing"}):
            r = self.draai(b.epss, "CVE-2021-44228", lambda *_, d=d: d)
            self.assertEqual(r["status"], "onbekend", d)


# ------------------------------------------------------------------ osv

JF85 = {"id": "GHSA-jf85-cpcp-j695", "aliases": ["CVE-2019-10744"], "summary": "Prototype Pollution in lodash", "affected": [
    {"package": {"ecosystem": e, "name": n}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": f}]}]}
    for e, n, f in (("npm", "lodash", "4.17.12"), ("npm", "lodash-es", "4.17.14"), ("npm", "lodash-amd", "4.17.13"),
                    ("npm", "lodash.defaultsdeep", "4.6.1"), ("RubyGems", "lodash-rails", "4.17.12"))]}  # [G7]


class GoedOsv(Basis):
    def test_aanvraag_paginas_en_samenvoegen(self):
        def gids(m, u, o):
            if not o["json"].get("page_token"):
                return {"next_page_token": "abc"}  # [O]: "might contain only the next_page_token"
            return {"vulns": [{"id": "GHSA-1", "aliases": ["CVE-1"], "affected": []}, {"id": "PYSEC-1", "aliases": ["CVE-1"]},
                              {"id": "GHSA-2", "withdrawn": "2025-01-01T00:00:00Z"}]}
        r = self.draai(b.osv_pypi, "jinja2@2.4.1", gids)
        self.assertEqual(r["velden"]["bekende_lekken"], 1)
        self.assertEqual(self.nep.vragen[0][:2], ("POST", "https://api.osv.dev/v1/query"))
        self.assertEqual(self.nep.vragen[1][2]["json"],
                         {"package": {"name": "jinja2", "ecosystem": "PyPI"}, "version": "2.4.1", "page_token": "abc"})
        fout = lambda *_: Antw({"code": 3, "message": "Invalid query."}, 400)
        self.assertEqual(self.draai(b.osv_pypi, "jinja2@2.4.1", fout)["status"], "onbekend")


def npm_osv(m, u, o):
    """Register: lodash bestaat, Lodash niet (nagegaan op registry.npmjs.org). OSV: exacte naam [O]."""
    if "osv.dev" in u:
        return {"vulns": [JF85]} if o["json"]["package"]["name"] == "lodash" else {}
    return {"name": "lodash", "version": "4.17.21" if u.endswith("latest") else "4.17.11"} if "/lodash/" in u else Antw("{}", 404)


class DefectOsv(Basis):
    def test_hoofdletter_in_npm_naam(self):
        # [O]: "Package names are matched exactly, except ..." PyPI, NuGet en crates.io
        r = self.vraag("npm:Lodash@4.17.11", npm_osv)
        osv = next(x for x in r["bronnen"] if x["bron"] == "osv_npm")
        self.assertFalse(osv["zeker"] and osv["velden"]["bekende_lekken"] == 0, osv)

    def test_niet_bestaande_versie(self):
        # PyPI geeft 404 voor een versie die niet bestaat; OSV geeft dan {}
        r = self.vraag("pypi:jinja2@99.99", lambda m, u, o: {} if "osv.dev" in u else Antw({"message": "Not Found"}, 404)
                       if "99.99" in u else {"info": {"name": "Jinja2", "version": "3.1.6"}, "urls": [], "vulnerabilities": []})
        self.assertFalse(r["zeker"], {k: r[k] for k in ("status", "zeker")})

    def test_opgelost_in_alleen_van_dit_pakket(self):
        r = self.draai(b.osv_npm, "lodash@4.17.11", npm_osv)
        self.assertEqual(r["velden"]["lekken"][0]["opgelost_in"], ["4.17.12"])


# ------------------------------------------------------------------ github

UITGAVE = {"html_url": "https://github.com/octocat/Hello-World/releases/v1.0.0", "tag_name": "v1.0.0", "draft": False,
           "url": "https://api.github.com/repos/octocat/Hello-World/releases/1", "prerelease": False,
           "created_at": "2013-02-27T19:35:32Z", "published_at": "2013-02-27T19:35:32Z"}  # [GH]


class GoedGithub(Basis):
    def test_uitgave(self):
        r = self.draai(b.github, "octocat/Hello-World", lambda *_: UITGAVE)
        self.assertEqual((r["status"], r["velden"]["nieuwste_uitgave"]), ("gevonden", "v1.0.0"))
        self.assertEqual(self.nep.vragen[0][1], "https://api.github.com/repos/octocat/Hello-World/releases/latest")
        self.assertEqual(self.nep.vragen[0][2]["headers"]["Accept"], "application/vnd.github+json")
        self.assertEqual(self.draai(b.github, "octocat/x", {})["status"], "onbekend")
        self.assertEqual(self.draai(b.github, "octocat/x", lambda *_: Antw({"message": "rate limit"}, 403))["status"], "onbekend")


class DefectGithub(Basis):
    def test_hernoemde_repo_wordt_gemeld(self):
        # docs.github.com, best practices: "any request may result in a redirection"; requests volgt de 301 vanzelf.
        r = self.vraag("github:oude-naam/project", lambda *_: Antw(UITGAVE, url="https://api.github.com/repositories/1/releases/latest"))
        self.assertTrue(not r["zeker"] or any("octocat" in x.lower() or "verhuisd" in x for x in r["bronnen"][0]["let_op"]),
                        r["bronnen"][0]["velden"])


if __name__ == "__main__":
    unittest.main()
