"""Offline toets van gleif, kvk_open, vies, pdok + _bag, rdap, dns en ecb uit tools/bronnen/bronnen.py.

    venv/bin/python test_zakelijk.py            (of: python -m unittest test_zakelijk)
    BRONNEN_PY=<map met bronnen.py>             (standaard: de map in de repo)

Klassen die op "Fout" eindigen leggen een gebrek vast en horen te falen tot het is hersteld.
Namen, nummers en adressen zijn verzonnen, of staan letterlijk in de genoemde openbare documentatie.
"""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

os.environ["BRONNEN_MAP"] = tempfile.mkdtemp(prefix="toets_zakelijk_")
sys.path.insert(0, os.environ.get("BRONNEN_PY") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
import requests  # noqa: E402

import bronnen as b  # noqa: E402


# ------------------------------------------------------------------ nep-netwerk

def reactie(body, code=200):
    r = requests.Response()
    r.status_code = code
    r._content = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
    r.encoding = "utf-8"
    return r


class NepCache:
    def __init__(self):
        self.gewist, self.bevat = [], False

    def contains(self, url=None):
        return self.bevat

    def create_key(self, *_, **__):
        return "sleutel"

    def get_response(self, *_, **__):
        return None

    def delete(self, *sleutels, **_):
        self.gewist += sleutels


class NepSessie:
    """Geeft per adres (regex) een antwoord en bewaart de verstuurde verzoeken zoals requests ze opbouwt."""

    def __init__(self, routes):
        self.routes, self.verzoeken, self.cache = routes, [], NepCache()

    def request(self, methode, url, expire_after=None, timeout=None, only_if_cached=False, **opties):
        if only_if_cached:  # zo antwoordt requests-cache als er niets (of iets verlopens) in de cache zit
            return reactie("", 504)
        p = requests.Request(methode, url, headers=opties.get("headers"), params=opties.get("params"),
                             json=opties.get("json")).prepare()
        self.verzoeken.append(p)
        for regel, antwoord in self.routes:
            if re.search(regel, p.url):
                if callable(antwoord):
                    antwoord = antwoord(p)
                if isinstance(antwoord, Exception):
                    raise antwoord
                r = antwoord if isinstance(antwoord, requests.Response) else reactie(antwoord)
                r.url = p.url
                return r
        raise AssertionError(f"onverwacht verzoek: {p.url}")


class Basis(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(b.TUSSENTIJD, clear=True), mock.patch.object(b, "nu", lambda: self.nu)):
            p.start()
            self.addCleanup(p.stop)
        self.nu = datetime(2026, 3, 28, 12, 0, tzinfo=timezone.utc)
        (b.MAP / "kvk_laatst.txt").unlink(missing_ok=True)

    def vraag(self, functie, waarde, *routes):
        self.sessie = NepSessie(routes)
        with mock.patch.object(b, "sessie", lambda: self.sessie):
            return b.draai(functie, waarde)

    def heel(self, vraag, *routes):
        """De hele weg zoals een gebruiker hem ziet, met een geslaagde zelftest."""
        self.sessie = NepSessie(routes)
        alles = {f.__name__: {"geslaagd": True} for f in b.ZELFTEST}
        with mock.patch.object(b, "sessie", lambda: self.sessie), mock.patch.object(b, "_zelftest_stand", lambda: alles):
            return b.vraag([vraag], 10)[0]

    def onbekend(self, r):
        self.assertEqual(r["status"], "onbekend", r)
        self.assertNotIn("velden", r)


# ------------------------------------------------------------------ GLEIF
# Vorm en veldnamen: PyPI pygleif 2026.12.1, pygleif/v2/api/models.py (LeiRecord, Entity, Registration, Pagination).
# Filters: raw.githubusercontent.com/StephenAbbott/opencheck/main/backend/opencheck/sources/gleif.py (search_by_local_id).

def lei(kvk="12345678", ra="RA000463", code="724500VOORBEELD00001", naam="Voorbeeld Fabriek B.V.", stand="ACTIVE",
        registratie="ISSUED", **entiteit):
    return {"type": "lei-records", "id": code, "attributes": {
        "lei": code,
        "entity": {"legalName": {"name": naam, "language": "nl"}, "otherNames": [],
                   "legalAddress": {"language": "nl", "addressLines": ["Voorbeeldstraat 1"], "city": "Utrecht",
                                    "region": "NL-UT", "country": "NL", "postalCode": "3500AA"},
                   "registeredAt": {"id": ra, "other": None}, "registeredAs": kvk, "jurisdiction": "NL",
                   "category": "GENERAL", "status": stand, **entiteit},
        "registration": {"initialRegistrationDate": "2014-01-01T00:00:00Z", "lastUpdateDate": "2026-02-01T08:00:00Z",
                         "status": registratie, "nextRenewalDate": "2027-02-01T08:00:00Z",
                         "corroborationLevel": "FULLY_CORROBORATED", "validatedAt": {"id": ra, "other": None},
                         "validatedAs": kvk}}}


def leis(*records, totaal=None):
    n = len(records) if totaal is None else totaal
    return {"meta": {"goldenCopy": {"publishDate": "2026-03-28T08:00:00Z"},
                     "pagination": {"currentPage": 1, "perPage": 15, "from": 1, "to": len(records), "total": n,
                                    "lastPage": 1}},
            "links": {}, "data": list(records)}


class Gleif(Basis):
    def test_gevonden_en_verzoek(self):
        r = self.vraag(b.gleif, "12345678", ("gleif", leis(lei())))
        self.assertEqual(r["status"], "gevonden")
        self.assertEqual(r["velden"]["naam"], "Voorbeeld Fabriek B.V.")
        self.assertEqual(r["velden"]["adres"], ["Voorbeeldstraat 1"])
        p = self.sessie.verzoeken[0]
        self.assertEqual((p.method, urlsplit(p.url).path), ("GET", "/api/v1/lei-records"))
        self.assertEqual(parse_qs(urlsplit(p.url).query),
                         {"filter[entity.registeredAs]": ["12345678"], "filter[entity.registeredAt]": ["RA000463"]})

    def test_leeg_is_niet_gevonden(self):
        self.assertEqual(self.vraag(b.gleif, "12345678", ("gleif", leis()))["status"], "niet_gevonden")

    def test_geen_bruikbaar_antwoord(self):
        for antwoord in (reactie({}, 429), reactie("<html>", 503), {"errors": [{"status": "400", "title": "Invalid"}]},
                         "<html>", requests.Timeout()):
            self.onbekend(self.vraag(b.gleif, "12345678", ("gleif", antwoord)))

    def test_ontbrekende_naam_is_onvolledig(self):
        r = self.vraag(b.gleif, "12345678", ("gleif", leis(lei(legalName={"name": None}))))
        self.assertEqual((r["status"], r["ontbreekt"]), ("onvolledig", ["naam"]))


class GleifFout(Basis):
    def test_ander_record_dan_gevraagd_is_geen_bewijs_van_afwezigheid(self):
        # De bron gaf wél records, maar niet het gevraagde (filter genegeerd of veranderd): dan is niets bewezen.
        r = self.vraag(b.gleif, "12345678", ("gleif", leis(lei(kvk="87654321"), totaal=3000000)))
        self.onbekend(r)

    def test_duplicaat_wint_niet_van_het_geldige_record(self):
        # Status DUPLICATE: "the LEI that should no longer be used" (leireg.de D16_en.pdf); de waarden ISSUED/DUPLICATE/
        # ANNULLED staan ook in npm @pipeworx/mcp-gleif, tools.json.
        dubbel = lei(code="724500DUBBELE0000099", naam="Oude Naam B.V.", stand="NULL", registratie="DUPLICATE")
        r = self.vraag(b.gleif, "12345678", ("gleif", leis(dubbel, lei())))
        self.assertEqual(r["velden"]["lei"], "724500VOORBEELD00001")

    def test_enige_record_vervallen_verklaard(self):
        # Eén record met status ANNULLED/DUPLICATE mag niet als zekere, geldige code doorgaan zonder waarschuwing.
        r = self.vraag(b.gleif, "12345678", ("gleif", leis(lei(stand="NULL", registratie="ANNULLED"))))
        self.assertTrue(any("ANNULLED" in x for x in r.get("let_op", []) + r.get("ontbreekt", [])), r)

    def test_404_op_een_zoekadres_is_onbekend(self):
        # Zoeken zonder treffer geeft 200 met data: []; 404 betekent dat het adres weg is.
        self.onbekend(self.vraag(b.gleif, "12345678", ("gleif", reactie({"errors": []}, 404))))


# ------------------------------------------------------------------ KVK open data
# Adres, 404 en 429: raw.githubusercontent.com/StephenAbbott/opencheck/main/backend/opencheck/sources/kvk.py en
# .../backend/tests/test_kvk.py ({"actief": "J", "rechtsvormCode": "NV"}); datum als JJJJMMDD: .../sources/schemas/kvk.py;
# overige velden: developers.kvk.nl/documentation/open-dataset-basis-bedrijfsgegevens-api.

KVK = {"datumAanvang": "19991231", "actief": "J", "insolventieCode": None, "rechtsvormCode": "BV", "postcodeRegio": "35",
       "activiteiten": [{"sbiCode": "62010", "soortActiviteit": "Hoofdactiviteit"}], "lidstaat": "NL"}


class Kvk(Basis):
    def test_gevonden_en_verzoek(self):
        r = self.vraag(b.kvk_open, "12345678", ("kvk", KVK))
        self.assertEqual(r["status"], "gevonden")
        self.assertEqual((r["velden"]["actief"], r["velden"]["sbi"], r["velden"]["begonnen_op"]),
                         (True, ["62010"], "19991231"))
        self.assertEqual(self.sessie.verzoeken[0].url,
                         "https://opendata.kvk.nl/api/v1/hvds/basisbedrijfsgegevens/kvknummer/12345678")

    def test_inactief_en_insolvent(self):
        r = self.vraag(b.kvk_open, "12345678", ("kvk", {**KVK, "actief": "N", "insolventieCode": "FAIL"}))
        self.assertEqual((r["velden"]["actief"], r["velden"]["insolventie"]), (False, "FAIL"))

    def test_onbekende_datum_wordt_niet_getoond(self):
        for datum in ("00000000", "19990000", "19991200", None):
            self.assertNotIn("begonnen_op", self.vraag(b.kvk_open, "12345678", ("kvk", {**KVK, "datumAanvang": datum}))
                             .get("velden", {}), datum)
            (b.MAP / "kvk_laatst.txt").unlink(missing_ok=True)

    def test_ontbrekend_veld_is_onvolledig(self):
        self.assertEqual(self.vraag(b.kvk_open, "12345678", ("kvk", {"rechtsvormCode": "NV"}))["ontbreekt"], ["actief"])

    def test_limiet(self):
        self.onbekend(self.vraag(b.kvk_open, "12345678", ("kvk", reactie("", 429))))
        r = self.vraag(b.kvk_open, "12345679", ("kvk", KVK))
        self.onbekend(r)
        self.assertEqual(self.sessie.verzoeken, [])


class KvkFout(Basis):
    def test_niet_in_open_set_legt_uit_waarom(self):
        # De set bevat alleen bv's en nv's; een eenmanszaak, vof of stichting geeft dus 404. Zonder die uitleg leest
        # "kvk:... niet_gevonden" als: dit bedrijf bestaat niet. (opencheck kvk.py, _COVERAGE_404)
        r = self.heel("kvk:12345678", ("gleif", leis()), ("opendata.kvk", reactie({"detail": "not found"}, 404)))
        regel = next(x for x in r["bronnen"] if x["bron"] == "kvk_open")
        self.assertRegex(regel["reden"].lower(), r"\bbv|\bnv", r)

    def test_verlopen_cache_omzeilt_de_minuutteller_niet(self):
        # requests-cache: cache.contains() is ook waar voor een verlopen antwoord, terwijl request() dan opnieuw belt.
        import io

        from requests.adapters import BaseAdapter
        from requests_cache import CachedSession
        from urllib3 import HTTPResponse
        gebeld = []

        class Nep(BaseAdapter):
            def send(self, verzoek, **_):
                gebeld.append(verzoek.url)
                return requests.adapters.HTTPAdapter().build_response(verzoek, HTTPResponse(
                    body=io.BytesIO(json.dumps(KVK).encode()), status=200, preload_content=False,
                    headers={"Content-Type": "application/json"}))

            def close(self):
                pass
        s = CachedSession("toets", backend="memory", allowable_methods=("GET", "POST"))
        s.mount("https://", Nep())
        s.request("GET", "https://opendata.kvk.nl/api/v1/hvds/basisbedrijfsgegevens/kvknummer/12345678", expire_after=1)
        time.sleep(1.2)
        (b.MAP / "kvk_laatst.txt").write_text(str(time.time()))  # net is een ander nummer gevraagd
        with mock.patch.object(b, "sessie", lambda: s):
            b.draai(b.kvk_open, "12345678")
        self.assertEqual(len(gebeld), 1, "tweede aanroep binnen een minuut is toch verstuurd")


# ------------------------------------------------------------------ VIES
# Verzoek en antwoordvelden: npm @wisemen/vies 1.0.2, dist/builders/vies-check-vat-number-{command,response}.builder.js;
# foutcodes en errorWrappers: PyPI ambolt-vies 0.1.0, ambolt_vies/__init__.py (_once, RETRYABLE_CODES).

def vies(**anders):
    return {"countryCode": "NL", "vatNumber": "123456789B01", "requestDate": "2026-03-28T12:00:00.785Z", "valid": True,
            "requestIdentifier": "", "name": "VOORBEELD FABRIEK B.V.", "address": "\nVOORBEELDSTRAAT 00001\n3500AA UTRECHT\n",
            "traderName": "---", "traderNameMatch": "NOT_PROCESSED", **anders}


class Vies(Basis):
    def test_geldig_en_verzoek(self):
        r = self.vraag(b.vies, "nl 1234.56.789.b01", ("vies", vies()))
        self.assertEqual((r["status"], r["velden"]["geldig"]), ("gevonden", True))
        p = self.sessie.verzoeken[0]
        self.assertEqual((p.method, p.url),
                         ("POST", "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number"))
        self.assertEqual(json.loads(p.body), {"countryCode": "NL", "vatNumber": "123456789B01"})
        self.assertEqual(p.headers["Content-Type"], "application/json")

    def test_ongeldig_is_een_gevonden_oordeel(self):
        r = self.vraag(b.vies, "NL123456789B01", ("vies", vies(valid=False, name="---", address="---")))
        self.assertIs(r["velden"]["geldig"], False)
        self.assertNotIn("naam", r["velden"])
        self.assertNotIn("adres", r["velden"])

    def test_storing_is_nooit_ongeldig(self):
        for code in ("MS_UNAVAILABLE", "MS_MAX_CONCURRENT_REQ", "TIMEOUT", "SERVICE_UNAVAILABLE",
                     "GLOBAL_MAX_CONCURRENT_REQ", "VAT_BLOCKED", "IP_BLOCKED", "INVALID_INPUT"):
            fout = {"actionSucceed": False, "errorWrappers": [{"error": code}]}
            for antwoord in (fout, reactie(fout, 500), vies(valid=False, userError=code),
                             {"isValid": False, "userError": code}):
                self.onbekend(self.vraag(b.vies, "NL123456789B01", ("vies", antwoord)))

    def test_ander_nummer_en_leeg(self):
        for antwoord in (vies(vatNumber="987654321B01"), {}, {"valid": "true"}, [], reactie("", 404), reactie("", 429)):
            self.onbekend(self.vraag(b.vies, "NL123456789B01", ("vies", antwoord)))


class ViesFout(Basis):
    def test_ander_land(self):
        # Hetzelfde cijferdeel bestaat in meer landen; de bron stuurt countryCode mee, de module kijkt er niet naar.
        self.onbekend(self.vraag(b.vies, "DE123456789", ("vies", vies(countryCode="EL", vatNumber="123456789"))))


# ------------------------------------------------------------------ PDOK Locatieserver
# Antwoordvormen: PDOK/locatieserver wiki, API-Locatieserver, 5.3 (Bolstraat 1), 5.5 (Bolstraat 10A-BS) en 5.4 (leeg).

BOL1 = {"type": "adres", "woonplaatsnaam": "Utrecht", "weergavenaam": "Bolstraat 1, 3581WS Utrecht",
        "gemeentenaam": "Utrecht", "postcode": "3581WS", "provincienaam": "Utrecht",
        "centroide_ll": "POINT(5.13287587 52.08884161)", "nummeraanduiding_id": "0344200000159102",
        "adresseerbaarobject_id": "0344010000158578", "huisnummer": 1, "straatnaam": "Bolstraat"}
BOL10A = {**BOL1, "weergavenaam": "Bolstraat 10A-BS, 3581WX Utrecht", "postcode": "3581WX", "huisnummer": 10,
          "huisletter": "A", "huisnummertoevoeging": "BS", "nummeraanduiding_id": "0344200000057673",
          "adresseerbaarobject_id": "0344010000051091", "centroide_ll": "POINT(5.13338475 52.08876986)"}


def solr(*docs, totaal=None):
    return {"response": {"numFound": len(docs) if totaal is None else totaal, "start": 0, "maxScore": 10.2,
                         "numFoundExact": True, "docs": list(docs)}}


# BAG OGC API v2 draait op PDOK/gokoala. Dat zet een relatie als één sleutel met een punt erin:
# internal/ogc/features/domain/profile.go: newColumnName = relationName + ".href" (RelAsLink), en het verwachte antwoord
# internal/ogc/features/testdata/expected_features_with_rel_as_link.json: "ligplaatsen.href": "http://...".
# Bij een veel-op-veelrelatie is de waarde een lijst (mapRelationValue, IsArray); het officiële schema noemt pand "array"
# (api.pdok.nl/kadaster/bag/ogc/v2/collections/verblijfsobject/schema).
PAND = "https://api.pdok.nl/kadaster/bag/ogc/v2/collections/pand/items/093ae17f-8e83-5560-bbd0-b199227af170"


def vbo(bag="0344010000158578", **anders):
    return {"type": "FeatureCollection", "numberReturned": 1, "features": [{
        "type": "Feature", "id": "40279463-b028-58da-9341-e0e88797a18c", "geometry": None,
        "properties": {"identificatie": bag, "oppervlakte": 85, "gebruiksdoel": "woonfunctie",
                       "status": "Verblijfsobject in gebruik", "pand.href": [PAND], **anders}}]}


def pand(jaar=1923):
    return {"type": "Feature", "id": "093ae17f-8e83-5560-bbd0-b199227af170", "geometry": None,
            "properties": {"identificatie": "0344100000012345", "bouwjaar": jaar, "status": "Pand in gebruik"}}


BAG = (("collections/verblijfsobject", vbo()), ("collections/pand", pand()))


class Pdok(Basis):
    def test_gevonden_en_verzoek(self):
        r = self.vraag(b.pdok, "3581 ws 1", ("locatieserver", solr(BOL1)), *BAG)
        v = r["velden"]
        self.assertEqual((v["adres"], v["lengte_breedte"], v["oppervlakte_m2"]),
                         ("Bolstraat 1, 3581WS Utrecht", [5.13287587, 52.08884161], 85))
        p = self.sessie.verzoeken[0]
        self.assertEqual(p.url.split("?")[0], "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free")
        q = parse_qs(urlsplit(p.url).query)
        self.assertEqual((q["q"], q["fq"], q["rows"]), (["postcode:3581WS AND huisnummer:1"], ["type:adres"], ["50"]))
        bag = self.sessie.verzoeken[1].url
        self.assertEqual(parse_qs(urlsplit(bag).query), {"identificatie": ["0344010000158578"], "f": ["json"]})

    def test_letter_en_toevoeging(self):
        for w in ("3581WX 10A-BS", "3581wx 10 a bs", "3581WX 10-A-BS"):
            r = self.vraag(b.pdok, w, ("locatieserver", solr(BOL10A)), ("bag", reactie("", 500)))
            self.assertEqual(r["velden"]["adres"], "Bolstraat 10A-BS, 3581WX Utrecht", w)

    def test_meer_mogelijkheden_geen_keuze(self):
        r = self.vraag(b.pdok, "3581WX 10", ("locatieserver", solr(BOL10A)))
        self.assertEqual(r["status"], "onvolledig")
        self.assertNotIn("adres", r["velden"])
        self.assertEqual(r["velden"]["mogelijke_adressen"], ["Bolstraat 10A-BS, 3581WX Utrecht"])

    def test_leeg_en_buurman(self):
        for antwoord in (solr(), solr(BOL1)):
            self.assertEqual(self.vraag(b.pdok, "3581WS 2", ("locatieserver", antwoord))["status"], "niet_gevonden")

    def test_geen_bruikbaar_antwoord(self):
        for antwoord in (reactie("", 429), reactie("", 503), {"error": {"msg": "x", "code": 400}}, "<html>"):
            self.onbekend(self.vraag(b.pdok, "3581WS 1", ("locatieserver", antwoord)))

    def test_bag_storing_houdt_adres(self):
        for antwoord in (reactie("", 500), {"type": "FeatureCollection", "features": [], "numberReturned": 0},
                         vbo("0344010000000001")):
            r = self.vraag(b.pdok, "3581WS 1", ("locatieserver", solr(BOL1)), ("bag", antwoord))
            self.assertEqual((r["status"], r["velden"]["adres"]), ("onvolledig", "Bolstraat 1, 3581WS Utrecht"))
            self.assertNotIn("oppervlakte_m2", r["velden"])


class PdokFout(Basis):
    def test_bouwjaar_uit_sleutel_met_punt(self):
        r = self.vraag(b.pdok, "3581WS 1", ("locatieserver", solr(BOL1)), *BAG)
        self.assertEqual(r["status"], "gevonden", r)
        self.assertEqual(r["velden"]["bouwjaar"], [1923])

    def test_toevoeging_van_twee_letters(self):
        # BS, BIS, HS komen voor zonder huisletter; "10-BS" wordt nu gelezen als letter B met toevoeging S.
        bs = {k: v for k, v in BOL10A.items() if k != "huisletter"} | {"weergavenaam": "Bolstraat 10-BS, 3581WX Utrecht"}
        r = self.vraag(b.pdok, "3581WX 10-BS", ("locatieserver", solr(bs, BOL10A)), ("bag", reactie("", 500)))
        self.assertEqual(r["velden"].get("adres"), "Bolstraat 10-BS, 3581WX Utrecht", r)

    def test_zes_cijfers_is_geen_huisnummer(self):
        with self.assertRaises(b.FouteInvoer):
            b.ADRES("3581WS 123456")  # wordt nu huisnummer 12345 met toevoeging 6

    def test_meer_dan_vijftig_adressen(self):
        # rows is hoogstens 50 (wiki, par. 2); numFound zegt hoeveel er zijn. Toevoeging 55 valt buiten de eerste 50.
        alle = [{**BOL1, "huisnummertoevoeging": str(i), "weergavenaam": f"Bolstraat 1-{i}, 3581WS Utrecht"}
                for i in range(1, 61)]

        def server(p):
            q = parse_qs(urlsplit(p.url).query)
            m = re.search(r"huisnummertoevoeging:\"?(\w+)", " ".join(q["q"] + q.get("fq", [])))
            docs = [d for d in alle if not m or d["huisnummertoevoeging"] == m[1]]
            begin = int(q.get("start", ["0"])[0])
            return reactie(solr(*docs[begin:begin + 50], totaal=len(docs)))
        r = self.vraag(b.pdok, "3581WS 1-55", ("locatieserver", server), ("bag", reactie("", 500)))
        self.assertEqual(r["velden"].get("adres"), "Bolstraat 1-55, 3581WS Utrecht", r.get("ontbreekt"))

    def test_404_op_het_zoekadres_is_onbekend(self):
        # Geen treffer is volgens de wiki (5.4) HTTP 200 met numFound 0; 404 is een verdwenen adres of versie.
        self.onbekend(self.vraag(b.pdok, "3581WS 1", ("locatieserver", reactie("", 404))))


# ------------------------------------------------------------------ RDAP
# Antwoord .com: PyPI rdap 1.7.0, tests/data/rdap/domain/20c.com.input (echt Verisign-antwoord, ingekort; naam vervangen).
# Lijst van topdomeinen: vorm uit RFC 9224 par. 3-4 en tests/data/iana/bootstrap/asn.json in datzelfde pakket.

IANA = {"description": "RDAP bootstrap file for DNS top level domains", "publication": "2026-03-20T20:00:01Z",
        "version": "1.0", "services": [[["nl"], ["https://rdap.sidn.nl/"]],
                                       [["com", "net"], ["https://rdap.verisign.com/com/v1/"]]]}


def rdap(naam="EXAMPLE.COM", **anders):
    return {"rdapConformance": ["rdap_level_0"], "objectClassName": "domain", "handle": "1_DOMAIN_COM-VRSN",
            "ldhName": naam, "status": ["client transfer prohibited"],
            "events": [{"eventAction": "registration", "eventDate": "2004-06-28T18:28:14Z"},
                       {"eventAction": "expiration", "eventDate": "2027-06-28T18:28:14Z"},
                       {"eventAction": "last changed", "eventDate": "2026-02-25T03:31:37Z"},
                       {"eventAction": "last update of RDAP database", "eventDate": "2026-03-28T11:48:30Z"}],
            "entities": [{"objectClassName": "entity", "handle": "113", "roles": ["registrar"], "vcardArray": [
                "vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Voorbeeld Registrar"]]]}],
            "nameservers": [{"objectClassName": "nameserver", "ldhName": "NS1.EXAMPLE.COM"}], **anders}


