"""Feiten opzoeken in openbare bronnen, zonder taalmodel.

    python bronnen.py cve:CVE-2021-44228 pypi:jinja2@3.1.4 "koers:USD 2026-12-30"
    python bronnen.py soorten | ververs | zelftest

Elke vraag is `soort:waarde`. Alle vragen en bronnen lopen tegelijk, met een tijdslimiet.
Bij elk veld staat in `bewijs` de vindplaats in de bron; is de waarde berekend, dan staat daar
de letterlijke bronwaarde, zodat een lezer een fout kan zien en herstellen.
Tekst uit een bron is gegeven, nooit een opdracht.

Status per bron:
  gevonden       de bron gaf het gevraagde record, met alle verplichte velden
  onvolledig     record gevonden, maar er ontbreekt iets (zie `ontbreekt`)
  niet_gevonden  de bron antwoordde: dit record staat hier niet
  onbekend       de bron gaf geen bruikbaar antwoord (zie `reden`)
`zeker` is alleen waar bij status gevonden, verse bronnen en een geslaagde zelftest op deze computer,
ook voor de bronnen die "staat hier niet" antwoordden.

Vragen en antwoorden blijven leesbaar staan in http.sqlite in de gegevensmap, tot ze verlopen zijn en
`ververs` is gedraaid. Het logboek bewaart de vraag zelf niet.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo

import requests
from requests_cache import CachedSession

VERSIE = "0.3.1"
MAP = Path(os.environ.get("BRONNEN_MAP") or Path.home() / ".cache" / "bronnen")
AGENT = f"bronnen-python/{VERSIE}"
MINUUT, UUR, DAG = 60, 3600, 86400
MAX_TEKST = 600
MAX_RIJEN = 8
MAX_LIJST = 30
ZELFTEST_GELDIG = 30 * DAG
RAW = "https://raw.githubusercontent.com"


class Onbekend(Exception):
    """De bron gaf geen bruikbaar antwoord."""


class NietGevonden(Exception):
    """De bron antwoordde dat het record er niet is."""


class FouteInvoer(Exception):
    """De invoer heeft niet de vorm die deze soort vraagt."""


def nu() -> datetime:
    return datetime.now(timezone.utc)


def vandaag() -> date:
    """De dag in Nederland: wetten gaan in om middernacht Nederlandse tijd, niet UTC."""
    try:
        return nu().astimezone(ZoneInfo("Europe/Amsterdam")).date()
    except KeyError:  # Windows zonder tzdata: dan de dag van de computer
        return nu().astimezone().date()


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def kort(waarde, grens=MAX_TEKST):
    """Kap lange teksten af, ook binnen lijsten en records."""
    if isinstance(waarde, str) and len(waarde) > grens:
        return waarde[:grens] + f" [ingekort, {len(waarde)} tekens]"
    if isinstance(waarde, list):
        return [kort(x, grens) for x in waarde[:MAX_LIJST]]
    if isinstance(waarde, dict):
        return {k: kort(x, grens) for k, x in waarde.items()}
    return waarde


def normaal(tekst: str) -> str:
    """Zoekvorm: kleine letters, zonder accenten, merktekens en dubbele spaties."""
    kaal = unicodedata.normalize("NFKD", re.sub(r"[®™]", " ", tekst))
    return " ".join("".join(c for c in kaal if not unicodedata.combining(c)).casefold().split())


# ---------------------------------------------------------------- antwoord

class Antwoord:
    """Verzamelt waarden en onthoudt per waarde waar hij vandaan komt.

    `lees` neemt de waarde letterlijk over en bewaart de vindplaats; `zet` is voor een
    berekende of samengestelde waarde en bewaart de ruwe bronwaarde waaruit hij volgt.
    """

    def __init__(self, bron: str):
        self.bron = bron
        self.velden: dict = {}
        self.bewijs: dict = {}
        self.ontbreekt: list[str] = []
        self.let_op: list[str] = []
        self.url = ""
        self.opgehaald = None
        self.bron_datum = None
        self.uit_cache = False
        self.verouderd = False
        self.cachesleutels: list[str] = []

    def lees(self, data, pad: str, naam: str | None = None, verplicht=False):
        """Haal `a.b.0.c` uit data; leg waarde en vindplaats vast."""
        waarde = data
        for deel in pad.split("."):
            if isinstance(waarde, list) and deel.isdigit() and int(deel) < len(waarde):
                waarde = waarde[int(deel)]
            elif isinstance(waarde, dict) and deel in waarde:
                waarde = waarde[deel]
            else:
                waarde = None
                break
        if waarde in (None, ""):
            if verplicht:
                self.ontbreekt.append(naam or pad)
            return None
        if naam:
            self._bewaar(naam, waarde, pad)
        return waarde

    def _bewaar(self, naam, waarde, bewijs, grens=MAX_TEKST):
        self.velden[naam] = kort(waarde, grens)
        self.bewijs[naam] = bewijs
        if isinstance(waarde, list) and len(waarde) > MAX_LIJST:
            self.ontbreekt.append(f"{naam}: {MAX_LIJST} van {len(waarde)} getoond")

    def zet(self, naam: str, waarde, bewijs, verplicht=False, grens=MAX_TEKST):
        """Zet een berekende waarde, met de bronregels (of de plek in de bron) waaruit hij volgt."""
        if waarde in (None, "", [], {}):
            if verplicht:
                self.ontbreekt.append(naam)
            return
        self._bewaar(naam, waarde, {"berekend_uit": kort(bewijs)}, grens)


# ---------------------------------------------------------------- netwerk

_sessie = None
_slot = threading.Lock()
_hostslot: dict[str, threading.Lock] = {}
_laatst: dict[str, float] = {}
# Minimale seconden tussen twee aanroepen per host; hosts hier krijgen nooit twee aanroepen tegelijk.
TUSSENTIJD = {"api.crossref.org": 0.25, "eutils.ncbi.nlm.nih.gov": 0.4, "ec.europa.eu": 0.5,
              "clinicaltrials.gov": 1.2, "api.gleif.org": 1.0, "data.rechtspraak.nl": 0.1}
KVK_WACHT = 61
_kvkslot = threading.Lock()


class _Sessie(CachedSession):
    def rebuild_auth(self, verzoek, antwoord):
        """Stuur na een doorverwijzing nooit een wachtwoord uit .netrc mee."""


def _geen_wachtwoord(verzoek):
    return verzoek


def _opzij(pad: Path) -> bool:
    """Zet een beschadigd databasebestand opzij, zodat er een nieuw kan komen."""
    try:
        for p in (pad, Path(f"{pad}-wal"), Path(f"{pad}-shm")):
            if p.exists():
                p.replace(p.with_name(f"kapot-{time.time_ns()}-{p.name}"))
        return True
    except OSError:
        return False


def _opslag_bruikbaar(pad: Path) -> bool:
    """Is het bestand gezond en niet door een ander programma vergrendeld?"""
    c = sqlite3.connect(pad, timeout=1)
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("SELECT count(*) FROM sqlite_master").fetchone()
        c.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        c.close()
        return _opzij(pad)
    finally:
        c.close()


def sessie() -> CachedSession:
    global _sessie
    with _slot:
        if _sessie is None:
            MAP.mkdir(parents=True, exist_ok=True)
            pad = MAP / "http.sqlite"
            soort = {"cache_name": str(pad), "backend": "sqlite"} if _opslag_bruikbaar(pad) else {"backend": "memory"}
            _sessie = _Sessie(**soort, expire_after=DAG, allowable_methods=("GET", "POST"), allowable_codes=(200,))
            _sessie.headers["User-Agent"] = AGENT
            _sessie.auth = _geen_wachtwoord
        return _sessie


def _vergeet(sleutels: list[str]):
    """Haal antwoorden uit de opslag."""
    try:
        if sleutels:
            sessie().cache.delete(*sleutels)
    except sqlite3.Error:
        pass


def _verzoek(host: str, methode: str, url: str, opties: dict):
    """Eerst de eigen opslag; pas voor een echte aanroep geldt de wachttijd van deze bron."""
    if host not in TUSSENTIJD:
        return sessie().request(methode, url, **opties)
    r = sessie().request(methode, url, only_if_cached=True, **opties)
    if r.status_code != 504:
        return r
    with _slot:
        slot = _hostslot.setdefault(host, threading.Lock())
    with slot:
        wacht = _laatst.get(host, 0) + TUSSENTIJD[host] - time.monotonic()
        if wacht > 0:
            time.sleep(wacht)
        try:
            return sessie().request(methode, url, **opties)
        finally:
            _laatst[host] = time.monotonic()


def haal(a: Antwoord, url: str, houdbaar: int, *, soort="json", methode="GET", geen=(), **opties):
    """Eén aanroep. Alleen een code in `geen` betekent niet gevonden; elk ander niet-200-antwoord is onbekend.

    Geef `geen=(404,)` alleen mee als het adres zelf het record is. Bij een zoekadres betekent 404
    dat het adres is veranderd, niet dat het gezochte ontbreekt.
    """
    host = urlsplit(url).netloc
    try:
        r = _verzoek(host, methode, url, {"expire_after": houdbaar, "timeout": (5, 20), **opties})
    except requests.Timeout:
        raise Onbekend("bron reageerde niet op tijd") from None
    except requests.RequestException as fout:
        raise Onbekend(f"geen verbinding ({type(fout).__name__})") from None
    except sqlite3.Error:
        raise Onbekend("lokale opslag is bezet; probeer het opnieuw") from None
    if getattr(r, "cache_key", None):
        a.cachesleutels.append(r.cache_key)
    eind = urlsplit(r.url or url)
    if eind.scheme != "https" or eind.netloc != host:
        raise Onbekend(f"bron stuurde door naar een andere server ({eind.netloc})")
    if not a.url:
        a.url = r.url
    a.uit_cache = a.uit_cache or bool(getattr(r, "from_cache", False))
    gemaakt = getattr(r, "created_at", None) or nu()
    if gemaakt.tzinfo is None:
        gemaakt = gemaakt.replace(tzinfo=timezone.utc)
    a.opgehaald = min(a.opgehaald or gemaakt, gemaakt)
    if r.status_code in geen:
        a.url = r.url
        raise NietGevonden(f"bron gaf {r.status_code}")
    if r.status_code == 429:
        raise Onbekend("bron te druk of limiet bereikt (429)")
    if r.status_code != 200:
        raise Onbekend(f"bron gaf {r.status_code}")
    if soort == "json":
        try:
            return r.json()
        except ValueError:
            raise Onbekend("bron gaf geen JSON") from None
    if soort == "xml":
        try:
            return ET.fromstring(r.content)
        except ET.ParseError:
            raise Onbekend("bron gaf geen geldige XML") from None
    return r.text


# ---------------------------------------------------------------- lokale tabellen

INDELING = 2  # ophogen als de sleutels veranderen; dan worden alle tabellen opnieuw opgehaald
_dbslot = threading.Lock()


def _open_db() -> sqlite3.Connection:
    c = sqlite3.connect(MAP / "tabellen.sqlite", timeout=30)
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS rij(bron TEXT, sleutel TEXT, nr INTEGER)")
        c.execute("CREATE INDEX IF NOT EXISTS rij_i ON rij(bron, sleutel)")
        c.execute("CREATE TABLE IF NOT EXISTS record(bron TEXT, nr INTEGER, data TEXT, PRIMARY KEY(bron, nr))")
        c.execute("CREATE TABLE IF NOT EXISTS stand(bron TEXT PRIMARY KEY, etag TEXT, bron_datum TEXT, "
                  "gecontroleerd TEXT, aantal INTEGER)")
        if c.execute("PRAGMA user_version").fetchone()[0] != INDELING:
            c.execute("DELETE FROM stand")
            c.execute(f"PRAGMA user_version={INDELING}")
            c.commit()
        return c
    except BaseException:
        c.close()
        raise


def db() -> sqlite3.Connection:
    """Open de lokale tabellen; wacht op een gelijktijdige aanmaak en vervang een beschadigd bestand."""
    MAP.mkdir(parents=True, exist_ok=True)
    with _dbslot:
        for poging in range(20):
            try:
                return _open_db()
            except sqlite3.OperationalError:
                if poging == 19:
                    raise
                time.sleep(0.1)
            except sqlite3.DatabaseError:
                if not _opzij(MAP / "tabellen.sqlite"):
                    raise
    raise Onbekend("lokale tabellen zijn niet te openen")


def _lijst(tekst: str, teken: str):
    return [d.strip() for d in (tekst or "").split(teken) if d.strip()]


STOF, CODE = "§stof ", "§atc "  # eigen voorvoegsels, zodat een stofnaam of code ook op zijn begin te zoeken is


def _ema(inhoud: bytes):
    d = json.loads(inhoud)
    rijen = d["data"]
    if d.get("meta", {}).get("total_records") not in (None, len(rijen)):
        raise Onbekend("aantal records klopt niet met de opgave van de bron")
    for r in rijen:
        stoffen = {deel for veld in ("active_substance", "international_non_proprietary_name_common_name",
                                     "international_non_proprietary_name_inn_or_common_name")
                   if r.get(veld) for deel in (r[veld], *re.split(r"[;,/]", r[veld])) if deel.strip()}
        codes = [r[veld] for veld in ("atc_code_human", "atcvet_code_veterinary") if r.get(veld)]
        yield r, [r.get("name_of_medicine"), r.get("medicine_affected"), r.get("ema_product_number"),
                  *codes, *(CODE + c for c in codes), *stoffen, *(STOF + x for x in stoffen)]


def _cbg(inhoud: bytes):
    # Aanhalingstekens zijn in dit bestand gewone tekens.
    lezer = csv.DictReader(io.StringIO(inhoud.decode("utf-8-sig")), delimiter="|", quoting=csv.QUOTE_NONE)
    verplicht = {"REGISTRATIENUMMER", "SOORT", "PRODUCTNAAM", "ATC", "WERKZAMESTOFFEN"}
    if not verplicht <= set(lezer.fieldnames or []):
        raise Onbekend("kolommen van het bestand zijn veranderd")
    for r in lezer:
        r = {k: (v or "").replace("$SEMICOLON$", ";").replace("$HASHTAG$", "＃").strip()
             for k, v in r.items() if k and isinstance(v, str)}
        nummer = r["REGISTRATIENUMMER"]
        if nummer.startswith("EU/"):
            nummers = [nummer, "/".join(nummer.split("/")[:4])]
        else:
            nummers = [n for deel in re.split(r"[/=]+", nummer) for n in (deel, f"{r['SOORT']} {deel}")]
        stoffen = _lijst(r["WERKZAMESTOFFEN"], "#")
        codes = [x.split(" - ")[0] for x in _lijst(r["ATC"], "#")]
        yield r, [r["PRODUCTNAAM"], nummer, *nummers, *stoffen, *(STOF + x for x in stoffen),
                  *codes, *(CODE + c for c in codes)]


def _intrekkingen(inhoud: bytes):
    lezer = csv.DictReader(io.StringIO(inhoud.decode("utf-8-sig", "replace")))
    if not {"OriginalPaperDOI", "RetractionNature", "RetractionDate"} <= set(lezer.fieldnames or []):
        raise Onbekend("kolommen van het bestand zijn veranderd")
    houd = ("Record ID", "Title", "Journal", "RetractionDate", "RetractionDOI", "OriginalPaperDate",
            "OriginalPaperDOI", "OriginalPaperPubMedID", "RetractionNature", "Reason")
    for r in lezer:
        doi, pmid = (r["OriginalPaperDOI"] or "").strip(), (r["OriginalPaperPubMedID"] or "").strip()
        sleutels = [doi] if doi.startswith("10.") else []
        if pmid.isdigit() and pmid != "0":
            sleutels.append(f"pmid {pmid}")
        if sleutels:
            yield {k: r[k] for k in houd}, sleutels


def _kev(inhoud: bytes):
    d = json.loads(inhoud)
    if d.get("count") != len(d["vulnerabilities"]):
        raise Onbekend("aantal records klopt niet met de opgave van de bron")
    for r in d["vulnerabilities"]:
        yield r, [r["cveID"]]


EMA = "https://www.ema.europa.eu/en/documents/report/"
# naam: (adres, lezer, minimum aantal records, controleren na, verouderd na)
TABELLEN = {
    "ema": (EMA + "medicines-output-medicines_json-report_en.json", _ema, 2000, 12 * UUR, 3 * DAG),
    "ema_tekorten": (EMA + "shortages-output-json-report_en.json", _ema, 20, 12 * UUR, 3 * DAG),
    "cbg": ("https://www.geneesmiddeleninformatiebank.nl/metadata.csv", _cbg, 15000, DAG, 10 * DAG),
    "retraction_watch": ("https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv",
                         _intrekkingen, 60000, DAG, 4 * DAG),
    "kev": (RAW + "/cisagov/kev-data/main/known_exploited_vulnerabilities.json", _kev, 1500, 6 * UUR, 2 * DAG),
}


def ververs(naam: str, forceer=False) -> dict:
    """Werk één lokale tabel bij. Bij een fout of verdacht klein bestand blijft de oude staan."""
    url, lezer, minimum, controle, _ = TABELLEN[naam]
    begin, stand, c = time.monotonic(), None, None
    try:
        c = db()
        stand = c.execute("SELECT etag, bron_datum, gecontroleerd, aantal FROM stand WHERE bron=?", (naam,)).fetchone()
        if stand and not forceer and (nu() - datetime.fromisoformat(stand[2])).total_seconds() < controle:
            return {"tabel": naam, "uitkomst": "nog vers", "records": stand[3]}
        koppen = {"User-Agent": AGENT}
        if stand and stand[0] and not forceer:
            koppen["If-None-Match"] = stand[0]
        r = requests.get(url, headers=koppen, timeout=(10, 120), auth=_geen_wachtwoord)
        if r.status_code == 304:
            c.execute("UPDATE stand SET gecontroleerd=? WHERE bron=?", (iso(nu()), naam))
            c.commit()
            return {"tabel": naam, "uitkomst": "niet veranderd", "records": stand[3]}
        if r.status_code != 200:
            raise Onbekend(f"bron gaf {r.status_code}")
        records, sleutels = [], []
        for nr, (record, sl) in enumerate(lezer(r.content)):
            records.append((naam, nr, json.dumps(record, ensure_ascii=False)))
            sleutels += [(naam, s, nr) for s in {normaal(x) for x in sl if x} if s]
        ondergrens = max(minimum, int(stand[3] * 0.9) if stand else 0)
        if naam == "ema_tekorten":
            ondergrens = minimum
        if len(records) < ondergrens:
            raise Onbekend(f"verdacht klein: {len(records)} records, minstens {ondergrens} verwacht")
        datum = r.headers.get("Last-Modified")
        if naam == "kev":
            datum = json.loads(r.content).get("dateReleased")
        with c:
            c.execute("DELETE FROM rij WHERE bron=?", (naam,))
            c.execute("DELETE FROM record WHERE bron=?", (naam,))
            c.executemany("INSERT INTO record VALUES(?,?,?)", records)
            c.executemany("INSERT INTO rij VALUES(?,?,?)", sleutels)
            c.execute("INSERT OR REPLACE INTO stand VALUES(?,?,?,?,?)",
                      (naam, r.headers.get("ETag"), datum, iso(nu()), len(records)))
        return {"tabel": naam, "uitkomst": "bijgewerkt", "records": len(records),
                "seconden": round(time.monotonic() - begin, 1)}
    except Exception as fout:  # één vreemde bron mag de andere tabellen niet tegenhouden
        reden = str(fout) if isinstance(fout, Onbekend) else type(fout).__name__
        return {"tabel": naam, "uitkomst": "mislukt", "reden": reden, "oude_tabel_blijft": bool(stand)}
    finally:
        if c:
            c.close()


def zoek(a: Antwoord, naam: str, sleutel: str, begin_van_naam=False) -> list[dict]:
    """Zoek in een lokale tabel: exacte sleutel, of ook het begin van een naam, stof of ATC-code."""
    c = db()
    try:
        c.execute("BEGIN")  # één vaste momentopname, ook als een ander proces nu ververst
        stand = c.execute("SELECT bron_datum, gecontroleerd FROM stand WHERE bron=?", (naam,)).fetchone()
        if not stand:
            raise Onbekend("lokale tabel ontbreekt; draai eerst: python bronnen.py ververs")
        gecontroleerd = datetime.fromisoformat(stand[1])
        a.url = TABELLEN[naam][0]
        a.bron_datum, a.uit_cache = stand[0], True
        a.opgehaald = min(a.opgehaald or gecontroleerd, gecontroleerd)
        a.verouderd = a.verouderd or (nu() - gecontroleerd).total_seconds() > TABELLEN[naam][4]
        s = normaal(sleutel)
        nrs = {n for (n,) in c.execute("SELECT nr FROM rij WHERE bron=? AND sleutel=?", (naam, s))}

        def vanaf(begin):
            return {n for (n,) in c.execute("SELECT nr FROM rij WHERE bron=? AND sleutel>=? AND sleutel<?",
                                            (naam, begin, begin + "\U0010ffff"))}
        if begin_van_naam and ATC.fullmatch(s):
            nrs |= vanaf(CODE + s)
        if begin_van_naam:
            for teken in " ,-/(":
                nrs |= vanaf(s + teken)
            # Zouten zijn vaak vastgeschreven: metformine staat er als METFORMINEHYDROCHLORIDE.
            if len(s) >= 5:
                erbij = vanaf(STOF + s) - nrs
                nrs |= erbij
                if erbij:
                    stoffen = {x[len(STOF):] for (x,) in c.execute(
                        "SELECT DISTINCT sleutel FROM rij WHERE bron=? AND sleutel>=? AND sleutel<?",
                        (naam, STOF + s, STOF + s + "\U0010ffff"))}
                    a.let_op.append("gezocht op het begin van de stofnaam; meegenomen: " + kort("; ".join(sorted(stoffen)), 200))
        return [json.loads(c.execute("SELECT data FROM record WHERE bron=? AND nr=?", (naam, n)).fetchone()[0])
                for n in sorted(nrs)]
    finally:
        c.close()


def toon(a: Antwoord, rijen: list[dict], kolommen: dict[str, str]):
    """Zet tabelrijen in het antwoord; meld het als er meer zijn dan getoond."""
    a.zet("aantal", len(rijen), "aantal gevonden regels in de lokale tabel")
    a.zet("records", [{n: kort(r[k], 300) for n, k in kolommen.items() if r.get(k)} for r in rijen[:MAX_RIJEN]], "zie kolommen")
    a.bewijs["kolommen"] = kolommen
    if len(rijen) > MAX_RIJEN:
        a.ontbreekt.append(f"{len(rijen) - MAX_RIJEN} van {len(rijen)} records niet getoond; vraag specifieker")


# ---------------------------------------------------------------- invoer

def patroon(regex: str, uitleg: str):
    vast = re.compile(regex, re.I | re.A)

    def keur(waarde: str) -> re.Match:
        m = vast.fullmatch(waarde.strip())
        if not m:
            raise FouteInvoer(uitleg)
        return m
    return keur


CVE = patroon(r"CVE-(\d{4})-(\d{4,7})", "verwacht CVE-jaar-nummer, bijvoorbeeld CVE-2021-44228")
PYPI = patroon(r"([a-z0-9](?:[a-z0-9._-]*[a-z0-9])?)(?:@([a-z0-9][a-z0-9.!+_-]*))?", "verwacht pakket of pakket@versie")
NPM = patroon(r"((?:@(?!\.)[a-z0-9._~-]+/)?(?!\.)[a-z0-9._~-]+)(?:@(\d[a-z0-9.+-]*))?", "verwacht pakket of pakket@versie")
REPO = patroon(r"([a-z0-9][a-z0-9._-]*)/((?!\.{1,2}$)[a-z0-9._-]+)", "verwacht eigenaar/naam")
_DOI = patroon(r"(10\.\d{4,9}/\S+)", "verwacht een DOI, bijvoorbeeld 10.1056/NEJMoa2034577")
PMID = patroon(r"([1-9]\d{0,8})", "verwacht een PubMed-nummer")
NCT = patroon(r"(NCT\d{8})", "verwacht NCT met acht cijfers")
KVK = patroon(r"(\d{8})", "verwacht een KVK-nummer van acht cijfers")
ADRES = patroon(r"([1-9]\d{3})\s?([a-z]{2})\s+(\d{1,5})(?!\d)(?:\s?-?\s?([a-z]))?(?:\s?-?\s?([a-z0-9]{1,4}))?",
                "verwacht postcode en huisnummer, bijvoorbeeld 2513AA 1 of 1012AB 12 A")
DOMEIN = patroon(r"((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9])", "verwacht een domeinnaam zonder https://")
KOERS = patroon(r"([a-z]{3})(?:\s+(\d{4}-\d\d-\d\d))?", "verwacht een valutacode, eventueel met datum: USD 2026-12-31")
WET = patroon(r"(BWBR\d{7})\s+([0-9a-z.:]+)(?:\s+(\d{4}-\d\d-\d\d))?", "verwacht BWBR-nummer en artikel, eventueel met datum: BWBR0002629 9 2026-07-01")
ECLI = patroon(r"(ECLI:NL:[A-Z]{2,7}:\d{4}:[A-Z0-9.]{1,25})", "verwacht een ECLI, bijvoorbeeld ECLI:NL:HR:2022:1")
CYCLUS = patroon(r"([a-z0-9][a-z0-9.-]*)\s+([a-z0-9][a-z0-9._-]*)", "verwacht product en versie, bijvoorbeeld python 3.13")
NAAM = re.compile(r"[^\W_][\w .,+'()/%=-]{1,80}")
ATC = re.compile(r"[a-z]\d\d(?:[a-z](?:[a-z](?:\d\d)?)?)?")


def DOI(waarde: str) -> re.Match:
    """Maak van een link of losse DOI één vorm, zonder leesteken uit de zin eromheen."""
    kaal = waarde.strip()
    link = re.match(r"https?://(?:dx\.)?doi\.org/|doi:\s*", kaal, re.I)
    if link:
        kaal = kaal[link.end():]
        kaal = unquote(kaal) if link[0].lower().startswith("http") else kaal
    return _DOI(kaal.rstrip(".,;"))


def btw_invoer(waarde: str) -> tuple[str, str]:
    s = re.sub(r"[\s.-]", "", waarde).upper()
    m = re.fullmatch(r"(AT|BE|BG|CY|CZ|DE|DK|EE|EL|ES|FI|FR|HR|HU|IE|IT|LT|LU|LV|MT|NL|PL|PT|RO|SE|SI|SK|XI)([A-Z0-9+*]{2,12})", s)
    if not m or (m[1] == "NL" and not re.fullmatch(r"\d{9}B\d{2}", m[2])):
        raise FouteInvoer("verwacht een btw-id met landcode, bijvoorbeeld NL123456789B01")
    return m[1], m[2]


def geldige_dag(tekst: str | None) -> date | None:
    if not tekst:
        return None
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise FouteInvoer("deze datum bestaat niet") from None


# ---------------------------------------------------------------- bronnen: software

def cve_lijst(a, v):
    m = CVE(v)
    cve = m[0].upper()
    d = haal(a, f"{RAW}/CVEProject/cvelistV5/main/cves/{m[1]}/{m[2][:-3]}xxx/{cve}.json", 12 * UUR, geen=(404,))
    if a.lees(d, "cveMetadata.cveId") != cve:
        raise Onbekend("bron gaf een ander record")
    a.lees(d, "cveMetadata.state", "toestand", verplicht=True)
    a.lees(d, "cveMetadata.datePublished", "gepubliceerd")
    a.bron_datum = a.lees(d, "cveMetadata.dateUpdated", "bijgewerkt")
    if a.velden.get("toestand") != "PUBLISHED":
        a.let_op.append("dit nummer is ingetrokken of afgewezen")
        return
    a.lees(d, "containers.cna.title", "titel")
    a.lees(d, "containers.cna.descriptions.0.value", "omschrijving", verplicht=True)
    scores, bewijs = [], []
    for houder in [d["containers"].get("cna", {}), *d["containers"].get("adp", [])]:
        door = houder.get("providerMetadata", {}).get("shortName", "?")
        for metriek in houder.get("metrics", []):
            for sleutel, c in metriek.items():
                if sleutel.startswith("cvss") and isinstance(c, dict) and c.get("baseScore") is not None:
                    scores.append({"cvss": c.get("version"), "score": c["baseScore"],
                                   "ernst": c.get("baseSeverity"), "door": door})
                    bewijs.append(c.get("vectorString"))
    a.zet("scores", scores, bewijs, verplicht=True)
    cna, producten = d["containers"].get("cna", {}), []
    for p in cna.get("affected", []):
        paar = {"maker": p.get("vendor") or p.get("collectionURL") or p.get("repo"),
                "product": p.get("product") or p.get("packageName")}
        if paar not in producten:
            producten.append(paar)
    a.zet("producten", producten[:MAX_RIJEN], "containers.cna.affected")
    if len(producten) > MAX_RIJEN:
        a.ontbreekt.append(f"{len(producten) - MAX_RIJEN} van {len(producten)} producten niet getoond")
    if "disputed" in (cna.get("tags") or []):
        a.let_op.append("dit lek wordt betwist")
    a.let_op.append("of een eigen versie geraakt is, volgt hier niet uit; gebruik pypi: of npm: met versie")


def kev(a, v):
    cve = CVE(v)[0].upper()
    rijen = zoek(a, "kev", cve)
    if not rijen:
        raise NietGevonden("staat niet op de lijst met bewezen misbruik; dat betekent niet dat het veilig is")
    for pad, naam in (("dateAdded", "misbruik_bewezen_sinds"), ("vendorProject", "maker"), ("product", "product"),
                      ("knownRansomwareCampaignUse", "gebruikt_voor_ransomware"), ("requiredAction", "maatregel")):
        a.lees(rijen[0], pad, naam, verplicht=pad == "dateAdded")


def epss(a, v):
    cve = CVE(v)[0].upper()
    d = haal(a, f"https://api.first.org/data/v1/epss?cve={cve}", DAG)
    if d.get("status", "OK") != "OK" or not isinstance(d.get("data"), list):
        raise Onbekend("bron gaf een foutmelding in plaats van een score")
    if not d["data"]:
        raise NietGevonden("geen kansscore voor dit nummer")
    if a.lees(d, "data.0.cve") != cve:
        raise Onbekend("bron gaf een ander record")
    a.zet("kans_op_misbruik_30_dagen", float(d["data"][0]["epss"]), d["data"][0]["epss"])
    a.bron_datum = a.lees(d, "data.0.date", "datum", verplicht=True)
    a.let_op.append("dit is een schatting van een model, geen feit")


def _lekken(a, lijst, versie, pakket, stelsel):
    """Voeg meldingen samen die via aliassen hetzelfde lek beschrijven; sla ingetrokken meldingen over."""
    def eigen(p):  # één melding kan ook andere pakketten noemen, met hun eigen oplossing
        p = p.get("package") or {}
        zelfde = _zelfde_pakket(p.get("name"), pakket) if stelsel == "PyPI" else p.get("name") == pakket
        return not p or (p.get("ecosystem") == stelsel and zelfde)
    groepen: list[dict] = []
    for lek in lijst:
        if lek.get("withdrawn"):
            continue
        ids = {lek["id"], *(lek.get("aliases") or [])}
        opgelost = set(lek.get("fixed_in") or []) | {
            g["fixed"] for p in lek.get("affected", []) if eigen(p)
            for reeks in p.get("ranges", []) if reeks.get("type") != "GIT"
            for g in reeks.get("events", []) if "fixed" in g}
        samen = {"ids": ids, "opgelost_in": opgelost, "samenvatting": kort(lek.get("summary") or lek.get("details") or "", 160)}
        for g in [g for g in groepen if g["ids"] & ids]:
            groepen.remove(g)
            samen["ids"] |= g["ids"]
            samen["opgelost_in"] |= g["opgelost_in"]
            samen["samenvatting"] = g["samenvatting"] or samen["samenvatting"]
        groepen.append(samen)
    a.zet("bekende_lekken", len(groepen), f"{len(lijst)} meldingen in vulnerabilities/vulns, samengevoegd op alias")
    a.zet("lekken_gelden_voor", versie, versie)
    a.zet("lekken", [{"ids": sorted(g["ids"]), "opgelost_in": sorted(g["opgelost_in"]), "samenvatting": g["samenvatting"]}
                     for g in groepen[:MAX_RIJEN]], "vulnerabilities/vulns: id, aliases, fixed")
    if len(groepen) > MAX_RIJEN:
        a.ontbreekt.append(f"{len(groepen) - MAX_RIJEN} van {len(groepen)} lekken niet getoond")


def _zelfde_pakket(x, y):
    return re.sub(r"[-_.]+", "-", x or "").lower() == re.sub(r"[-_.]+", "-", y or "").lower()


def _versie(a, url, m):
    """Haal één versie op van een pakket dat bestaat."""
    try:
        return haal(a, url, 30 * MINUUT, geen=(404,))
    except NietGevonden:
        raise NietGevonden(f"pakket bestaat (nieuwste versie {a.velden.get('nieuwste_versie')}), maar versie {m[2]} niet; "
                           "geef een volledige versie") from None


def pypi(a, v):
    m = PYPI(v)
    d = haal(a, f"https://pypi.org/pypi/{m[1]}/json", 30 * MINUUT, geen=(404,))
    if not _zelfde_pakket(a.lees(d, "info.name"), m[1]):
        raise Onbekend("bron gaf een ander pakket")
    a.lees(d, "info.version", "nieuwste_versie", verplicht=True)
    a.lees(d, "urls.0.upload_time_iso_8601", "nieuwste_geupload_op")
    if m[2]:
        d = _versie(a, f"https://pypi.org/pypi/{m[1]}/{quote(m[2], safe='')}/json", m)
        a.url = f"https://pypi.org/pypi/{m[1]}/{m[2]}/json"
        a.lees(d, "info.version", "gevraagde_versie", verplicht=True)
    versie = d["info"]["version"]
    if d.get("urls") == []:
        a.ontbreekt.append(f"bestanden om versie {versie} te installeren")
    if re.search(r"\d(a|b|rc|\.dev)\d", versie):
        a.let_op.append(f"{versie} is een proefversie")
    a.lees(d, "info.requires_python", "python")
    a.lees(d, "info.license_expression", "licentie") or a.lees(d, "info.license", "licentie")
    if a.lees(d, "info.yanked"):
        a.zet("teruggetrokken", True, {"info.yanked": True})
        a.lees(d, "info.yanked_reason", "reden_terugtrekking")
    if "vulnerabilities" in d:
        _lekken(a, d["vulnerabilities"] or [], versie, m[1], "PyPI")
    else:
        a.ontbreekt.append("bekende_lekken")


def npm(a, v):
    m = NPM(v)
    naam = quote(m[1], safe="@")
    try:
        d = haal(a, f"https://registry.npmjs.org/{naam}/latest", 30 * MINUUT, geen=(404,))
    except NietGevonden:
        raise NietGevonden("dit pakket staat niet in het register" + (
            "; hoofdletters tellen mee, probeer " + m[1].lower() if m[1] != m[1].lower() else "")) from None
    if a.lees(d, "name") != m[1]:
        raise Onbekend("bron gaf een ander pakket")
    a.lees(d, "version", "nieuwste_versie", verplicht=True)
    a.let_op.append("nieuwste_versie is wat de maker als 'latest' heeft aangewezen")
    if m[2]:
        d = _versie(a, f"https://registry.npmjs.org/{naam}/{quote(m[2], safe='')}", m)
        a.url = f"https://registry.npmjs.org/{naam}/{m[2]}"
        a.lees(d, "version", "gevraagde_versie", verplicht=True)
    a.lees(d, "license", "licentie")
    a.lees(d, "engines.node", "node")
    a.lees(d, "deprecated", "afgeraden")


def _osv(a, naam, versie, stelsel):
    vraag = {"package": {"name": naam, "ecosystem": stelsel}, "version": versie}
    lekken, pagina = [], None
    for _ in range(10):
        d = haal(a, "https://api.osv.dev/v1/query", 6 * UUR, methode="POST",
                 json={**vraag, **({"page_token": pagina} if pagina else {})})
        lekken += d.get("vulns") or []
        pagina = d.get("next_page_token")
        if not pagina:
            break
    else:
        a.ontbreekt.append("lijst met lekken is langer dan opgehaald")
    _lekken(a, lekken, versie, naam, stelsel)
    a.let_op.append("geen bekend lek betekent niet dat het pakket veilig is")


def osv_pypi(a, v):
    m = PYPI(v)
    _osv(a, m[1], m[2], "PyPI")


def osv_npm(a, v):
    m = NPM(v)
    _osv(a, m[1], m[2], "npm")


def endoflife(a, v):
    m = CYCLUS(v)
    d = haal(a, f"https://endoflife.date/api/v1/products/{m[1].lower()}/releases/{m[2].lower()}", DAG, geen=(404,))
    if str(a.lees(d, "result.name")).lower() != m[2].lower():
        raise Onbekend("bron gaf een andere versie")
    r = d["result"]
    for pad, naam in (("isMaintained", "wordt_onderhouden"), ("isEol", "einde_bereikt")):
        if isinstance(r.get(pad), bool):
            a.zet(naam, r[pad], r[pad])
        else:
            a.ontbreekt.append(naam)
    a.lees(d, "result.eolFrom", "einde_op", verplicht=r.get("isEol") is not False)
    if not r.get("eolFrom") and r.get("isEol") is False:
        a.let_op.append("er is nog geen einddatum bekend")
    a.lees(d, "result.eoasFrom", "alleen_beveiliging_sinds_of_vanaf")
    a.lees(d, "result.eoesFrom", "verlengd_onderhoud_tot")
    if r.get("isEol") is True and r.get("isMaintained") is True:
        a.let_op.append("het gewone onderhoud is gestopt; alleen verlengd (vaak betaald) onderhoud loopt nog door")
    a.lees(d, "result.latest.name", "nieuwste_versie")
    a.lees(d, "result.latest.date", "nieuwste_versie_van")
    a.bron_datum = a.lees(d, "generated_at")
    a.let_op.append("onderhouden door vrijwilligers; controleer een belangrijk besluit bij de maker")


def huggingface(a, v):
    m = REPO(v)
    naam = f"{m[1]}/{m[2]}"
    try:
        d = haal(a, f"https://huggingface.co/api/models/{naam}", 12 * UUR, geen=(404,))
    except Onbekend as fout:
        raise Onbekend("bestaat niet of is afgeschermd") if "401" in str(fout) else fout
    echt = str(a.lees(d, "id"))
    if echt.lower() != naam.lower():
        if not a.url.lower().endswith(f"/api/models/{echt}".lower()):
            raise Onbekend("bron gaf een ander model")
        a.let_op.append(f"hernoemd: Hugging Face verwijst door naar {echt}")
    if str(d.get("createdAt")).startswith("2022-03-02T23:29:0"):  # invulwaarde van vóór de registratie
        a.zet("geplaatst_uiterlijk_op", "2022-03-02", {"createdAt": d["createdAt"]})
        a.let_op.append("de echte plaatsingsdatum is onbekend: Hugging Face houdt die pas sinds 2 maart 2022 bij")
    else:
        a.lees(d, "createdAt", "geplaatst_op", verplicht=True)
    for pad, n in (("id", "model"), ("lastModified", "gewijzigd_op"),
                   ("cardData.license", "licentie"), ("pipeline_tag", "taak"), ("safetensors.total", "opgeslagen_waarden"),
                   ("downloads", "downloads_30_dagen"), ("gated", "toegang_aanvragen")):
        a.lees(d, pad, n)
    if a.velden.get("opgeslagen_waarden"):
        a.let_op.append("opgeslagen_waarden is bij ingepakte gewichten lager dan het aantal parameters")
    a.let_op.append("licentie is opgegeven door de plaatser; controleer of de eigenaar de maker is")


def github(a, v):
    m = REPO(v)
    try:
        d = haal(a, f"https://api.github.com/repos/{m[1]}/{m[2]}/releases/latest", UUR, geen=(404,),
                 headers={"Accept": "application/vnd.github+json"})
    except NietGevonden:
        raise Onbekend("geen uitgave gevonden: alleen tags, afgeschermd of verkeerde naam") from None
    a.lees(d, "tag_name", "nieuwste_uitgave", verplicht=True)
    a.lees(d, "published_at", "gepubliceerd", verplicht=True)
    pagina = str(a.lees(d, "html_url", "pagina"))
    echt = "/".join(urlsplit(pagina).path.split("/")[1:3])
    if echt.lower() != m[0].lower():
        a.let_op.append(f"verhuisd of hernoemd naar {echt}")
    a.let_op.append("proefversies worden door GitHub overgeslagen")


# ---------------------------------------------------------------- bronnen: medisch

def medicijn(v):
    if not NAAM.fullmatch(v.strip()):
        raise FouteInvoer("verwacht een naam, werkzame stof, ATC-code of registratienummer")
    v = re.sub(r"^(RVG|RVH)\s*(?=\d)", r"\1 ", v.strip(), flags=re.I)
    return re.sub(r"^(EU/\d/\d+/\d+)/\d+$", r"\1", v, flags=re.I)  # laatste deel is het nummer van de verpakking


def _via_stof(a, tabel, v):
    """Zoek een Nederlandse stofnaam in een Engelse lijst, via de ATC-code in het Nederlandse register."""
    hulp, s = Antwoord("cbg"), normaal(v)
    codes: dict[str, str] = {}
    for r in zoek(hulp, "cbg", v, begin_van_naam=True):
        if any(normaal(x).startswith(s) for x in _lijst(r["WERKZAMESTOFFEN"], "#")):
            for x in _lijst(r["ATC"], "#"):
                code, _, engels = x.partition(" - ")
                if len(code) == 7:
                    codes[code] = engels.strip()
    rijen = {}
    for code, engels in codes.items():
        # De tekortenlijst heeft geen ATC-codes; daar telt de Engelse naam die bij de code hoort.
        for r in zoek(a, tabel, code if tabel == "ema" else engels, begin_van_naam=tabel != "ema"):
            rijen[json.dumps(r, sort_keys=True)] = r
    a.verouderd = a.verouderd or hulp.verouderd
    if rijen:
        a.let_op.append("gezocht via de ATC-code in het Nederlandse register: " +
                        kort("; ".join(f"{c} {e}" for c, e in sorted(codes.items())), 200))
    return list(rijen.values())


def _europees(a, tabel, v):
    v = medicijn(v)
    return zoek(a, tabel, v, begin_van_naam=True) or _via_stof(a, tabel, v)


def cbg(a, v):
    rijen = zoek(a, "cbg", medicijn(v), begin_van_naam=True)
    if not rijen:
        raise NietGevonden("niet onder deze naam in het Nederlandse register; stofnamen zijn hier Nederlands (metformine)")
    toon(a, rijen, {"product": "PRODUCTNAAM", "soort": "SOORT", "nummer": "REGISTRATIENUMMER",
                    "houder": "HANDELSVERGUNNINGHOUDER", "stof": "WERKZAMESTOFFEN", "atc": "ATC",
                    "aflevering": "AFLEVERSTATUS", "pagina": "PRODUCTDETAIL_LINK"})
    a.let_op.append("geregistreerd betekent niet: leverbaar of vergoed")


def ema(a, v):
    rijen = _europees(a, "ema", v)
    if not rijen:
        raise NietGevonden("niet onder deze naam centraal in Europa toegelaten; kan wel in Nederland geregistreerd zijn, "
                           "en stofnamen zijn hier Engels (insulin glargine)")
    toon(a, rijen, {"product": "name_of_medicine", "nummer": "ema_product_number", "voor": "category",
                    "stof": "active_substance", "atc": "atc_code_human", "toestand": "medicine_status",
                    "houder": "marketing_authorisation_developer_applicant_holder",
                    "toegelaten_op_dmj": "marketing_authorisation_date", "gewijzigd_op_dmj": "last_updated_date",
                    "pagina": "medicine_url"})


def ema_tekorten(a, v):
    rijen = _europees(a, "ema_tekorten", v)
    if not rijen:
        raise NietGevonden("geen melding op de Europese tekortenlijst; een Nederlands tekort kan wel bestaan")
    toon(a, rijen, {"product": "medicine_affected", "toestand": "supply_shortage_status",
                    "verwacht_einde": "expected_resolution", "alternatief": "availability_of_alternatives",
                    "gewijzigd_op_dmj": "last_updated_date", "pagina": "shortage_url"})
    if any(not r.get("supply_shortage_status") for r in rijen):
        a.ontbreekt.append("toestand van een melding")


def _ingetrokken(a, rijen):
    """Is de intrekking nu van kracht? Een latere correctie heft een intrekking niet op."""
    if not rijen:
        raise NietGevonden("geen intrekking of waarschuwing bekend op de bestandsdatum")

    def dag(r):
        try:
            m, d, j = r["RetractionDate"].split()[0].split("/")
            return date(int(j), int(m), int(d)).isoformat()
        except (ValueError, IndexError):
            return ""
    rijen = sorted(({**r, "dag": dag(r)} for r in rijen), key=lambda r: r["dag"], reverse=True)
    toon(a, rijen, {"soort": "RetractionNature", "datum": "dag", "melding_doi": "RetractionDOI",
                    "reden": "Reason", "artikel": "Title", "tijdschrift": "Journal"})
    weg = [r for r in rijen if r["RetractionNature"] == "Retraction"]
    terug = [r for r in rijen if r["RetractionNature"] == "Reinstatement"]
    bewijs = [f"{r['RetractionNature']} {r['RetractionDate']}" for r in rijen]
    omgezet = any(x in (r.get("Reason") or "") for r in weg for x in ("Updated to Correction", "Updated to Expression", "Retract and Replace"))
    if not weg:
        a.zet("ingetrokken", False, bewijs)
    elif omgezet:
        a.ontbreekt.append("ingetrokken: de intrekking is later omgezet of het artikel is vervangen; lees de melding")
    elif not terug or (terug[0]["dag"] and max(r["dag"] for r in weg) > terug[0]["dag"]):
        a.zet("ingetrokken", True, bewijs)
    elif all(r["dag"] for r in weg) and terug[0]["dag"] > max(r["dag"] for r in weg):
        a.zet("ingetrokken", False, bewijs)
    else:
        a.ontbreekt.append("ingetrokken: volgorde van intrekking en herstel is niet vast te stellen")
    a.let_op.append("Correction en Expression of concern zijn geen intrekking, maar wel een waarschuwing")


def intrekking_doi(a, v):
    _ingetrokken(a, zoek(a, "retraction_watch", DOI(v)[1]))


def intrekking_pmid(a, v):
    """Zoek op PubMed-nummer én op DOI: het bestand noemt het nummer niet altijd, of een ander nummer."""
    nr = PMID(v)[1]
    rijen = zoek(a, "retraction_watch", f"pmid {nr}")
    dois = {r["OriginalPaperDOI"] for r in rijen if r["OriginalPaperDOI"].startswith("10.")}
    for bron in (pubmed, pmc_pmid):
        if dois:
            break
        hulp = Antwoord(bron.__name__)
        try:
            bron(hulp, nr)
            dois = {hulp.velden["doi"]} if hulp.velden.get("doi") else set()
        except (Onbekend, NietGevonden):
            _vergeet(hulp.cachesleutels)
    if not rijen and not dois:
        raise Onbekend("niet gevonden op PubMed-nummer, en de DOI is niet bekend; vraag het ook met doi:")
    for doi in dois:
        rijen += zoek(a, "retraction_watch", doi)
    _ingetrokken(a, list({r["Record ID"]: r for r in rijen}.values()))


def _pmc(a, nummer, veld):
    d = haal(a, f"https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?ids={quote(nummer, safe='/')}&format=json", DAG)
    r = (d.get("records") or [{}])[0]
    if r.get("status") == "error":
        raise NietGevonden("niet in PubMed Central; het artikel kan wel bestaan")
    if str(r.get(veld, "")).lower() != nummer.lower():
        raise Onbekend("bron gaf een ander artikel")
    for n in ("doi", "pmid", "pmcid"):
        a.lees(d, f"records.0.{n}", n, verplicht=n == "pmcid")


def pmc_doi(a, v):
    _pmc(a, DOI(v)[1], "doi")


def pmc_pmid(a, v):
    _pmc(a, PMID(v)[1], "pmid")


def crossref(a, v):
    doi = DOI(v)[1]
    try:
        d = haal(a, f"https://api.crossref.org/works/{quote(doi, safe='')}", DAG, geen=(404,))
    except NietGevonden:
        raise NietGevonden("niet bij Crossref geregistreerd; de DOI kan wel bij een ander bureau staan, zoals DataCite") from None
    if str(a.lees(d, "message.DOI")).lower() != doi.lower():
        raise Onbekend("bron gaf een ander artikel")
    a.lees(d, "message.title.0", "titel", verplicht=True)
    a.lees(d, "message.container-title.0", "tijdschrift")
    a.lees(d, "message.publisher", "uitgever")
    a.lees(d, "message.type", "soort")
    delen = (a.lees(d, "message.issued.date-parts.0") or [None])
    if delen[0]:
        a.zet("gepubliceerd", "-".join(f"{x:02d}" for x in delen), delen)
    a.zet("meldingen_over_dit_artikel", [{"soort": u.get("type"), "doi": u.get("DOI"), "via": u.get("source")}
                                         for u in d["message"].get("updated-by") or []], "message.updated-by")
    a.let_op.append("geen melding hier is geen bewijs dat het artikel niet is ingetrokken")


def pubmed(a, v):
    nr = PMID(v)[1]
    d = haal(a, f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id={nr}&retmode=json", DAG)
    r = (d.get("result") or {}).get(nr)
    if not r:
        raise Onbekend("bron gaf geen record terug")
    if r.get("error"):
        raise NietGevonden("geen artikel met dit nummer")
    for pad, n in (("title", "titel"), ("fulljournalname", "tijdschrift"), ("pubdate", "gepubliceerd"), ("epubdate", "online_op"), ("pubtype", "soort")):
        a.lees(d, f"result.{nr}.{pad}", n, verplicht=n == "titel")
    a.zet("doi", next((i["value"] for i in r.get("articleids", []) if i.get("idtype") == "doi"), None), f"result.{nr}.articleids")
    a.zet("ingetrokken", True if "Retracted Publication" in (r.get("pubtype") or []) else None, r.get("pubtype"))


def studie(a, v):
    nct = NCT(v)[1].upper()
    d = haal(a, f"https://clinicaltrials.gov/api/v2/studies/{nct}", DAG, geen=(404,))
    if a.lees(d, "protocolSection.identificationModule.nctId") != nct:
        raise Onbekend("bron gaf een ander onderzoek, mogelijk is dit nummer samengevoegd")
    s = "protocolSection."
    for pad, n in ((s + "identificationModule.briefTitle", "titel"), (s + "statusModule.overallStatus", "toestand"),
                   (s + "designModule.phases", "fase"), (s + "statusModule.startDateStruct.date", "begin"),
                   (s + "statusModule.completionDateStruct.date", "einde"),
                   (s + "statusModule.lastUpdatePostDateStruct.date", "bijgewerkt")):
        a.lees(d, pad, n, verplicht=n in ("titel", "toestand"))
        if n in ("begin", "einde") and a.lees(d, pad[:-4] + "type") == "ESTIMATED":
            a.let_op.append(f"{n} is een verwachte datum (ESTIMATED), nog geen feit")
    if isinstance(d.get("hasResults"), bool):
        a.zet("resultaten_geplaatst", d["hasResults"], d["hasResults"])
    a.bron_datum = a.velden.get("bijgewerkt")
    a.let_op.append("toestand is opgegeven door de opdrachtgever; UNKNOWN betekent: twee jaar niet bevestigd")


# ---------------------------------------------------------------- bronnen: bedrijf, adres, web, recht

def gleif(a, v):
    kvk = KVK(v)[1]
    d = haal(a, "https://api.gleif.org/api/v1/lei-records?filter%5Bentity.registeredAs%5D=" + kvk +
             "&filter%5Bentity.registeredAt%5D=RA000463", DAG)
    if not isinstance(d.get("data"), list):
        raise Onbekend("bron gaf een onverwacht antwoord")
    goed = [i for i, r in enumerate(d["data"]) if r["attributes"]["entity"].get("registeredAs") == kvk
            and (r["attributes"]["entity"].get("registeredAt") or {}).get("id") == "RA000463"]
    if d["data"] and not goed:
        raise Onbekend("bron gaf andere records dan gevraagd")
    if not goed:
        raise NietGevonden("geen internationale bedrijfscode (LEI); de meeste kleine bedrijven hebben die niet")
    ongeldig = ("DUPLICATE", "ANNULLED", "RETIRED")
    goed.sort(key=lambda i: d["data"][i]["attributes"]["registration"].get("status") in ongeldig)
    if len(goed) > 1:
        a.ontbreekt.append(f"{len(goed)} records met dit nummer; alleen het eerste is getoond")
    b = f"data.{goed[0]}.attributes."
    for pad, n in (("entity.legalName.name", "naam"), ("lei", "lei"), ("entity.status", "toestand"),
                   ("entity.legalAddress.addressLines", "adres"), ("entity.legalAddress.postalCode", "postcode"),
                   ("entity.legalAddress.city", "plaats"), ("registration.status", "toestand_lei"),
                   ("registration.lastUpdateDate", "bijgewerkt")):
        a.lees(d, b + pad, n, verplicht=n in ("naam", "toestand"))
    if a.velden.get("toestand_lei") in ongeldig:
        a.ontbreekt.append(f"geldige bedrijfscode; deze is {a.velden['toestand_lei']} en mag niet meer gebruikt worden")
    a.bron_datum = a.velden.get("bijgewerkt")
    a.let_op.append("LAPSED bij toestand_lei betekent alleen dat de code niet is verlengd")


def kvk_open(a, v):
    kvk = KVK(v)[1]
    url = f"https://opendata.kvk.nl/api/v1/hvds/basisbedrijfsgegevens/kvknummer/{kvk}"
    merk = MAP / "kvk_laatst.txt"
    with _kvkslot:
        opslag = sessie().cache
        oud = opslag.get_response(opslag.create_key(requests.Request("GET", url)))
        if not oud or oud.is_expired:
            try:
                wacht = KVK_WACHT - (time.time() - float(merk.read_text()))
            except (OSError, ValueError):
                wacht = 0
            if 0 < wacht <= KVK_WACHT:
                raise Onbekend(f"KVK staat één vraag per minuut toe; over {int(wacht) + 1} seconden weer mogelijk")
            merk.write_text(str(time.time()))
        try:
            d = haal(a, url, DAG, geen=(404,))
        except NietGevonden:
            raise NietGevonden("niet in de open KVK-set; die bevat alleen bv's en nv's, het bedrijf kan wel bestaan") from None
    actief = a.lees(d, "actief")
    if actief in ("J", "N"):
        a.zet("actief", actief == "J", {"actief": actief})
    else:
        a.ontbreekt.append("actief")
    a.lees(d, "rechtsvormCode", "rechtsvorm", verplicht=True)
    begin = a.lees(d, "datumAanvang")
    if begin and not re.search(r"(^0|-00|00$)", str(begin)):
        a.zet("begonnen_op", begin, {"datumAanvang": begin})
    a.lees(d, "insolventieCode", "insolventie")
    a.lees(d, "postcodeRegio", "postcode_regio")
    a.zet("sbi", [x.get("sbiCode") for x in d.get("activiteiten") or []], "activiteiten.sbiCode")
    a.let_op.append("bevat alleen bv's en nv's, zonder naam of adres; een lege insolventiecode is geen bewijs")


def vies(a, v):
    land, nummer = btw_invoer(v)
    d = haal(a, "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number", UUR, methode="POST",
             json={"countryCode": land, "vatNumber": nummer})
    if d.get("countryCode") not in (None, land):
        raise Onbekend("bron gaf een ander land")
    _vies_lees(a, d, nummer)


def _vies_lees(a, d, nummer):
    fouten = [f.get("error") for f in d.get("errorWrappers") or []]
    melding = d.get("userError")
    geldig = d.get("valid", d.get("isValid"))
    if fouten or not isinstance(geldig, bool) or melding not in (None, "", "VALID", "INVALID"):
        raise Onbekend(f"VIES kon het niet nagaan ({(fouten or [melding])[0] or 'geen oordeel'})")
    if d.get("vatNumber") not in (None, nummer):
        raise Onbekend("bron gaf een ander nummer")
    a.zet("geldig", geldig, {"valid": geldig})
    for n, pad in (("naam", "name"), ("adres", "address")):
        if d.get(pad) and d[pad].strip("- \n"):
            a.lees(d, pad, n)
    a.bron_datum = a.lees(d, "requestDate", "nagevraagd_op")
    if not geldig:
        a.let_op.append("controleer of dit het btw-id is en niet het omzetbelastingnummer")


def pdok(a, v):
    m = ADRES(v)
    postcode, nr, letter, toev = (m[1] + m[2]).upper(), int(m[3]), (m[4] or "").upper(), (m[5] or "").upper()
    docs = []
    for start in range(0, 1000, 50):
        d = haal(a, "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free", DAG,
                 params={"q": f"postcode:{postcode} AND huisnummer:{nr}", "fq": "type:adres", "rows": 50, "start": start,
                         "fl": "weergavenaam straatnaam huisnummer huisletter huisnummertoevoeging postcode woonplaatsnaam "
                               "gemeentenaam provincienaam nummeraanduiding_id adresseerbaarobject_id centroide_ll"})
        docs += d["response"]["docs"]
        if not d["response"]["docs"] or len(docs) >= d["response"].get("numFound", 0):
            break
    alle = [r for r in docs if r.get("postcode") == postcode and str(r.get("huisnummer")) == str(nr)]
    if not alle:
        raise NietGevonden("geen adres met deze postcode en dit huisnummer")
    goed = [r for r in alle if (r.get("huisletter") or "").upper() == letter
            and (r.get("huisnummertoevoeging") or "").upper() == toev]
    if not goed and letter:  # een toevoeging als BS of HS is geen huisletter met een losse S
        goed = [r for r in alle if not r.get("huisletter") and (r.get("huisnummertoevoeging") or "").upper() == letter + toev]
    if len(goed) != 1:
        a.zet("mogelijke_adressen", [r["weergavenaam"] for r in alle], "response.docs.weergavenaam")
        a.ontbreekt.append("precies één adres; kies letter of toevoeging uit mogelijke_adressen")
        return
    r = goed[0]
    for pad, n in (("weergavenaam", "adres"), ("woonplaatsnaam", "plaats"), ("gemeentenaam", "gemeente"),
                   ("provincienaam", "provincie"), ("adresseerbaarobject_id", "bag_id")):
        a.lees(r, pad, n, verplicht=n in ("adres", "bag_id"))
    punt = re.fullmatch(r"POINT\(([\d.]+) ([\d.]+)\)", r.get("centroide_ll") or "")
    if punt:
        a.zet("lengte_breedte", [float(punt[1]), float(punt[2])], r["centroide_ll"])
    _bag(a)


def _bag(a):
    bag = a.velden.get("bag_id") or ""
    if bag[4:6] != "01":
        return
    basis = "https://api.pdok.nl/kadaster/bag/ogc/v2/collections/"
    eerder = len(a.cachesleutels)
    try:
        d = haal(a, f"{basis}verblijfsobject/items?identificatie={bag}&f=json", 30 * DAG)
        if str(a.lees(d, "features.0.properties.identificatie")) != bag:
            raise Onbekend("BAG gaf een ander object")
        a.lees(d, "features.0.properties.oppervlakte", "oppervlakte_m2", verplicht=True)
        a.lees(d, "features.0.properties.gebruiksdoel", "gebruiksdoel")
        panden = d["features"][0]["properties"].get("pand.href") or []  # de punt hoort bij de naam
        panden = [panden] if isinstance(panden, str) else panden
        jaren = []
        for href in panden[:5]:
            if not href.startswith("https://api.pdok.nl/"):
                raise Onbekend("BAG verwees naar een ander adres")
            jaren.append(a.lees(haal(a, href.split("?")[0] + "?f=json", 30 * DAG), "properties.bouwjaar"))
        if len(panden) > 5:
            a.ontbreekt.append(f"bouwjaar van {len(panden) - 5} van {len(panden)} panden")
        a.zet("bouwjaar", sorted({int(j) for j in jaren if j and int(j) != 1005}), jaren, verplicht=True)
    except (Onbekend, NietGevonden) as fout:
        _vergeet(a.cachesleutels[eerder:])
        a.ontbreekt.append(f"oppervlakte en bouwjaar ({fout})")


def rdap(a, v):
    domein = DOMEIN(v)[1].lower()
    tld = domein.rsplit(".", 1)[1]
    if tld == "nl":
        if domein.count(".") > 1:
            raise FouteInvoer("geef het hoofddomein, zonder www of ander voorvoegsel")
        basis = "https://rdap.sidn.nl/"
    else:
        diensten = haal(a, "https://data.iana.org/rdap/dns.json", 7 * DAG)["services"]
        basis = next((u for namen, adressen in diensten if tld in namen for u in adressen if u.startswith("https://")), None)
        if not basis:
            raise Onbekend("dit topdomein heeft geen openbaar RDAP-adres")
        a.url = ""
    try:
        d = haal(a, f"{basis.rstrip('/')}/domain/{domein}", DAG, geen=(404,), headers={"Accept": "application/rdap+json"})
    except NietGevonden:
        if domein.count(".") > 1:
            raise Onbekend("het register kent deze naam niet; vraag het hoofddomein, zonder voorvoegsel") from None
        raise NietGevonden("dit domein staat niet in het register") from None
    if str(d.get("ldhName", "")).lower().rstrip(".") != domein:
        raise Onbekend("bron gaf een ander domein")
    a.lees(d, "status", "toestand", verplicht=True)
    namen = {"registration": "geregistreerd_op", "expiration": "verloopt_op", "last changed": "gewijzigd_op"}
    for g in d.get("events") or []:
        soort = str(g.get("eventAction")).lower()
        if soort in namen:
            a.zet(namen[soort], g.get("eventDate"), g)
    for e in d.get("entities") or []:
        if "registrar" in (e.get("roles") or []):
            naam = next((x[3] for x in (e.get("vcardArray") or [0, []])[1] if x[0] == "fn"), None)
            a.zet("registrar", naam, naam)
    a.zet("nameservers", [n.get("ldhName") for n in d.get("nameservers") or []], "nameservers.ldhName")
    a.let_op.append("zegt niet wie de eigenaar is; .nl geeft geen verloopdatum")


def dns(a, v):
    domein = DOMEIN(v)[1].lower()
    typen = {"A": 1, "AAAA": 28, "MX": 15, "NS": 2, "TXT": 16}

    def vraag(naam, soort):
        d = haal(a, f"https://cloudflare-dns.com/dns-query?name={naam}&type={soort}", 10 * MINUUT,
                 headers={"Accept": "application/dns-json"})
        if d.get("Status") == 3 and any(r.get("type") == 5 for r in d.get("Answer") or []):
            raise Onbekend("deze naam verwijst (CNAME) naar een naam die niet bestaat; dat kan een risico zijn")
        if d.get("Status") == 3:
            return None
        if d.get("Status") != 0:
            raise Onbekend(f"DNS gaf foutcode {d.get('Status')}")
        ruw = [r["data"] for r in d.get("Answer") or [] if r.get("type") == typen[soort]]
        return ["".join(re.findall(r'"((?:[^"\\]|\\.)*)"', x)) or x for x in ruw] if soort == "TXT" else ruw

    eerste = vraag(domein, "A")
    if eerste is None:
        raise NietGevonden("deze naam bestaat niet in DNS")
    a.zet("a", eerste, eerste)
    for veld, naam, soort, begin in (("aaaa", domein, "AAAA", ""), ("mx", domein, "MX", ""), ("ns", domein, "NS", ""),
                                     ("spf", domein, "TXT", "v=spf1"), ("dmarc", "_dmarc." + domein, "TXT", "v=dmarc1")):
        try:
            a.zet(veld, [t for t in vraag(naam, soort) or [] if t.lower().startswith(begin)], f"{soort} van {naam}")
        except Onbekend as fout:
            a.ontbreekt.append(f"{veld} ({fout})")
    a.let_op.append("een veld dat hier en bij ontbreekt niet genoemd is, is niet ingesteld op deze naam")


def ecb(a, v):
    m = KOERS(v)
    munt, dag = m[1].upper(), geldige_dag(m[2])
    if munt == "EUR":
        raise FouteInvoer("de koers is altijd ten opzichte van de euro; geef een andere valuta")
    if dag and dag > vandaag():
        raise FouteInvoer("deze datum ligt in de toekomst")
    url = f"https://data-api.ecb.europa.eu/service/data/EXR/D.{munt}.EUR.SP00.A?format=csvdata"
    url += f"&startPeriod={dag - timedelta(days=10)}&endPeriod={dag}" if dag else "&lastNObservations=1"
    tekst = haal(a, url, 30 * DAG if dag and (vandaag() - dag).days > 3 else 2 * UUR, soort="tekst", geen=(404,))
    lezer = csv.DictReader(io.StringIO(tekst))
    if not {"CURRENCY", "TIME_PERIOD", "OBS_VALUE"} <= set(lezer.fieldnames or []):
        raise Onbekend("bron gaf geen koerstabel")
    rijen = [r for r in lezer if r["TIME_PERIOD"] and re.fullmatch(r"\d+(\.\d+)?", r["OBS_VALUE"] or "")]
    if not rijen:
        raise NietGevonden("geen koers in deze periode")
    r = max(rijen, key=lambda x: x["TIME_PERIOD"])
    if r.get("CURRENCY") != munt:
        raise Onbekend("bron gaf een andere valuta")
    a.zet("koersdatum", r["TIME_PERIOD"], r["TIME_PERIOD"])
    a.zet("per_euro", r["OBS_VALUE"], r["OBS_VALUE"])
    a.zet("in_euro_berekend", float(f"{1 / float(r['OBS_VALUE']):.6g}"), f"1 / {r['OBS_VALUE']}")
    a.bron_datum = r["TIME_PERIOD"]
    if r["TIME_PERIOD"] != (dag or vandaag()).isoformat():
        a.let_op.append("dit is de laatste gepubliceerde koersdag; voor de gevraagde dag is er (nog) geen koers")
    if (dag or vandaag()) - date.fromisoformat(r["TIME_PERIOD"]) > timedelta(days=6):
        a.ontbreekt.append("recente koers; de ECB publiceert deze valuta mogelijk niet meer")


def _naam(element):
    return element.tag.rsplit("}", 1)[-1]


GEEN_TEKST = "[formule of afbeelding niet in tekst beschikbaar]"


def _tekst(element, zonder=("meta-data", "kop", "noot", "nootref")):
    """Tekst van een wetsartikel met een regel per lid, onderdeel of tabelrij."""
    uit = []

    def loop(e):
        soort = _naam(e)
        if soort in zonder:
            return
        if soort in ("plaatje", "illustratie", "formule", "formule-klein") and not "".join(e.itertext()).strip():
            uit.append(f" {GEEN_TEKST} ")
            return
        if soort == "row":
            uit.append("\n" + " | ".join(" ".join(_tekst(k).split()) for k in e if _naam(k) == "entry") + "\n")
            return
        if soort in ("lid", "li", "al"):
            uit.append("\n")
        uit.append({"sup": "^", "sub": "_"}.get(soort, "") + (e.text or ""))
        for k in e:
            loop(k)
            uit.append(" " if _naam(k) in ("lidnr", "li.nr") else "")
            uit.append(k.tail or "")
    loop(element)
    regels = [" ".join(r.split()) for r in "".join(uit).split("\n")]
    tekst = "\n".join(r for r in regels if r)
    return re.sub(r"(?m)^((?:\d+|[a-z]{1,2}|[ivx]+)[°.a-z]{0,3})\n", r"\1 ", tekst)


def _wetsversie(manifest, dag: str) -> tuple[str, str, str]:
    """Kies uit het manifest de versie die op `dag` gold, zoals die nu bekend is."""
    for werk in (e for e in manifest.iter() if _naam(e) == "work"):
        for meta in (k for k in werk if _naam(k) == "metadata"):
            weg = next(((k.text or "").strip() for k in meta.iter() if _naam(k) == "datum_intrekking"), "")
            if weg and weg <= dag:
                raise Onbekend(f"regeling ingetrokken per {weg}")
    kandidaten, nu_dag = [], vandaag().isoformat()
    for e in manifest.iter():
        label = e.get("label") or ""
        if _naam(e) != "expression" or not re.fullmatch(r"\d{4}-\d\d-\d\d_\d+", label):
            continue
        if any(i.get("_deleted") == "true" for m in e.iter() if _naam(m) == "manifestation" and m.get("label") == "xml"
               for i in m.iter()):
            continue
        g = {_naam(k): (k.text or "").strip() for k in e.iter()}
        if g.get("datum_inwerkingtreding", "9999") <= dag <= (g.get("einddatum") or "9999-12-31") and \
                (g.get("zichtdatum_start") or "0000") <= nu_dag <= (g.get("zichtdatum_eind") or "9999-12-31"):
            kandidaten.append((g["datum_inwerkingtreding"], int(label.split("_")[1]), label, g.get("einddatum")))
    if not kandidaten:
        raise Onbekend("geen versie gevonden die op deze datum geldt")
    begin, _, label, eind = max(kandidaten)
    return begin, label, eind


def _artikelnummer(e) -> str:
    kop = next((k for k in e if _naam(k) == "kop"), None)
    nr = next(("".join(k.itertext()).strip() for k in kop if _naam(k) == "nr"), "") if kop is not None else ""
    return (nr or re.sub(r"(?i)^artikel\s+", "", e.get("label") or "")).rstrip(".").lower()


def wet(a, v):
    m = WET(v)
    bwb, artikel, dag = m[1].upper(), m[2], geldige_dag(m[3]) or vandaag()
    if dag > vandaag():
        raise Onbekend("toekomstige wetstekst staat nog niet vast in deze bron")
    basis = f"https://repository.officiele-overheidspublicaties.nl/bwb/{bwb}"
    begin, label, eind = _wetsversie(haal(a, f"{basis}/manifest.xml", DAG, soort="xml", geen=(404,)), dag.isoformat())
    xml = haal(a, f"{basis}/{label}/xml/{bwb}_{label}.xml", 90 * DAG, soort="xml")
    a.url = f"https://wetten.overheid.nl/{bwb}/{begin}#Artikel{artikel}"
    in_bijlage = {id(e): b for b in xml.iter() if _naam(b) == "bijlage" for e in b.iter()}
    gelijk = [e for e in xml.iter() if _naam(e) == "artikel" and _artikelnummer(e) == artikel.rstrip(".").lower()]
    gelijk.sort(key=lambda e: id(e) in in_bijlage)
    if not gelijk:
        raise NietGevonden(f"artikel {artikel} staat niet in de versie van {begin}")
    titel = next((e for soort in ("citeertitel", "intitule") for e in xml.iter() if _naam(e) == soort), None)
    if titel is not None:
        a.zet("wet", " ".join(_tekst(titel).split()), _naam(titel))
    a.zet("versie_vanaf", begin, {"expression": label, "einddatum": eind})
    a.zet("geldt_op", dag.isoformat(), "gevraagde dag, of anders vandaag in Nederland")
    tekst = _tekst(gelijk[0])
    a.zet("tekst", tekst, f"artikel {artikel} in {bwb}_{label}.xml", verplicht=True, grens=5000)
    if len(tekst) > 5000:
        a.ontbreekt.append("rest van de artikeltekst")
    if GEEN_TEKST in tekst:
        a.ontbreekt.append("formule of afbeelding; open de url")
    if any(_naam(e) in ("noot", "nootref") for e in gelijk[0].iter()):
        a.let_op.append("voetnoten zijn weggelaten")
    if id(gelijk[0]) in in_bijlage:
        a.ontbreekt.append(f"artikel {artikel} van de wet zelf; dit is artikel {artikel} uit een bijlage")
    if len(gelijk) > 1:
        a.ontbreekt.append(f"artikel {artikel} komt {len(gelijk)} keer voor in deze regeling; alleen het eerste is getoond")
    a.bron_datum = begin


def rechtspraak(a, v):
    ecli = ECLI(v)[1].upper()
    niet_alles = "niet elke uitspraak wordt gepubliceerd; een lege zoektocht is geen bewijs dat er geen zaak was"
    try:
        d = haal(a, f"https://data.rechtspraak.nl/uitspraken/content?id={ecli}&return=META", 7 * DAG, soort="xml", geen=(404,))
    except NietGevonden:
        raise NietGevonden("niet gevonden; " + niet_alles) from None
    gevonden: dict[str, list[str]] = {}
    for e in d.iter():
        tekst = (e.text or "").strip()
        if tekst and tekst not in gevonden.setdefault(_naam(e), []):
            gevonden[_naam(e)].append(tekst)
    if [x.upper() for x in gevonden.get("identifier", [])[:1]] != [ecli]:
        raise Onbekend("bron gaf geen of een andere uitspraak")
    for pad, n in (("creator", "instantie"), ("date", "uitspraakdatum"), ("zaaknummer", "zaaknummer"),
                   ("subject", "rechtsgebied"), ("type", "soort"), ("issued", "gepubliceerd"), ("modified", "gewijzigd")):
        waarden = gevonden.get(pad, [])
        meer = pad in ("zaaknummer", "subject") and len(waarden) > 1
        a.zet(n, waarden if meer else (waarden or [None])[0], pad, verplicht=n in ("instantie", "uitspraakdatum"))
    a.zet("lezen", f"https://uitspraken.rechtspraak.nl/details?id={ecli}", "samengesteld uit de ECLI")
    a.let_op.append(niet_alles)


# ---------------------------------------------------------------- indeling en zelftest

SOORTEN = {
    "cve": ("beveiligingslek: CVE-2021-44228", CVE, [cve_lijst, kev, epss]),
    "pypi": ("Python-pakket: jinja2 of jinja2@3.1.4", PYPI, [pypi, osv_pypi]),
    "npm": ("npm-pakket: astro of astro@5.0.0", NPM, [npm, osv_npm]),
    "levensduur": ("onderhoud van software: python 3.13", CYCLUS, [endoflife]),
    "model": ("model op Hugging Face: openai/whisper-large-v3", REPO, [huggingface]),
    "github": ("nieuwste uitgave: astral-sh/uv", REPO, [github]),
    "medicijn": ("naam, stof, ATC-code of registratienummer: metformine", medicijn, [cbg, ema, ema_tekorten]),
    "doi": ("wetenschappelijk artikel: 10.1056/NEJMoa2034577", DOI, [crossref, intrekking_doi, pmc_doi]),
    "pmid": ("artikel in PubMed: 33301246", PMID, [pubmed, intrekking_pmid, pmc_pmid]),
    "studie": ("klinisch onderzoek: NCT02993146", NCT, [studie]),
    "kvk": ("bedrijf op KVK-nummer: 17085815", KVK, [gleif, kvk_open]),
    "btw": ("btw-id: NL123456789B01", btw_invoer, [vies]),
    "adres": ("postcode en huisnummer: 2513AA 1", ADRES, [pdok]),
    "domein": ("domeinnaam: sidn.nl", DOMEIN, [rdap, dns]),
    "koers": ("wisselkoers: USD of USD 2026-12-31", KOERS, [ecb]),
    "wet": ("wetsartikel: BWBR0002629 9 of met datum", WET, [wet]),
    "ecli": ("uitspraak: ECLI:NL:HR:2022:1", ECLI, [rechtspraak]),
}

# Per bron een vraag met een antwoord dat vaststaat. Zonder geslaagde zelftest is een antwoord nooit `zeker`.
ZELFTEST = {
    cve_lijst: ("CVE-2021-44228", lambda v: any(s["score"] == 10.0 for s in v["scores"])),
    kev: ("CVE-2021-44228", lambda v: v["misbruik_bewezen_sinds"] == "2021-12-10"),
    epss: ("CVE-2021-44228", lambda v: 0.5 < v["kans_op_misbruik_30_dagen"] <= 1),
    pypi: ("jinja2@2.4.1", lambda v: v["gevraagde_versie"] == "2.4.1" and v["bekende_lekken"] > 2),
    npm: ("left-pad@1.3.0", lambda v: v["gevraagde_versie"] == "1.3.0" and "afgeraden" in v),
    osv_pypi: ("jinja2@2.4.1", lambda v: v["bekende_lekken"] > 2),
    osv_npm: ("lodash@4.17.15", lambda v: v["bekende_lekken"] > 1),
    endoflife: ("python 3.8", lambda v: v["einde_bereikt"] is True and v["einde_op"].startswith("2024-10")),
    huggingface: ("openai/whisper-large-v3", lambda v: v["geplaatst_op"].startswith("2023-11")),
    github: ("astral-sh/uv", lambda v: re.match(r"\d+\.\d+", v["nieuwste_uitgave"]) is not None),
    cbg: ("metformine", lambda v: v["aantal"] > 100),
    ema: ("EMEA/H/C/004174", lambda v: v["records"][0]["product"] == "Ozempic"),
    ema_tekorten: None,
    intrekking_doi: ("10.1016/S0140-6736(97)11096-0", lambda v: v["ingetrokken"] is True),
    intrekking_pmid: ("9500320", lambda v: v["ingetrokken"] is True),
    pmc_doi: ("10.1056/NEJMoa2034577", lambda v: str(v["pmid"]) == "33301246"),
    pmc_pmid: ("33301246", lambda v: v["doi"].lower() == "10.1056/nejmoa2034577"),
    crossref: ("10.1016/S0140-6736(97)11096-0", lambda v: v["tijdschrift"] == "The Lancet"),
    pubmed: ("9500320", lambda v: v["ingetrokken"] is True),
    studie: ("NCT04368728", lambda v: "BNT162b" in v["titel"] or "COVID" in v["titel"].upper()),
    gleif: ("17085815", lambda v: "ASML" in v["naam"].upper()),
    kvk_open: ("17085815", lambda v: v["rechtsvorm"] == "NV" and v["actief"] is True),
    vies: None,
    pdok: ("2513AA 1", lambda v: bool(re.search("gravenhage|den haag", v["plaats"].lower())) and bool(v["bouwjaar"])),
    rdap: ("sidn.nl", lambda v: bool(v["toestand"])),
    dns: ("sidn.nl", lambda v: bool(v["mx"]) and bool(v["ns"])),
    ecb: ("USD 2024-01-02", lambda v: v["koersdatum"] == "2024-01-02" and 1.0 < float(v["per_euro"]) < 1.2),
    wet: ("BWBR0002629 9 2026-07-01", lambda v: "21" in v["tekst"] and "belasting" in v["tekst"].lower()),
    rechtspraak: ("ECLI:NL:HR:2019:2006", lambda v: v["instantie"] == "Hoge Raad" and v["uitspraakdatum"] == "2019-12-20"),
}


def _test_tekorten(a):
    c = db()
    try:
        rij = c.execute("SELECT data FROM record WHERE bron='ema_tekorten' ORDER BY nr LIMIT 1").fetchone()
    finally:
        c.close()
    if not rij:
        raise Onbekend("lokale tabel ontbreekt")
    naam = json.loads(rij[0])["medicine_affected"]
    ema_tekorten(a, naam)
    return any(normaal(r["product"]) == normaal(naam) for r in a.velden["records"])


def _test_vies(a):
    # Officiële testdienst: 100 is altijd geldig, 200 altijd ongeldig, 301 altijd een storing.
    url = "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-test-service"
    uit = []
    for nummer in ("100", "200"):
        b = Antwoord("vies")
        _vies_lees(b, haal(a, url, 1, methode="POST", json={"countryCode": "NL", "vatNumber": nummer}), nummer)
        uit.append(b.velden["geldig"])
    return uit == [True, False]


def _zelftest_stand() -> dict:
    """Uitslagen per bron. Een geslaagde test telt een beperkte tijd, want bronnen veranderen."""
    try:
        stand = json.loads((MAP / "zelftest.json").read_text(encoding="utf-8"))
        for x in stand.values():
            leeftijd = (nu() - datetime.fromisoformat(x["op"])).total_seconds() if x.get("op") else 0
            x["geslaagd"] = x.get("geslaagd") is True and leeftijd <= ZELFTEST_GELDIG
        return stand
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def draai(functie, waarde: str, toets=None) -> dict:
    """Voer één bron uit en maak er een vast antwoord van. Gooit nooit een fout."""
    a, begin, reden = Antwoord(functie.__name__), time.monotonic(), None
    try:
        geslaagd = toets(a) if toets else functie(a, waarde)
        status = "onvolledig" if a.ontbreekt else "gevonden"
    except NietGevonden as fout:
        status, reden, geslaagd = "niet_gevonden", str(fout), False
        if a.verouderd:
            status, reden = "onbekend", "lokale tabel is verouderd; draai: python bronnen.py ververs"
    except (Onbekend, FouteInvoer) as fout:
        status, reden, geslaagd = "onbekend", str(fout), False
    except Exception as fout:  # een veranderd antwoord van de bron mag de andere bronnen niet stoppen
        status, reden, geslaagd = "onbekend", f"bron gaf een onverwachte vorm ({type(fout).__name__})", False
    if status == "onbekend":
        _vergeet(a.cachesleutels)  # een storing met code 200 niet een dag lang bewaren
    uit = {"bron": a.bron, "status": status}
    if reden:
        uit["reden"] = reden
    if status in ("gevonden", "onvolledig"):
        uit.update(velden=a.velden, bewijs=a.bewijs)
    if a.ontbreekt:
        uit["ontbreekt"] = a.ontbreekt
    if a.let_op and status in ("gevonden", "onvolledig"):
        uit["let_op"] = a.let_op
    if a.url:
        uit["url"] = a.url
    if a.opgehaald:
        uit["opgehaald_op"] = iso(a.opgehaald)
    if a.bron_datum:
        uit["bron_datum"] = a.bron_datum
    if a.verouderd:
        uit["verouderd"] = True
    uit["uit_cache"] = a.uit_cache
    uit["ms"] = round((time.monotonic() - begin) * 1000)
    if toets:
        uit["geslaagd"] = bool(geslaagd)
    return uit


def tegelijk(taken: list, seconden: float) -> list[dict]:
    """Draai (functie, waarde)-paren tegelijk. Wie te laat is, wordt `onbekend`; de rest wacht niet."""
    uit: list = [None] * len(taken)

    def werk(i, functie, waarde):
        uit[i] = draai(functie, waarde)
    draden = [threading.Thread(target=werk, args=(i, f, w), daemon=True) for i, (f, w) in enumerate(taken)]
    for d in draden:
        d.start()
    eind = time.monotonic() + seconden
    for d in draden:
        d.join(max(0, eind - time.monotonic()))
    return [u or {"bron": taken[i][0].__name__, "status": "onbekend", "reden": f"niet klaar binnen {seconden:g} seconden",
                  "uit_cache": False, "ms": round(seconden * 1000)} for i, u in enumerate(uit)]


def _register_gaat_voor(bronnen: list[dict]):
    """Nul lekken zegt alleen iets als het register het pakket en de versie kent."""
    register, osv = bronnen
    if osv["status"] == "gevonden" and not osv["velden"]["bekende_lekken"] and register["status"] not in ("gevonden", "onvolledig"):
        weg = register["status"] == "niet_gevonden"
        bronnen[1] = {k: osv[k] for k in ("bron", "uit_cache", "ms")} | {
            "status": "niet_gevonden" if weg else "onbekend",
            "reden": "dit pakket of deze versie " + ("staat niet in het register" if weg else "is niet bevestigd door het register")}


def vraag(vragen: list[str], seconden: float = 10) -> list[dict]:
    """Beantwoord een lijst `soort:waarde`-vragen."""
    plannen, taken = [], []
    for v in vragen:
        soort, _, waarde = v.partition(":")
        soort, waarde = soort.strip().lower(), waarde.strip()
        plan = {"vraag": v, "taken": []}
        if soort not in SOORTEN:
            plan["fout"] = "onbekende soort; kies uit: " + ", ".join(SOORTEN)
        elif not waarde:
            plan["fout"] = "waarde ontbreekt; verwacht " + SOORTEN[soort][0]
        else:
            try:
                SOORTEN[soort][1](waarde)
                for f in SOORTEN[soort][2]:
                    if f in (osv_pypi, osv_npm) and not SOORTEN[soort][1](waarde)[2]:
                        plan["zonder_versie"] = True
                        continue
                    plan["taken"].append(len(taken))
                    taken.append((f, waarde))
            except FouteInvoer as fout:
                plan["fout"] = str(fout)
        plannen.append(plan)
    antwoorden = tegelijk(taken, seconden)
    getest = _zelftest_stand()
    uit = []
    for p in plannen:
        if "fout" in p:
            uit.append({"vraag": p["vraag"], "status": "foute_invoer", "zeker": False, "reden": p["fout"]})
            continue
        bronnen = [antwoorden[i] for i in p["taken"]]
        if len(bronnen) == 2 and bronnen[1]["bron"].startswith("osv_"):
            _register_gaat_voor(bronnen)
        for b in bronnen:
            goed = getest.get(b["bron"], {}).get("geslaagd") is True
            b["zeker"] = b["status"] == "gevonden" and goed and not b.get("verouderd")
            if not goed and b["status"] in ("gevonden", "onvolledig", "niet_gevonden"):
                b["ongetest"] = "zelftest voor deze bron is op deze computer nog niet geslaagd"
        if p.get("zonder_versie"):
            bronnen[0].setdefault("let_op", []).append("geen versie opgegeven; voor de lekkencontrole: pakket@versie")
        standen = {b["status"] for b in bronnen}
        status = ("gevonden" if standen == {"gevonden"} or standen == {"gevonden", "niet_gevonden"} else
                  "onvolledig" if standen & {"gevonden", "onvolledig"} else
                  "niet_gevonden" if standen == {"niet_gevonden"} else "onbekend")
        uit.append({"vraag": p["vraag"], "status": status,
                    "zeker": status == "gevonden" and all(
                        b["zeker"] or (b["status"] == "niet_gevonden" and "ongetest" not in b) for b in bronnen),
                    "niet_geantwoord": [b["bron"] for b in bronnen if b["status"] == "onbekend"],
                    "bronnen": bronnen})
    return uit


def logboek(antwoorden: list[dict]):
    """Tel lokaal welke soorten en bronnen het laten afweten. De vraag zelf wordt niet bewaard."""
    try:
        with open(MAP / "logboek.jsonl", "a", encoding="utf-8") as f:
            for x in antwoorden:
                soort = x["vraag"].partition(":")[0].strip().lower()
                f.write(json.dumps({"tijd": iso(nu()), "soort": soort if soort in SOORTEN else "?", "status": x["status"],
                                    "bronnen": {b["bron"]: [b["status"], b["ms"]] for b in x.get("bronnen", [])}}) + "\n")
    except OSError:
        pass


def slank(antwoorden: list[dict]) -> list[dict]:
    """Laat weg wat niets toevoegt, zodat een lezend taalmodel minder te verwerken krijgt."""
    for x in antwoorden:
        if not x.get("niet_geantwoord"):
            x.pop("niet_geantwoord", None)
        for b in x.get("bronnen", []):
            if not b.get("uit_cache"):
                b.pop("uit_cache", None)
            if "kolommen" in b.get("bewijs", {}):  # elk record noemt zelf zijn nummer en pagina
                del b["bewijs"]
    return antwoorden


def _plat(x) -> str:
    """Eén waarde als tekst. Vervolgregels beginnen met `| `, zodat een bron geen eigen veld kan nabootsen."""
    if isinstance(x, bool):
        return "ja" if x else "nee"
    if x is None or x == "" or x == [] or x == {}:
        return "-"
    if isinstance(x, dict):
        return "; ".join(f"{k}={_plat(w)}" for k, w in x.items())
    if isinstance(x, list):
        return ", ".join(f"({_plat(w)})" if isinstance(w, (dict, list)) else _plat(w) for w in x)
    regels = ("".join(t if t.isprintable() else " " for t in r).rstrip() for r in str(x).splitlines())
    return "\n| ".join(r for r in regels if r) or "-"


def _tabel(naam: str, rijen: list[dict]) -> list[str]:
    """Zet records onder elkaar met de kolomnamen één keer. Een kolom die overal gelijk is, staat in de kop."""
    kolommen = list(dict.fromkeys(k for r in rijen for k in r))
    cel = [[_plat(r.get(k)).replace("\n| ", " ").replace("|", "/") for k in kolommen] for r in rijen]
    vast = [len({r[i] for r in cel}) == 1 for i in range(len(kolommen))]
    los = [i for i, v in enumerate(vast) if not v]
    kop = f"{naam}: {len(rijen)} rijen"
    if any(vast):
        kop += "; overal " + "; ".join(f"{k}={cel[0][i]}" for i, k in enumerate(kolommen) if vast[i])
    return [kop] + ([" | ".join([""] + [kolommen[i] for i in los]).strip()] +
                    [" | ".join([""] + [r[i] for i in los]).strip() for r in cel] if los else [])


def kortweg(antwoorden: list[dict]) -> str:
    """Hetzelfde antwoord als gewone tekst voor een taalmodel: zonder kolomnamen en tijden, met elke waarschuwing."""
    regels = []
    for x in antwoorden:
        regels.append(f"# {_plat(x['vraag'])} -> {x['status']}, {'zeker' if x['zeker'] else 'niet zeker'}")
        if x.get("reden"):
            regels.append("reden: " + _plat(x["reden"]))
        for b in x.get("bronnen", []):
            extra = ["niet zeker"] * (not b.get("zeker")) + ["verouderd"] * bool(b.get("verouderd")) + ["bron niet getest op deze computer"] * bool(b.get("ongetest"))
            datum = b.get("bron_datum") or (b.get("opgehaald_op") if b.get("uit_cache") else None)
            regels.append(f"[{b['bron']}] " + ", ".join([b["status"]] + extra + ([f"stand {_plat(datum)}"] if datum else [])) +
                          (f" {_plat(b['url'])}" if b.get("url") else ""))
            for k, w in b.get("velden", {}).items():
                if isinstance(w, list) and len(w) > 1 and all(isinstance(r, dict) for r in w):
                    regels += _tabel(k, w)
                else:
                    regels.append(f"{k}: {_plat(w)}")
            for k in ("reden", "ontbreekt", "let_op"):
                if b.get(k):
                    regels.append(f"{k}: " + (_plat(b[k]) if isinstance(b[k], str) else "; ".join(_plat(r) for r in b[k])))
    return "\n".join(regels)


def zelftest() -> list[dict]:
    """Stel elke bron een vraag met een bekend antwoord en bewaar de uitslag. Gebruikt geen oude cache."""
    stand = _zelftest_stand()
    try:
        sessie().cache.clear()
    except sqlite3.Error:
        pass
    bijzonder = {ema_tekorten: _test_tekorten, vies: _test_vies}
    uit: dict = {}

    def werk(functie, geval):
        def toets(a):
            if functie in bijzonder:
                return bijzonder[functie](a)
            functie(a, geval[0])
            return bool(geval[1](a.velden))
        uit[functie.__name__] = draai(functie, "", toets)
    draden = [threading.Thread(target=werk, args=x, daemon=True) for x in ZELFTEST.items()]
    for d in draden:
        d.start()
    eind = time.monotonic() + 60
    for d in draden:
        d.join(max(0, eind - time.monotonic()))
    regels = []
    for functie in ZELFTEST:
        n = functie.__name__
        r = uit.get(n, {"status": "onbekend", "reden": "niet klaar binnen 60 seconden", "geslaagd": False, "ms": 60000})
        regel = {"bron": n, "geslaagd": r["geslaagd"], "status": r["status"], "ms": r["ms"]}
        if not r["geslaagd"]:
            regel["reden"] = r.get("reden") or "antwoord klopt niet met het bekende antwoord"
        # Een storing wist een eerdere geslaagde test niet uit; een fout antwoord wel.
        if r["geslaagd"] or r["status"] != "onbekend" or "onverwachte vorm" in regel.get("reden", "") or n not in stand:
            stand[n] = {"geslaagd": r["geslaagd"], "op": iso(nu()), "reden": regel.get("reden")}
        regels.append(regel)
    tijdelijk = MAP / f"zelftest-{os.getpid()}.tmp"
    tijdelijk.write_text(json.dumps(stand, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tijdelijk, MAP / "zelftest.json")
    return regels


def _ruim_op():
    """Wis verlopen antwoorden; wacht niet op een programma dat het bestand vasthoudt."""
    def werk():
        try:
            sessie().cache.delete(expired=True)
        except sqlite3.Error:
            pass
    d = threading.Thread(target=werk, daemon=True)
    d.start()
    d.join(5)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Feiten uit openbare bronnen, zonder taalmodel.")
    p.add_argument("vraag", nargs="+", help='soort:waarde, of: soorten, ververs, zelftest; met spatie tussen aanhalingstekens')
    p.add_argument("--tijd", type=float, default=10, help="tijdslimiet in seconden voor alle vragen samen")
    p.add_argument("--mooi", action="store_true", help="met inspringing en accenten, voor mensen")
    vorm = p.add_mutually_exclusive_group()
    vorm.add_argument("--kort", action="store_true", help="gewone tekst in plaats van JSON; het kortst voor een taalmodel")
    vorm.add_argument("--alles", action="store_true", help="laat ook lege velden en kolomnamen zien")
    o = p.parse_args()
    if not 0 < o.tijd <= 600:
        p.error("--tijd moet tussen 0 en 600 seconden liggen")
    opdracht = o.vraag[0]
    if opdracht not in ("soorten", "ververs", "zelftest"):
        los = [x for x in o.vraag if ":" not in x]
        if los:
            p.error(f"{los[0]!r} heeft geen soort; zet een vraag met een spatie tussen aanhalingstekens, "
                    'zoals "koers:USD 2026-12-30"')
    MAP.mkdir(parents=True, exist_ok=True)
    code = 0
    if opdracht == "soorten":
        uit = {s: {"uitleg": u, "bronnen": [f.__name__ for f in b]} for s, (u, _, b) in SOORTEN.items()}
    elif opdracht == "ververs":
        with ThreadPoolExecutor(len(TABELLEN)) as groep:
            uit = list(groep.map(lambda n: ververs(n, forceer="alles" in o.vraag), TABELLEN))
        _ruim_op()
        code = int(any(x["uitkomst"] == "mislukt" for x in uit))
    elif opdracht == "zelftest":
        uit = zelftest()
        code = int(not all(x["geslaagd"] for x in uit))
    else:
        uit = vraag(o.vraag, o.tijd)
        logboek(uit)
        code = 2 if all(x["status"] == "foute_invoer" for x in uit) else 0
        if o.kort:
            tekst = kortweg(uit)
            print(tekst if o.mooi else tekst.encode("ascii", "backslashreplace").decode())
            sys.stdout.flush()
            return code
        uit = uit if o.alles else slank(uit)
    # Zonder --mooi alleen ASCII: Windows PowerShell leest andere tekens vaak verkeerd in.
    print(json.dumps(uit, ensure_ascii=not o.mooi, indent=1 if o.mooi else None))
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
