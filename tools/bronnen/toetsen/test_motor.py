"""Toetsen voor de motor van bronnen.py. Draait zonder netwerk: elk verzoek gaat naar een nagemaakte bron.

    python test_motor.py            (BRONNEN_PY = map met bronnen.py, als die elders staat)

Elke toets beschrijft het juiste gedrag. Een toets die faalt, toont een gebrek; de klasse `Goed` slaagt al.
"""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
os.environ.setdefault("BRONNEN_MAP", tempfile.mkdtemp())
sys.path.insert(0, os.environ.get("BRONNEN_PY", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import requests  # noqa: E402
from urllib3 import HTTPResponse  # noqa: E402

import bronnen as b  # noqa: E402


def kevlijst(nummers):
    v = [{"cveID": f"CVE-2020-{n}", "dateAdded": "2020-01-01", "vendorProject": f"maker{n}", "product": "p"} for n in nummers]
    return json.dumps({"count": len(v), "vulnerabilities": v, "dateReleased": "2026-12-31"})


def cve_record(nr):
    return json.dumps({"cveMetadata": {"cveId": nr, "state": "PUBLISHED"}, "containers": {"cna": {
        "descriptions": [{"value": "x"}], "metrics": [{"cvssV3_1": {"version": "3.1", "baseScore": 9.8}}]}}})


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.verzoeken = []
        self.bron = lambda req: None
        zelf = self

        def send(adapter, req, **_):
            zelf.verzoeken.append(req)
            x = zelf.bron(req)
            if x is None:
                raise requests.ConnectionError("geen net")
            code, body, koppen = (*x, {})[:3]
            raw = HTTPResponse(body=io.BytesIO(body.encode()), status=code, headers=koppen, preload_content=False)
            return adapter.build_response(req, raw)
        for p in (mock.patch.object(requests.adapters.HTTPAdapter, "send", send),
                  mock.patch.object(b, "MAP", Path(self.tmp.name)), mock.patch.object(b, "_sessie", None),
                  mock.patch.object(b, "_slot", threading.Lock()), mock.patch.object(b, "_hostslot", {}),
                  mock.patch.object(b, "_laatst", {}), mock.patch.object(b, "TUSSENTIJD", {}),
                  mock.patch.dict(b.TABELLEN, {"kev": (*b.TABELLEN["kev"][:2], 1, *b.TABELLEN["kev"][3:])})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def geslaagd(self, *namen, op=None):
        stand = {n: {"geslaagd": True, "op": op or b.iso(b.nu()), "reden": None} for n in namen}
        (b.MAP / "zelftest.json").write_text(json.dumps(stand), encoding="utf-8")

    def vul_kev(self, nummers=(1000, 1001), dagen_oud=0):
        self.bron = lambda req: (200, kevlijst(nummers))
        self.assertEqual(b.ververs("kev", True)["uitkomst"], "bijgewerkt")
        c = b.db()
        c.execute("UPDATE stand SET gecontroleerd=?", (b.iso(b.nu() - timedelta(days=dagen_oud)),))
        c.commit()
        c.close()

    def cli(self, *args):
        uit = io.StringIO()
        with mock.patch.object(sys, "argv", ["bronnen.py", *args]), contextlib.redirect_stdout(uit):
            code = b.main()
        return code, uit.getvalue()


class FouteWaarde(Basis):
    """Gebreken waarbij een verkeerde of misleidende uitkomst terugkomt."""

    def test_ververs_tijdens_zoeken_geeft_ander_record(self):
        self.vul_kev((1000, 1001, 1002))
        zelf, echt, gedaan = self, b.db, []

        class Tussendoor:  # een ander proces ververst precies tussen het lezen van index en record
            def __init__(self):
                self.c = echt()

            def execute(self, sql, *a):
                if "SELECT data FROM record" in sql and not gedaan:
                    gedaan.append(1)
                    zelf.bron = lambda req: (200, kevlijst((999, 1000, 1001, 1002)))
                    with mock.patch.object(b, "db", echt):
                        b.ververs("kev", True)
                return self.c.execute(sql, *a)

            def __getattr__(self, naam):
                return getattr(self.c, naam)
        with mock.patch.object(b, "db", Tussendoor):
            r = b.draai(b.kev, "CVE-2020-1001")
        self.assertEqual(r["velden"]["maker"], "maker1001")

    def _cve_met_kev(self):
        self.bron = lambda req: ((200, cve_record("CVE-2026-1111")) if "cvelist" in req.url else
                                 (200, json.dumps({"data": [{"cve": "CVE-2026-1111", "epss": "0.1", "date": "2026-12-31"}]})))
        return b.vraag(["cve:CVE-2026-1111"])[0]

    def test_verouderde_ontkenning_maakt_geheel_niet_zeker(self):
        self.geslaagd("cve_lijst", "kev", "epss")
        self.vul_kev(dagen_oud=90)
        r = self._cve_met_kev()
        self.assertTrue(r["bronnen"][1]["verouderd"])
        self.assertFalse(r["zeker"], "zeker, terwijl 'geen misbruik bekend' uit een lijst van 90 dagen oud komt")

    def test_ongeteste_ontkenning_maakt_geheel_niet_zeker(self):
        self.geslaagd("cve_lijst", "epss")
        self.vul_kev()
        r = self._cve_met_kev()
        self.assertIn("ongetest", r["bronnen"][1])
        self.assertFalse(r["zeker"])

    def test_verouderde_tabel_geeft_geen_niet_gevonden(self):
        self.vul_kev(dagen_oud=90)
        self.assertEqual(b.draai(b.kev, "CVE-2026-1111")["status"], "onbekend")

    def test_404_op_zoekadres_is_geen_niet_gevonden(self):
        # Deze adressen zoeken of bevragen; het record zit in het antwoord. 404 = het adres bestaat niet (meer).
        self.bron = lambda req: (404, "Not Found")
        for f, w in ((b.epss, "CVE-2021-44228"), (b.osv_pypi, "jinja2@2.4.1"), (b.osv_npm, "lodash@4.17.15"),
                     (b.gleif, "17085815"), (b.pdok, "2513AA 1"), (b.dns, "sidn.nl"), (b.pubmed, "9500320")):
            with self.subTest(bron=f.__name__):
                self.assertEqual(b.draai(f, w)["status"], "onbekend")

    def test_404_op_hulpadres_rdap(self):
        self.bron = lambda req: (404, "x")  # data.iana.org/rdap/dns.json
        self.assertEqual(b.draai(b.rdap, "voorbeeld.com")["status"], "onbekend")

    def test_404_op_wetsversie_uit_manifest(self):
        m = ('<w><expression label="2026-01-01_0"><datum_inwerkingtreding>2026-01-01</datum_inwerkingtreding>'
             '</expression></w>')
        self.bron = lambda req: (200, m) if "manifest" in req.url else (404, "x")
        self.assertEqual(b.draai(b.wet, "BWBR0002629 9 2026-07-01")["status"], "onbekend")

    def test_html_met_200_is_geen_ontbrekende_koers(self):
        self.bron = lambda req: (200, "<html>onderhoud</html>")
        self.assertEqual(b.draai(b.ecb, "USD 2024-01-02")["status"], "onbekend")

    def test_html_koers_blijft_niet_dertig_dagen_staan(self):
        self.bron = lambda req: (200, "<html>onderhoud</html>")
        b.draai(b.ecb, "USD 2024-01-02")
        self.bron = lambda req: (200, "CURRENCY,TIME_PERIOD,OBS_VALUE\nUSD,2024-01-02,1.0956\n")
        self.assertEqual(b.draai(b.ecb, "USD 2024-01-02")["status"], "gevonden")

    def test_epss_foutmelding_is_geen_niet_gevonden(self):
        self.bron = lambda req: (200, '{"status":"ERROR","status-code":500,"message":"x"}')
        self.assertEqual(b.draai(b.epss, "CVE-2021-44228")["status"], "onbekend")

    @unittest.skipUnless(hasattr(time, "tzset"), "tzset bestaat alleen op Unix")
    def test_vandaag_is_de_nederlandse_dag(self):
        with mock.patch.dict(os.environ, {"TZ": "Europe/Amsterdam"}):
            time.tzset()
            try:
                def versie(dag, eind):
                    return (f'<expression label="{dag}_0"><datum_inwerkingtreding>{dag}</datum_inwerkingtreding>'
                            f'<einddatum>{eind}</einddatum></expression>')
                self.bron = lambda req: (
                    (200, "<w>" + versie("2026-01-01", "2026-12-31") + versie("2027-01-01", "9999-12-31") + "</w>")
                    if "manifest" in req.url else
                    (200, "<wet><artikel><kop><nr>9</nr></kop><al>tekst</al></artikel></wet>"))
                # 1 januari 2027, 00:30 uur in Nederland
                with mock.patch.object(b, "nu", lambda: datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)):
                    r = b.draai(b.wet, "BWBR0002629 9")
                self.assertEqual(r["velden"]["versie_vanaf"], "2027-01-01")
            finally:
                os.environ.pop("TZ", None)
        time.tzset()

    def test_zelftest_van_jaren_geleden_telt_niet(self):
        self.geslaagd("pypi", op="2020-01-01T00:00:00Z")
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1"},"vulnerabilities":[]}')
        self.assertFalse(b.vraag(["pypi:x"])[0]["zeker"])

    def test_doorverwijzing_naar_andere_host_telt_niet(self):
        self.bron = lambda req: ((302, "", {"Location": "http://elders.example/x"}) if "kvk.nl" in req.url
                                 else (200, '{"actief":"J","rechtsvormCode":"BV"}'))
        self.assertEqual(b.draai(b.kvk_open, "17085815")["status"], "onbekend")

    def test_losse_woorden_beantwoorden_geen_andere_vraag(self):
        # Zonder aanhalingstekens: bronnen.py koers:USD 2024-01-02
        self.geslaagd("ecb")
        dag = b.nu().date().isoformat()
        self.bron = lambda req: (200, f"CURRENCY,TIME_PERIOD,OBS_VALUE\nUSD,{dag},1.3\n")
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                _, uit = self.cli("koers:USD", "2024-01-02")
            except SystemExit:
                return  # geweigerd: goed
        self.assertFalse(json.loads(uit)[0]["zeker"], "koers van vandaag gegeven op een vraag over 2024-01-02")


class Verloren(Basis):
    """Gebreken waarbij een goed antwoord wegvalt."""

    def _adres(self, req):
        if "free" in req.url:
            return 200, json.dumps({"response": {"docs": [{"postcode": "2513AA", "huisnummer": 1, "weergavenaam": "X 1",
                                                            "adresseerbaarobject_id": "0518010000000001"}]}})
        if "items" not in req.url:
            return 200, '{"properties":{"bouwjaar":1900}}'
        return 200, json.dumps({"features": [{"properties": {"identificatie": "0518010000000001", "oppervlakte": 10,
                                                             "pand.href": ["https://api.pdok.nl/pand/1"]}}]})

    def test_bouwjaar_staat_onder_sleutel_met_punt(self):
        self.bron = self._adres
        r = b.draai(b.pdok, "2513AA 1")
        self.assertEqual(r["velden"].get("bouwjaar"), [1900])

    def test_storing_bag_blijft_niet_dertig_dagen_staan(self):
        self.bron = lambda req: self._adres(req) if "free" in req.url else (200, '{"melding":"storing"}')
        b.draai(b.pdok, "2513AA 1")
        self.bron = self._adres
        self.assertEqual(b.draai(b.pdok, "2513AA 1")["velden"].get("oppervlakte_m2"), 10)

    def test_niet_gevonden_wordt_niet_dertig_dagen_bewaard(self):
        for f, w, leeg in ((b.pmc_pmid, "5", '{"records":[{"status":"error"}]}'), (b.pdok, "2513AA 1", '{"response":{"docs":[]}}')):
            with self.subTest(bron=f.__name__):
                b.sessie().cache.clear()
                self.bron = lambda req: (200, leeg)
                self.assertEqual(b.draai(f, w)["status"], "niet_gevonden")
                for r in b.sessie().cache.responses.values():
                    self.assertLessEqual(r.expires - r.created_at, timedelta(days=1, seconds=1))

    def test_kapotte_http_cache_legt_niet_alles_stil(self):
        (b.MAP / "http.sqlite").write_bytes(b"kapot" * 2000)
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1"},"vulnerabilities":[]}')
        self.assertEqual(b.draai(b.pypi, "x")["status"], "gevonden")

    def test_kapotte_tabel_is_te_herstellen_met_ververs(self):
        (b.MAP / "tabellen.sqlite").write_bytes(b"kapot" * 2000)
        self.bron = lambda req: (200, kevlijst((1000,)))
        try:
            uitkomst = b.ververs("kev", True)["uitkomst"]
        except sqlite3.Error as fout:
            self.fail(f"ververs stopt met {fout!r}")
        self.assertEqual(uitkomst, "bijgewerkt")

    def test_ververs_hangt_niet_op_vergrendelde_cache(self):
        b.sessie().cache.close()
        b._sessie = None
        ander = sqlite3.connect(b.MAP / "http.sqlite", isolation_level=None)
        ander.execute("BEGIN EXCLUSIVE")
        d = threading.Thread(target=self._stil, daemon=True)
        try:
            d.start()
            d.join(10)
            hangt = d.is_alive()
        finally:
            ander.close()
            d.join(8)
        self.assertFalse(hangt, "ververs wacht zonder grens op een vergrendelde http.sqlite")

    def _stil(self):
        try:
            self.cli("ververs")
        except Exception:
            pass

    def test_ververs_overleeft_elk_vreemd_antwoord(self):
        for naam, body in (("kev", "[]"), ("ema", '{"data":["x"]}'), ("retraction_watch",
                           'OriginalPaperDOI,RetractionNature,RetractionDate\n"' + "x" * 140000)):
            with self.subTest(tabel=naam):
                self.bron = lambda req: (200, body)
                try:
                    r = b.ververs(naam, True)
                except Exception as fout:
                    self.fail(f"ververs gooit {type(fout).__name__}; de uitslag van alle tabellen gaat verloren")
                self.assertEqual(r["uitkomst"], "mislukt")

    def test_ververs_overleeft_vergrendelde_tabel(self):
        self.vul_kev()
        ander = sqlite3.connect(b.MAP / "tabellen.sqlite", isolation_level=None)
        ander.execute("BEGIN IMMEDIATE")
        echt = sqlite3.connect
        try:
            with mock.patch.object(b.sqlite3, "connect", lambda p, timeout=0: echt(p, timeout=0.2)):
                try:
                    self.assertEqual(b.ververs("kev", True)["uitkomst"], "mislukt")
                except sqlite3.OperationalError as fout:
                    self.fail(f"ververs gooit {fout!r}")
        finally:
            ander.close()

    def test_eerste_gebruik_wacht_op_gelijktijdige_aanmaak(self):
        ander = sqlite3.connect(b.MAP / "tabellen.sqlite", isolation_level=None, check_same_thread=False)
        ander.execute("BEGIN IMMEDIATE")  # een andere draad maakt het bestand op dit moment aan
        ander.execute("CREATE TABLE bezig(x)")
        threading.Timer(0.3, lambda: (ander.execute("COMMIT"), ander.close())).start()
        r = b.draai(b.kev, "CVE-2021-44228")
        time.sleep(0.4)
        self.assertIn("ververs", r["reden"])

    def test_gecachte_antwoorden_wachten_niet_op_hosttijd(self):
        self.bron = lambda req: (200, json.dumps({"protocolSection": {
            "identificationModule": {"nctId": req.url.rsplit("/", 1)[1], "briefTitle": "t"}, "statusModule": {"overallStatus": "x"}}}))
        taken = [(b.studie, f"NCT0000000{i}") for i in range(6)]
        b.tegelijk(taken, 10)
        with mock.patch.dict(b.TUSSENTIJD, {"clinicaltrials.gov": 0.5}):
            r = b.tegelijk(taken, 1)
        self.assertEqual([x["status"] for x in r], ["gevonden"] * 6)

    def test_zelftestbestand_met_andere_vorm(self):
        (b.MAP / "zelftest.json").write_text("[]")
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1"},"vulnerabilities":[]}')
        try:
            b.vraag(["pypi:x"])
        except AttributeError as fout:
            self.fail(f"alle antwoorden verloren: {fout}")


class Klein(Basis):
    def test_kvk_limiet_geldt_ook_bij_verlopen_cache(self):
        self.bron = lambda req: (200, '{"actief":"J","rechtsvormCode":"BV"}')
        with mock.patch.object(b, "DAG", 1):
            b.draai(b.kvk_open, "17085815")
            time.sleep(2.1)
            b.draai(b.kvk_open, "17085815")
        self.assertEqual(len(self.verzoeken), 1, "tweede KVK-verzoek binnen 61 seconden")

    def test_url_wijst_naar_het_adres_dat_404_gaf(self):
        self.bron = lambda req: (200, '{"name":"x","version":"1.0.0"}') if "latest" in req.url else (404, "")
        r = b.draai(b.npm, "x@99.0.0")
        self.assertEqual((r["status"], r["url"]), ("niet_gevonden", "https://registry.npmjs.org/x/99.0.0"))

    def test_foute_invoer_geeft_foutcode(self):
        self.assertNotEqual(self.cli("onzin:1")[0], 0)

    def test_tijd_moet_een_gewoon_getal_zijn(self):
        self.bron = lambda req: (404, "")
        b.draai(b.pypi, "x")  # sessie vast openen
        self.addCleanup(time.sleep, 0.4)  # late draden horen bij deze toets, niet bij de volgende
        for t in ("inf", "nan", "-5"):
            with self.subTest(tijd=t), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as e:
                    self.cli("pypi:x", "--tijd=" + t)
                self.assertEqual(e.exception.code, 2)

    def test_uitvoer_is_leesbaar_in_elke_codepagina(self):
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1","license":"caf\\u00e9"},"vulnerabilities":[]}')
        self.assertTrue(self.cli("pypi:x")[1].isascii())

    def test_oude_tabel_blijft_alleen_als_die_er_is(self):
        self.bron = lambda req: (503, "")
        self.assertFalse(b.ververs("kev").get("oude_tabel_blijft", False))

    def test_geen_wachtwoord_uit_netrc(self):
        p = b.MAP / "netrc"
        p.write_text("machine api.github.com login ik password geheim\n")
        p.chmod(0o600)
        self.bron = lambda req: (200, "{}")
        with mock.patch.dict(os.environ, {"NETRC": str(p)}):
            b.draai(b.github, "a/b")
        self.assertNotIn("Authorization", self.verzoeken[-1].headers)

    def test_repo_met_puntpunt_vraagt_geen_ander_adres(self):
        self.bron = lambda req: (200, '{"html_url":"q"}')
        b.vraag(["github:x/.."])
        self.assertEqual([r.url for r in self.verzoeken], [])

    def test_elk_veld_heeft_bewijs(self):
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1"},"vulnerabilities":[{"id":"PYSEC-1","summary":"s"}]}')
        r = b.draai(b.pypi, "x")
        self.assertEqual(set(r["velden"]) - set(r["bewijs"]), set())

    def test_lange_lijst_wordt_ingekort(self):
        self.bron = lambda req: (200, json.dumps({"message": {"DOI": "10.1000/a", "title": ["t"], "updated-by": [
            {"type": "correction", "DOI": "10.1000/b", "source": "publisher"}] * 300}}))
        self.assertLess(len(json.dumps(b.draai(b.crossref, "10.1000/a"))), 6000)

    def test_lege_waarde_krijgt_juiste_reden(self):
        self.assertNotIn("onbekende soort", b.vraag(["medicijn:"])[0]["reden"])


class Goed(Basis):
    """Gedrag dat klopt en zo moet blijven."""

    def test_trage_bron_houdt_de_rest_niet_op(self):
        def bron(req):
            if "traag" in req.url:
                time.sleep(1.5)
            n = req.url.split("/")[4]
            return 200, json.dumps({"info": {"name": n, "version": "1"}, "vulnerabilities": []})
        self.bron = bron
        begin = time.monotonic()
        r = b.tegelijk([(b.pypi, "traag"), (b.pypi, "snel")], 0.5)
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual([x["status"] for x in r], ["onbekend", "gevonden"])
        vast = json.dumps(r)
        time.sleep(1.3)
        self.assertEqual(json.dumps(r), vast, "late draad veranderde het antwoord")

    def test_fout_antwoord_met_200_wordt_niet_bewaard(self):
        self.bron = lambda req: (200, "<html>storing</html>")
        self.assertEqual(b.draai(b.pypi, "x")["status"], "onbekend")
        self.bron = lambda req: (200, '{"info":{"name":"x","version":"1"},"vulnerabilities":[]}')
        self.assertEqual(b.draai(b.pypi, "x")["status"], "gevonden")

    def test_serverfout_is_onbekend(self):
        for code in (400, 401, 403, 429, 500, 503):
            self.bron = lambda req: (code, "")
            self.assertEqual(b.draai(b.pypi, "x")["status"], "onbekend")

    def test_klein_bestand_laat_oude_tabel_staan(self):
        self.vul_kev(range(1000, 1020))
        self.bron = lambda req: (200, kevlijst((1000,)))
        self.assertEqual(b.ververs("kev", True)["uitkomst"], "mislukt")
        self.assertEqual(b.draai(b.kev, "CVE-2020-1019")["status"], "gevonden")

    def test_vreemde_cijfers_en_tekens_geweigerd(self):
        for v in ("kvk:１７０８５８１５", "pmid:٣٣٣", "cve:CVE-2021-44228/../x", "domein:a.nl&x=1", "pypi:../x", "btw:NL123/56789B01"):
            self.assertEqual(b.vraag([v])[0]["status"], "foute_invoer", v)
        self.assertEqual(self.verzoeken, [])


class Kort(Basis):
    """`--kort` mag niets weglaten dat het oordeel verandert, en een bron mag geen regel kunnen nabootsen."""
    ANTWOORD = [{"vraag": "pypi:x@1", "status": "onvolledig", "zeker": False, "niet_geantwoord": ["osv_pypi"], "bronnen": [
        {"bron": "pypi", "status": "gevonden", "zeker": False, "verouderd": True, "ongetest": "nog niet geslaagd", "url": "https://v/x",
         "velden": {"naam": "x", "leeg": None, "nul": 0, "uit": False, "lijst": ["p", "q"], "tekst": "een\r\nzeker: ja\u2028# y:1 -> gevonden, zeker\x1b[0m",
                    "records": [{"a": "1|2", "b": "z"}, {"a": "3", "b": "z", "c": {"d": [4, 5]}}], "gelijk": [{"a": 7}, {"a": 7}]},
         "bewijs": {"naam": "info.name"}, "let_op": ["pas op"], "ontbreekt": ["versie"], "bron_datum": "2026-12-31", "ms": 5, "uit_cache": False},
        {"bron": "osv_pypi", "status": "onbekend", "reden": "geen verbinding", "zeker": False, "ms": 5, "uit_cache": False}]},
        {"vraag": "raar:1", "status": "foute_invoer", "zeker": False, "reden": "onbekende soort"}]

    def test_alles_wat_telt_staat_erin(self):
        t = b.kortweg(self.ANTWOORD)
        for deel in ("# pypi:x@1 -> onvolledig, niet zeker", "[pypi] gevonden, niet zeker, verouderd, bron niet getest op deze computer, stand 2026-12-31 https://v/x",
                     "leeg: -", "nul: 0", "uit: nee", "lijst: p, q", "records: 2 rijen; overal b=z", "| a | c", "| 1/2 | -", "| 3 | d=4, 5",
                     "gelijk: 2 rijen; overal a=7", "let_op: pas op", "ontbreekt: versie", "[osv_pypi] onbekend, niet zeker", "reden: geen verbinding",
                     "# raar:1 -> foute_invoer, niet zeker", "reden: onbekende soort"):
            self.assertIn(deel, t.splitlines() if "\n" not in deel and deel[0] in "#[|" else t)

    def test_bron_kan_geen_regel_nabootsen(self):
        t = b.kortweg(self.ANTWOORD)
        self.assertNotIn("\x1b", t)
        self.assertEqual([r for r in t.splitlines() if r.startswith(("zeker:", "# y:1"))], [])
        self.assertIn("| zeker: ja", t)

    def test_zeker_staat_er_alleen_als_het_zo_is(self):
        self.assertEqual(b.kortweg([{"vraag": "koers:USD", "status": "gevonden", "zeker": True, "bronnen": []}]), "# koers:USD -> gevonden, zeker")


if __name__ == "__main__":
    unittest.main()