class Rdap(Basis):
    def test_com_via_iana(self):
        r = self.vraag(b.rdap, "example.com", ("iana", IANA), ("verisign", rdap()))
        v = r["velden"]
        self.assertEqual((r["status"], v["geregistreerd_op"], v["verloopt_op"], v["gewijzigd_op"], v["registrar"]),
                         ("gevonden", "2004-06-28T18:28:14Z", "2027-06-28T18:28:14Z", "2026-02-25T03:31:37Z",
                          "Voorbeeld Registrar"))
        p = self.sessie.verzoeken[1]
        self.assertEqual((p.url, p.headers["Accept"]),
                         ("https://rdap.verisign.com/com/v1/domain/example.com", "application/rdap+json"))

    def test_nl(self):
        r = self.vraag(b.rdap, "voorbeeld.nl", ("sidn", rdap("voorbeeld.nl", status=["active"])))
        self.assertEqual((r["status"], self.sessie.verzoeken[0].url),
                         ("gevonden", "https://rdap.sidn.nl/domain/voorbeeld.nl"))

    def test_niet_gevonden_druk_ander_domein(self):
        fout = {"errorCode": 404, "title": "Not Found"}  # RFC 9083 par. 6
        self.assertEqual(self.vraag(b.rdap, "voorbeeld.nl", ("sidn", reactie(fout, 404)))["status"], "niet_gevonden")
        for antwoord in (reactie({}, 429), fout, rdap("ander.nl"), {}, reactie("", 401)):
            self.onbekend(self.vraag(b.rdap, "voorbeeld.nl", ("sidn", antwoord)))

    def test_onbekend_topdomein_en_www_nl(self):
        self.onbekend(self.vraag(b.rdap, "voorbeeld.example", ("iana", IANA)))
        self.onbekend(self.vraag(b.rdap, "www.voorbeeld.nl"))

    def test_kaal_antwoord_is_onvolledig(self):
        kaal = {"objectClassName": "domain", "ldhName": "voorbeeld.nl"}
        self.assertEqual(self.vraag(b.rdap, "voorbeeld.nl", ("sidn", kaal))["ontbreekt"], ["toestand"])


