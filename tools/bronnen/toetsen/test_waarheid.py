"""Herhaalbare gevallen uit de waarheidstoets. Elke test beschrijft het JUISTE gedrag.
Draaien na `ververs`: python test_waarheid.py   (netwerk: raw.githubusercontent, npm, pypi, huggingface)"""
import os, sys, unittest
sys.path.insert(0, os.environ.get("BRONNEN_PY", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import bronnen as b

ECHT = b.haal


def bron(vraag, naam):
    r = b.vraag([vraag], 30)[0]
    return r, next(x for x in r.get("bronnen", []) if x["bron"] == naam)


def osv_nep(antwoord):
    return lambda a, url, *x, **k: antwoord if "api.osv.dev" in url else ECHT(a, url, *x, **k)


class Waarheid(unittest.TestCase):
    def tearDown(self):
        b.haal = ECHT

    def test_osv_nul_lekken_voor_niet_bestaand_pakket(self):
        b.haal = osv_nep({})
        stand = b._zelftest_stand(); stand["osv_npm"] = {"geslaagd": True}
        oud, b._zelftest_stand = b._zelftest_stand, lambda: stand
        try:
            for v in ("npm:lodahs@4.17.15", "npm:react@18"):
                r, _ = bron(v, "osv_npm")
                self.assertNotEqual((r["status"], r["zeker"]), ("gevonden", True), v)
        finally:
            b._zelftest_stand = oud

    def test_osv_opgelost_in_alleen_van_eigen_pakket(self):
        b.haal = osv_nep({"vulns": [{"id": "GHSA-j7hp-h8jx-5ppr", "affected": [
            {"package": {"ecosystem": "npm", "name": "electron"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "22.3.24"}]}]},
            {"package": {"ecosystem": "PyPI", "name": "Pillow"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "10.0.1"}]}]}]}]})
        self.assertEqual(b.draai(b.osv_pypi, "pillow@9.0.0")["velden"]["lekken"][0]["opgelost_in"], ["10.0.1"])

    def test_cbg_stof_met_vastgeschreven_zout(self):
        for stof, minstens in (("metoprolol", 31), ("codeine", 20), ("metformine", 130), ("lidocaine", 90), ("bisoprolol", 58)):
            with self.subTest(stof):
                self.assertGreaterEqual(b.draai(b.cbg, stof).get("velden", {}).get("aantal", 0), minstens)

    def test_atc_groep(self):
        self.assertGreater(b.draai(b.ema, "A10BJ")["velden"]["aantal"], 1)
        self.assertEqual(b.draai(b.cbg, "A10BJ")["status"] in ("gevonden", "onvolledig"), True)

    def test_nederlandse_stofnaam_bij_ema(self):
        self.assertNotEqual(b.draai(b.ema, "insuline glargine")["status"], "niet_gevonden")

    def test_ema_inn(self):
        for inn in ("COVID-19 mRNA vaccine", "cenegermin", "brexucabtagene autoleucel"):
            with self.subTest(inn):
                self.assertNotEqual(b.draai(b.ema, inn)["status"], "niet_gevonden")

    def test_registratienummers(self):
        for nr in ("136395", "EU/1/17/1251/001", "RVG23115"):
            with self.subTest(nr):
                self.assertNotEqual(b.draai(b.cbg, nr)["status"], "niet_gevonden")

    def test_intrekking_blijft_staan_na_correctie(self):
        o = b.draai(b.intrekking_doi, "10.1242/jcs.070250")
        self.assertNotEqual(o["velden"].get("laatste_melding"), "Correction")

    def test_pmid_zonder_pmid_in_bestand(self):
        r, x = bron("pmid:39112437", "intrekking_pmid")
        self.assertNotEqual(x["status"], "niet_gevonden")

    def test_pmid_met_twee_pmids_per_doi(self):
        o = b.draai(b.intrekking_pmid, "23649173")
        self.assertNotEqual((o["status"], o["velden"].get("laatste_melding")), ("gevonden", "Correction"))

    def test_hf_plaatsdatum_ondergrens(self):
        r, o = bron("model:google-bert/bert-base-uncased", "huggingface")
        self.assertFalse(o["zeker"] and "geplaatst_op" in o["velden"] and not any("2022" in t for t in o.get("let_op", [])))

    def test_hf_ingepakte_gewichten(self):
        self.assertNotEqual(b.draai(b.huggingface, "microsoft/bitnet-b1.58-2B-4T")["velden"].get("parameters"), 849786880)

    def test_hf_hernoemd(self):
        self.assertNotEqual(b.draai(b.huggingface, "meta-llama/Meta-Llama-3.1-8B-Instruct")["status"], "onbekend")

    def test_cve_producten_afgekapt(self):
        self.assertEqual(b.draai(b.cve_lijst, "CVE-2020-1472")["status"], "onvolledig")

    def test_cve_betwist(self):
        o = b.draai(b.cve_lijst, "CVE-2018-20225")
        self.assertIn("betwist", str(o).lower())

    def test_npm_hoofdletters(self):
        self.assertEqual(b.draai(b.npm, "JSONStream@1.3.5")["status"], "gevonden")
        self.assertEqual(b.draai(b.npm, "React")["status"], "niet_gevonden")

    def test_pypi_zonder_bestanden(self):
        self.assertNotEqual(b.draai(b.pypi, "odoo")["status"], "gevonden")


if __name__ == "__main__":
    unittest.main(verbosity=1)