class RdapFout(Basis):
    def test_voorvoegsel_bij_ander_topdomein(self):
        # Het register kent geen www.example.com en geeft 404; "niet_gevonden" leest als: dit domein is niet geregistreerd.
        # Voor .nl weigert de module dit al, voor .com niet.
        r = self.vraag(b.rdap, "www.example.com", ("iana", IANA), ("verisign", reactie({"errorCode": 404}, 404)))
        self.assertTrue(r["status"] != "niet_gevonden" or "hoofddomein" in r["reden"], r)

    def test_iana_lijst_weg_is_geen_ontbrekend_domein(self):
        self.onbekend(self.vraag(b.rdap, "example.com", ("iana", reactie("", 404))))

    def test_registratiedatum_met_hoofdletter(self):
        # SIDN RDAP Manual v1.3: Creation Date = events.eventAction "Registration", Updated Date = "last changed".
        nl = rdap("voorbeeld.nl", status=["active"], events=[
            {"eventAction": "Registration", "eventDate": "1999-11-20T12:00:00Z"},
            {"eventAction": "last changed", "eventDate": "2026-01-02T03:04:05Z"}])
        r = self.vraag(b.rdap, "voorbeeld.nl", ("sidn", nl))
        self.assertEqual(r["velden"].get("geregistreerd_op"), "1999-11-20T12:00:00Z")


# ------------------------------------------------------------------ DNS
# Verzoek, velden en fout-antwoord: raw.githubusercontent.com/cloudflare/cloudflare-docs/production/src/content/docs/
# 1.1.1.1/encryption/dns-over-https/make-api-requests/dns-json.mdx

TYPEN = {"A": 1, "NS": 2, "CNAME": 5, "MX": 15, "TXT": 16, "AAAA": 28}


def dns(tabel, status=None):
    """Server die per (naam, type) antwoordt; status: {(naam, type): RCODE}."""
    def server(p):
        q = parse_qs(urlsplit(p.url).query)
        naam, soort = q["name"][0], q["type"][0]
        uit = {"Status": (status or {}).get((naam, soort), 0), "TC": False, "RD": True, "RA": True, "AD": True, "CD": False,
               "Question": [{"name": naam, "type": TYPEN[soort]}]}
        rijen = tabel.get((naam, soort))
        if rijen:
            uit["Answer"] = [{"name": naam, "type": TYPEN[t], "TTL": 300, "data": d} for t, d in rijen]
        return reactie(uit)
    return ("cloudflare", server)


ZONE = {("example.com", "A"): [("A", "192.0.2.1")], ("example.com", "MX"): [("MX", "10 mail.example.com.")],
        ("example.com", "NS"): [("NS", "ns1.example.com."), ("NS", "ns2.example.com.")],
        ("example.com", "TXT"): [("TXT", '"v=spf1 include:_spf.example.com " "-all"'), ("TXT", '"iets-anders=1"')],
        ("_dmarc.example.com", "TXT"): [("CNAME", "_dmarc.example.net."), ("TXT", '"v=DMARC1; p=reject"')]}


class Dns(Basis):
    def test_gevonden_en_verzoek(self):
        r = self.vraag(b.dns, "example.com", dns(ZONE))
        v = r["velden"]
        self.assertEqual((r["status"], v["a"], v["mx"], v["spf"], v["dmarc"]),
                         ("gevonden", ["192.0.2.1"], ["10 mail.example.com."],
                          ["v=spf1 include:_spf.example.com -all"], ["v=DMARC1; p=reject"]))
        self.assertNotIn("aaaa", v)
        p = self.sessie.verzoeken[0]
        self.assertEqual((p.url, p.headers["Accept"]),
                         ("https://cloudflare-dns.com/dns-query?name=example.com&type=A", "application/dns-json"))

    def test_bestaat_niet(self):
        self.assertEqual(self.vraag(b.dns, "example.com", dns({}, {("example.com", "A"): 3}))["status"], "niet_gevonden")

    def test_storing(self):
        for antwoord in (dns({}, {("example.com", "A"): 2}), dns({}, {("example.com", "A"): 5}),
                         ("cloudflare", reactie({"error": "Invalid"}, 400)), ("cloudflare", {"error": "x"})):
            self.onbekend(self.vraag(b.dns, "example.com", antwoord))

    def test_bestaat_zonder_records(self):
        r = self.vraag(b.dns, "example.com", dns({}))
        self.assertEqual((r["status"], r["velden"]), ("gevonden", {}))


class DnsFout(Basis):
    def test_verwijzing_naar_verdwenen_doel(self):
        # RFC 6604 par. 3: bij een CNAME-keten geldt de RCODE voor de laatste stap. Status 3 met een CNAME in Answer
        # betekent dus: de gevraagde naam bestaat wél, het doel niet.
        r = self.vraag(b.dns, "shop.example.com", dns({("shop.example.com", "A"): [("CNAME", "weg.example.net.")]},
                                                     {("shop.example.com", "A"): 3}))
        self.assertNotEqual(r["status"], "niet_gevonden", r)

    def test_storing_op_dmarc_laat_de_rest_staan(self):
        r = self.vraag(b.dns, "example.com", dns(ZONE, {("_dmarc.example.com", "TXT"): 2}))
        self.assertEqual((r["status"], r.get("velden", {}).get("mx")), ("onvolledig", ["10 mail.example.com."]), r)

    def test_404_is_onbekend(self):
        self.onbekend(self.vraag(b.dns, "example.com", ("cloudflare", reactie("", 404))))


# ------------------------------------------------------------------ ECB
# Echte CSV: raw.githubusercontent.com/scka-de/ecb-mcp/main/tests/fixtures/exr-usd.csv (kop en regels letterlijk, kolommen
# na OBS_COM weggelaten). Statuscodes: PyPI ecbdata 0.1.1, ecbdata/api.py (404 "No results found") en
# data.ecb.europa.eu/help/api/status-codes.

KOP = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,OBS_STATUS,OBS_CONF,OBS_PRE_BREAK,OBS_COM\n"


def koers(*rijen, munt="USD"):
    return KOP + "".join(f"EXR.D.{munt}.EUR.SP00.A,D,{munt},EUR,SP00,A,{dag},{w},{s},F,,\n" for dag, w, s in rijen)


USD = koers(("2026-03-25", "1.1592", "A"), ("2026-03-26", "1.1539", "A"), ("2026-03-27", "1.1517", "A"))


class Ecb(Basis):
    def test_dag_en_verzoek(self):
        r = self.vraag(b.ecb, "usd 2026-03-27", ("ecb", USD))
        self.assertEqual((r["status"], r["velden"]["per_euro"], r["velden"]["koersdatum"]),
                         ("gevonden", "1.1517", "2026-03-27"))
        self.assertNotIn("let_op", r)
        u = urlsplit(self.sessie.verzoeken[0].url)
        self.assertEqual(u.path, "/service/data/EXR/D.USD.EUR.SP00.A")
        self.assertEqual(parse_qs(u.query), {"format": ["csvdata"], "startPeriod": ["2026-03-17"], "endPeriod": ["2026-03-27"]})

    def test_laatste(self):
        r = self.vraag(b.ecb, "USD", ("ecb", koers(("2026-03-27", "1.1517", "A"))))
        self.assertIn("lastNObservations=1", self.sessie.verzoeken[0].url)
        self.assertEqual(r["velden"]["in_euro_berekend"], 0.868282)
        self.assertTrue(r["let_op"])

    def test_geen_resultaat_druk_andere_munt(self):
        for antwoord in (reactie("No results found.", 404), KOP):
            self.assertEqual(self.vraag(b.ecb, "USD 2026-03-27", ("ecb", antwoord))["status"], "niet_gevonden")
        for antwoord in (reactie("<html>", 400), reactie("", 503), koers(("2026-03-27", "0.86", "A"), munt="GBP")):
            self.onbekend(self.vraag(b.ecb, "USD 2026-03-27", ("ecb", antwoord)))

    def test_gestopte_munt_is_onvolledig(self):
        r = self.vraag(b.ecb, "HRK", ("ecb", koers(("2022-12-30", "7.5365", "A"), munt="HRK")))
        self.assertEqual(r["status"], "onvolledig")


class EcbFout(Basis):
    def test_omgerekende_waarde_houdt_genoeg_cijfers(self):
        # 1 / 18543.21 = 0.0000539281...; afronden op zes decimalen geeft 0.000054 (0,13% fout), en toch `zeker`.
        r = self.heel("koers:IDR 2026-03-27", ("ecb", koers(("2026-03-27", "18543.21", "A"), munt="IDR")))
        v = r["bronnen"][0]["velden"]["in_euro_berekend"]
        self.assertLess(abs(float(v) * 18543.21 - 1), 1e-4, r)

    def test_ontbrekende_waarneming_is_geen_koers(self):
        # SDMX CL_OBS_STATUS, code H: "Missing value; holiday or weekend". Geen echt ECB-voorbeeld met NaN gevonden.
        r = self.heel("koers:USD 2026-03-27", ("ecb", koers(("2026-03-26", "1.1539", "A"), ("2026-03-27", "NaN", "H"))))
        self.assertNotEqual(r["bronnen"][0].get("velden", {}).get("per_euro"), "NaN", r)

    def test_antwoord_zonder_koerskolommen_is_onbekend(self):
        # ECB status-codes: geen resultaat is 404, 200 betekent dat er gegevens zijn. Een lege of HTML-body met code 200
        # is dus geen antwoord "geen koers in deze periode".
        for body in ("", "<html><body>Maintenance</body></html>\n<p>x</p>\n"):
            self.onbekend(self.vraag(b.ecb, "USD 2026-03-27", ("ecb", body)))

    def test_koers_van_vandaag_nog_niet_verschenen(self):
        # Vrijdag 27 maart 2026, 09:00 UTC: de ECB publiceert rond 16:00 CET, dus er is nog geen koers. De bewering
        # "op de gevraagde dag is geen koers" klopt dan niet (en er is hier geen dag gevraagd).
        self.nu = datetime(2026, 3, 27, 9, 0, tzinfo=timezone.utc)
        r = self.vraag(b.ecb, "USD", ("ecb", koers(("2026-03-26", "1.1539", "A"))))
        self.assertFalse([x for x in r["let_op"] if x.startswith("op de gevraagde dag is geen koers")])


if __name__ == "__main__":
    unittest.main()
