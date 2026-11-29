#!/usr/bin/env python3
"""GEO Video clipping: van eigen opnames naar korte clips, binnen de locks.

Stappen (elk een subcommando):
  analyse     meet elk bronbestand: shots, scherpte, belichting, schudden
  kies        kiest per shot het beste stuk en keurt onbruikbare shots af
  render      knipt en snijdt bij naar 9:16, 1:1 en 16:9, met duimnagels;
              clips met tekst krijgen via HyperFrames een titel-overlay
  goedkeuren  menselijke goedkeuring per clip, met bevestiging van de locks
  afkeuren    menselijke afkeuring per clip
  oplever     levert alleen goedgekeurde, ongewijzigde clips op, met receipt
  controleer  rekent de hashes in een clip-receipt na

De tool knipt en snijdt bij en zet er hooguit tekst overheen. Er wordt geen
beeld gegenereerd of aangepast, dus wat in een clip staat, staat ook in de
eigen opname. Nodig: ffmpeg, ffprobe en numpy; voor tekst ook Node.js 22 en
`npm install` in deze map (HyperFrames). Geen netwerk tijdens het werk.
"""
import argparse
import datetime
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import numpy as np

HIER = pathlib.Path(__file__).resolve().parent
STANDAARD_LETTERTYPE = HIER.parent.parent / "vendor" / "fonts" / "SpaceGrotesk-normal-latin.woff2"
# Belofte op de bewijspagina: "Wij claimen nooit dat AI-beelden met een drone
# zijn gefilmd." Eigen opnames zijn telefoonbeelden, dus deze woorden horen
# niet in een overlay.
VERBODEN_WOORDEN = ("drone", "luchtopname", "luchtbeeld", "luchtfoto")
HF_OMGEVING = {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1",
               "HYPERFRAMES_NO_UPDATE_CHECK": "1", "HYPERFRAMES_SKIP_SKILLS": "1"}
SAMPLE_BREEDTE = 160
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts"}
CATEGORIEEN = {"gevel", "entree", "omgeving", "signage", "parkeren", "interieur"}
LOCKS = ["gevel-footprint", "entreelocatie", "signage", "parkeer-layout", "kleuren"]
FORMATEN = {
    "9x16": (9, 16, 1080, 1920),
    "1x1": (1, 1, 1080, 1080),
    "16x9": (16, 9, 1920, 1080),
}
KADERKLEUR = {"9x16": "red", "1x1": "yellow", "16x9": "cyan"}


# ---------- hulpfuncties ----------

def fout(msg):
    print(f"FOUT: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd, binary=False, env=None):
    res = subprocess.run(cmd, capture_output=True, env=env, stdin=subprocess.DEVNULL)
    if res.returncode != 0:
        fout(f"{cmd[0]} mislukte: {res.stderr.decode(errors='replace').strip()[-800:]}")
    return res.stdout if binary else res.stdout.decode()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


def lees_json(path):
    path = pathlib.Path(path)
    if not path.exists():
        fout(f"{path} ontbreekt; draai eerst de vorige stap")
    return json.loads(path.read_text(encoding="utf-8"))


def schrijf_json(path, data):
    pathlib.Path(path).write_text(
        json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def even(x):
    return max(2, int(round(x / 2.0)) * 2)


def tc(sec):
    m, s = divmod(sec, 60)
    return f"{int(m):02d}:{s:05.2f}"


def categorie(naam):
    stam = pathlib.Path(naam).stem.lower()
    for sep in ("_", "-", " "):
        stam = stam.split(sep)[0]
    return stam if stam in CATEGORIEEN else "onbekend"


def probe(path):
    data = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json",
                           "-show_streams", "-show_format", str(path)]))
    v = next((s for s in data["streams"] if s.get("codec_type") == "video"), None)
    if v is None:
        fout(f"{path} bevat geen videostroom")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []):
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "rotate" in v.get("tags", {}):
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:  # ffmpeg draait automatisch; dit is de weergave
        w, h = h, w
    dur = float(v.get("duration") or data["format"].get("duration") or 0)
    num, den = (v.get("avg_frame_rate") or "0/1").split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    return {"breedte": w, "hoogte": h, "duur": round(dur, 3), "fps": round(fps, 3),
            "rotatie": rot}


# ---------- analyse ----------

def fasecorrelatie(a, b, venster):
    fa = np.fft.fft2(a * venster)
    fb = np.fft.fft2(b * venster)
    r = fa * np.conj(fb)
    r /= np.abs(r) + 1e-9
    c = np.abs(np.fft.ifft2(r))
    dy, dx = np.unravel_index(int(np.argmax(c)), c.shape)
    hgt, br = c.shape
    if dy > hgt // 2:
        dy -= hgt
    if dx > br // 2:
        dx -= br
    return float(dx), float(dy)


def meet_bestand(path, info, fps):
    W = SAMPLE_BREEDTE
    H = even(info["hoogte"] * W / info["breedte"])
    raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
               f"fps={fps},scale={W}:{H}:flags=area,format=gray",
               "-f", "rawvideo", "-"], binary=True)
    n = len(raw) // (W * H)
    if n < 2:
        fout(f"{path} is te kort om te meten")
    frames = np.frombuffer(raw[: n * W * H], dtype=np.uint8).reshape(n, H, W)
    venster = np.outer(np.hanning(H), np.hanning(W))
    rijen = []
    vorig = None
    for i in range(n):
        g = frames[i].astype(np.float64)
        lap = (4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1]
               - g[1:-1, :-2] - g[1:-1, 2:])
        rij = {
            "t": round(i / fps, 3),
            "scherpte": round(float(lap.var()), 3),
            "luma": round(float(g.mean() / 255.0), 4),
            "geclipt": round(float(((g <= 8) | (g >= 247)).mean()), 4),
            "verschil": 0.0, "dx": 0.0, "dy": 0.0,
        }
        if vorig is not None:
            rij["verschil"] = round(float(np.abs(g - vorig).mean() / 255.0), 4)
            rij["dx"], rij["dy"] = fasecorrelatie(g, vorig, venster)
        rijen.append(rij)
        vorig = g
    return rijen


def cmd_analyse(a):
    bron = pathlib.Path(a.bron)
    werk = pathlib.Path(a.werk)
    werk.mkdir(parents=True, exist_ok=True)
    paden = sorted(p for p in bron.iterdir() if p.suffix.lower() in VIDEO_EXT)
    if not paden:
        fout(f"geen video's gevonden in {bron}")
    bestanden = []
    for p in paden:
        info = probe(p)
        print(f"meten: {p.name} ({info['breedte']}x{info['hoogte']}, {info['duur']} s)")
        metingen = meet_bestand(p, info, a.fps)
        shots, start = [], 0
        for i in range(1, len(metingen)):
            if metingen[i]["verschil"] > a.knip_drempel:
                shots.append([start, i - 1])
                start = i
        shots.append([start, len(metingen) - 1])
        bestanden.append({
            "naam": p.name, "pad": str(p.resolve()), "sha256": sha256(p),
            "categorie": categorie(p.name), **info,
            "shots": shots, "metingen": metingen,
        })
    schrijf_json(werk / "analyse.json", {
        "schema": "duesight.geo_clip_analyse.v1",
        "instellingen": {"fps": a.fps, "knip_drempel": a.knip_drempel,
                         "sample_breedte": SAMPLE_BREEDTE},
        "bestanden": bestanden,
    })
    n_shots = sum(len(b["shots"]) for b in bestanden)
    print(f"OK: {len(bestanden)} bestanden, {n_shots} shots -> {werk / 'analyse.json'}")


# ---------- kies (poort Check) ----------

def venster_scores(m, ref_scherpte, inst):
    scherp = float(np.median([x["scherpte"] for x in m]))
    v = np.array([[x["dx"], x["dy"]] for x in m[1:]])
    jitter = float(np.abs(np.diff(v, axis=0)).sum(axis=1).mean()) if len(v) > 2 else 0.0
    slecht = [x for x in m if x["luma"] < inst["luma_min"] or x["luma"] > inst["luma_max"]
              or x["geclipt"] > inst["geclipt_max"]]
    belichting = len(slecht) / len(m)
    scherp_rel = min(1.0, scherp / ref_scherpte) if ref_scherpte > 0 else 0.0
    score = scherp_rel - 0.6 * min(1.0, jitter / inst["jitter_max"]) - belichting
    redenen = []
    if scherp_rel < inst["scherpte_min"]:
        redenen.append(f"onscherp ({scherp_rel:.2f} van de projectreferentie)")
    if jitter > inst["jitter_max"]:
        redenen.append(f"schudt ({jitter:.1f} px schok per meting)")
    if belichting > inst["belichting_max"]:
        redenen.append(f"belichting ({belichting:.0%} te donker, te licht of uitgebeten)")
    return {"score": round(score, 4), "scherpte_rel": round(scherp_rel, 3),
            "jitter": round(jitter, 3), "belichting_fout": round(belichting, 3),
            "redenen": redenen}


def cmd_kies(a):
    werk = pathlib.Path(a.werk)
    an = lees_json(werk / "analyse.json")
    fps = an["instellingen"]["fps"]
    inst = {"scherpte_min": a.scherpte_min, "jitter_max": a.jitter_max,
            "belichting_max": a.belichting_max, "luma_min": 0.12, "luma_max": 0.90,
            "geclipt_max": 0.25}
    alle = [x["scherpte"] for b in an["bestanden"] for x in b["metingen"]]
    ref = float(np.percentile(alle, 90))
    L = max(3, int(round(a.duur * fps)))
    kandidaten, afgekeurd = [], []
    for b in an["bestanden"]:
        for s0, s1 in b["shots"]:
            m = b["metingen"][s0:s1 + 1]
            if len(m) < L:
                afgekeurd.append({"bron": b["naam"], "van": m[0]["t"], "tot": m[-1]["t"],
                                  "redenen": [f"shot korter dan {a.duur} s"]})
                continue
            vensters = []
            for i in range(0, len(m) - L + 1):
                sc = venster_scores(m[i:i + L], ref, inst)
                vensters.append((sc["score"], -i, i, sc))
            goed = [v for v in vensters if not v[3]["redenen"]]
            if not goed:
                beste = max(vensters)
                afgekeurd.append({"bron": b["naam"], "van": m[0]["t"], "tot": m[-1]["t"],
                                  "redenen": beste[3]["redenen"]})
                continue
            gekozen = []
            for v in sorted(goed, reverse=True):
                if len(gekozen) >= a.per_shot:
                    break
                if all(abs(v[2] - g[2]) >= L for g in gekozen):
                    gekozen.append(v)
            for _, _, i, sc in gekozen:
                start = m[i]["t"]
                kandidaten.append({
                    "bron": b["naam"], "categorie": b["categorie"],
                    "start": start, "duur": round(min(a.duur, b["duur"] - start), 3),
                    "scores": {k: sc[k] for k in ("score", "scherpte_rel", "jitter",
                                                  "belichting_fout")},
                    "uitsnede": {f: {"x": 0.5, "y": 0.5} for f in FORMATEN},
                    "tekst": {"titel": "", "onderschrift": ""},
                })
    kandidaten.sort(key=lambda k: (-k["scores"]["score"], k["bron"], k["start"]))
    weg = kandidaten[a.max:]
    kandidaten = sorted(kandidaten[:a.max], key=lambda k: (k["bron"], k["start"]))
    for n, k in enumerate(kandidaten, 1):
        k["id"] = f"c{n:02d}"
    schrijf_json(werk / "kandidaten.json", {
        "schema": "duesight.geo_clip_kandidaten.v1",
        "instellingen": {"duur": a.duur, "max": a.max, "per_shot": a.per_shot,
                         "scherpte_referentie": round(ref, 3), **inst},
        "kandidaten": kandidaten,
        "afgekeurd": afgekeurd,
        "buiten_maximum": len(weg),
    })
    print(f"OK: {len(kandidaten)} kandidaten, {len(afgekeurd)} shots afgekeurd"
          + (f", {len(weg)} goede stukken vielen buiten --max {a.max}" if weg else ""))
    for x in afgekeurd:
        print(f"  afgekeurd: {x['bron']} {tc(x['van'])}-{tc(x['tot'])}: {'; '.join(x['redenen'])}")


# ---------- render (poort Produce) ----------

def uitsnede(W, H, fmt, cx, cy):
    aw, ah, tw, th = FORMATEN[fmt]
    if W * ah > H * aw:
        ch, cw = H, even(H * aw / ah)
    else:
        cw, ch = W, even(W * ah / aw)
    cw, ch = min(cw, W - W % 2), min(ch, H - H % 2)
    x = int(round((W - cw) * min(1, max(0, cx))))
    y = int(round((H - ch) * min(1, max(0, cy))))
    s = min(1.0, tw / cw, th / ch)
    return {"w": cw, "h": ch, "x": x, "y": y, "uit_w": even(cw * s), "uit_h": even(ch * s),
            "lage_resolutie": cw * s < 0.66 * tw}


def tekst_van(k):
    t = k.get("tekst") or {}
    return {"titel": (t.get("titel") or "").strip(),
            "onderschrift": (t.get("onderschrift") or "").strip()}


def controleer_tekst(cid, tekst):
    for veld, waarde in tekst.items():
        for woord in VERBODEN_WOORDEN:
            if re.search(woord, waarde, flags=re.IGNORECASE):
                fout(f"{cid} {veld} bevat '{woord}': eigen opnames zijn geen drone- "
                     "of luchtbeelden; pas de tekst in kandidaten.json aan")
        if veld == "titel" and len(waarde) > 48:
            fout(f"{cid} titel is {len(waarde)} tekens; houd hem onder 48")
        if veld == "onderschrift" and len(waarde) > 90:
            fout(f"{cid} onderschrift is {len(waarde)} tekens; houd het onder 90")


def hyperframes_cmd():
    for naam in ("hyperframes", "hyperframes.cmd"):
        p = HIER / "node_modules" / ".bin" / naam
        if p.exists():
            return str(p)
    fout(f"HyperFrames ontbreekt; draai 'npm install' in {HIER} (Node.js 22 of nieuwer)")


def hyperframes_versie():
    p = HIER / "node_modules" / "hyperframes" / "package.json"
    return json.loads(p.read_text())["version"] if p.exists() else None


def gsap_pad():
    kandidaten = sorted(
        (HIER / "node_modules" / "hyperframes" / "dist" / "vendor" / "npm").glob(
            "gsap@*/dist/gsap.min.js"),
        key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.parent.parent.name)))
    if not kandidaten:
        fout("gsap.min.js niet gevonden in het HyperFrames-pakket")
    return kandidaten[-1]


def compositie_html(w, h, f, duur, tekst, lettertype):
    """Een HyperFrames-compositie: de geknipte clip met tekst eroverheen."""
    e = html.escape
    m = min(w, h)
    titel_px, onder_px, rand = round(m * 0.08), round(m * 0.042), round(m * 0.066)
    # 9:16 heeft onderin de knoppen en bijschriften van TikTok en Reels.
    onder = round(h * 0.18) if f == "9x16" else round(h * 0.08)
    font_face = (f'@font-face{{font-family:"GEO";src:url("lettertype.woff2") '
                 f'format("woff2");font-weight:300 700}}' if lettertype else "")
    lagen, anim = [], []
    if tekst["titel"]:
        lagen.append(f'<h1 id="titel">{e(tekst["titel"])}</h1>')
        anim.append('tl.from("#titel",{opacity:0,y:24,duration:0.6,ease:"power3.out"},0.3);')
    if tekst["onderschrift"]:
        lagen.append(f'<p id="onder">{e(tekst["onderschrift"])}</p>')
        anim.append('tl.from("#onder",{opacity:0,y:16,duration:0.5,ease:"power3.out"},0.55);')
    anim.append(f'tl.to("#tekst",{{opacity:0,duration:0.4}},{max(0.0, duur - 0.45):.3f});')
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="UTF-8">
<meta name="viewport" content="width={w}, height={h}">
<script src="gsap.min.js"></script>
<style>
{font_face}
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{w}px;height:{h}px;overflow:hidden;background:#06080f}}
#root{{position:relative;width:100%;height:100%;font-family:"GEO",system-ui,sans-serif}}
#bg{{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}}
#tekst{{position:absolute;left:{rand}px;right:{rand}px;bottom:{onder}px;color:#fff;
  text-shadow:0 2px 18px rgba(0,0,0,.6)}}
#titel{{font-size:{titel_px}px;font-weight:600;line-height:1.05;letter-spacing:-0.01em}}
#onder{{margin-top:{round(m * 0.02)}px;font-size:{onder_px}px;font-weight:400;line-height:1.25;
  opacity:.92}}
</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{duur}"
     data-width="{w}" data-height="{h}">
  <video id="bg" class="clip" src="clip.mp4" muted playsinline
         data-start="0" data-duration="{duur}"></video>
  <div id="tekst" class="clip" data-start="0" data-duration="{duur}">{''.join(lagen)}</div>
</div>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
{''.join(anim)}
window.__timelines["main"] = tl;
</script></body></html>
"""


def ffmpeg_knip(b, k, u, doel, keyframes=False):
    extra = ["-g", str(max(1, round(b["fps"] or 30)))] if keyframes else []
    run(["ffmpeg", "-v", "error", "-y", "-ss", str(k["start"]), "-i", b["pad"],
         "-t", str(k["duur"]), "-vf",
         f"crop={u['w']}:{u['h']}:{u['x']}:{u['y']},"
         f"scale={u['uit_w']}:{u['uit_h']}:flags=lanczos,format=yuv420p",
         "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "20", *extra,
         "-threads", "1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
         "-map_metadata", "-1", "-map_chapters", "-1",
         "-movflags", "+faststart", str(doel)])


def render_overlay(werk, b, k, f, u, tekst, doel, lettertype, browser):
    map_ = werk / "overlay" / f"{k['id']}_{f}"
    if map_.exists():
        shutil.rmtree(map_)
    map_.mkdir(parents=True)
    ffmpeg_knip(b, k, u, map_ / "clip.mp4", keyframes=True)
    shutil.copyfile(gsap_pad(), map_ / "gsap.min.js")
    if lettertype:
        shutil.copyfile(lettertype, map_ / "lettertype.woff2")
    (map_ / "index.html").write_text(
        compositie_html(u["uit_w"], u["uit_h"], f, k["duur"], tekst, lettertype),
        encoding="utf-8")
    env = {**os.environ, **HF_OMGEVING}
    if browser:
        env["HYPERFRAMES_BROWSER_PATH"] = browser
    run([hyperframes_cmd(), "render", str(map_), "-o", str(doel.resolve()),
         "--fps", str(round(b["fps"] or 30)), "--crf", "18", "--workers", "1",
         "--quiet"], env=env)


def cmd_render(a):
    werk = pathlib.Path(a.werk)
    an = lees_json(werk / "analyse.json")
    kd = lees_json(werk / "kandidaten.json")
    bronnen = {b["naam"]: b for b in an["bestanden"]}
    (werk / "clips").mkdir(exist_ok=True)
    (werk / "duimnagels").mkdir(exist_ok=True)
    formaten = a.formaten.split(",")
    for f in formaten:
        if f not in FORMATEN:
            fout(f"onbekend formaat {f}; kies uit {', '.join(FORMATEN)}")
    lettertype = pathlib.Path(a.lettertype) if a.lettertype else STANDAARD_LETTERTYPE
    if not lettertype.is_file():
        lettertype = None
    for k in kd["kandidaten"]:  # eerst alle teksten controleren, dan pas renderen
        controleer_tekst(k["id"], tekst_van(k))
    met_tekst = [k["id"] for k in kd["kandidaten"] if any(tekst_van(k).values())]
    if met_tekst:
        hyperframes_cmd()
        if lettertype is None:
            print("let op: lettertype niet gevonden; tekst valt terug op een systeemlettertype")
    gerenderd = {}
    for k in kd["kandidaten"]:
        b = bronnen[k["bron"]]
        W, H = b["breedte"], b["hoogte"]
        tekst = tekst_van(k)
        uit = {}
        for f in formaten:
            u = uitsnede(W, H, f, k["uitsnede"][f]["x"], k["uitsnede"][f]["y"])
            doel = werk / "clips" / f"{k['id']}_{f}.mp4"
            if any(tekst.values()):
                render_overlay(werk, b, k, f, u, tekst, doel, lettertype, a.browser)
            else:
                ffmpeg_knip(b, k, u, doel)
            uit[f] = {"bestand": f"clips/{doel.name}", "sha256": sha256(doel),
                      "uitsnede": u}
        # duimnagel: volledig bronbeeld met de uitsnedes als kaders
        sch = 480 / W
        kaders = ",".join(
            f"drawbox=x={int(v['uitsnede']['x'] * sch)}:y={int(v['uitsnede']['y'] * sch)}"
            f":w={int(v['uitsnede']['w'] * sch)}:h={int(v['uitsnede']['h'] * sch)}"
            f":color={KADERKLEUR[f]}:t=3" for f, v in uit.items())
        duim = werk / "duimnagels" / f"{k['id']}.png"
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(k["start"] + k["duur"] / 2),
             "-i", b["pad"], "-frames:v", "1", "-vf", f"scale=480:-2,{kaders}",
             "-fflags", "+bitexact", str(duim)])
        gerenderd[k["id"]] = {"formaten": uit, "duimnagel": f"duimnagels/{duim.name}",
                              "tekst": tekst}
        if any(tekst.values()):
            # voorbeeld van de eindclip met tekst, op het moment dat alles in beeld is
            f0 = formaten[0]
            vb = werk / "duimnagels" / f"{k['id']}_tekst.png"
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{min(1.5, k['duur'] * 0.6):.3f}",
                 "-i", str(werk / uit[f0]["bestand"]), "-frames:v", "1",
                 "-vf", "scale=480:-2", "-fflags", "+bitexact", str(vb)])
            gerenderd[k["id"]]["tekstvoorbeeld"] = f"duimnagels/{vb.name}"
        print(f"gerenderd: {k['id']} ({k['bron']} {tc(k['start'])}, {', '.join(uit)}"
              + (", met tekst" if any(tekst.values()) else "") + ")")
    schrijf_json(werk / "render.json", {"schema": "duesight.geo_clip_render.v1",
                                        "overlay": ({"hyperframes": hyperframes_versie()}
                                                    if met_tekst else None),
                                        "clips": gerenderd})
    review = werk / "review.json"
    rv = lees_json(review) if review.exists() else {"clips": {}}
    for cid in gerenderd:
        rv["clips"].setdefault(cid, {"status": "concept", "spoor": []})
    schrijf_json(review, rv)
    schrijf_review_html(werk, kd, gerenderd, rv)
    print(f"OK: {len(gerenderd)} clips; bekijk {werk / 'review.html'}")


def schrijf_review_html(werk, kd, gerenderd, rv):
    e = html.escape
    kaarten = []
    for k in kd["kandidaten"]:
        r = gerenderd.get(k["id"])
        if not r:
            continue
        st = rv["clips"].get(k["id"], {}).get("status", "concept")
        links = " · ".join(
            f'<a href="{e(v["bestand"])}">{e(f)}</a> {v["uitsnede"]["uit_w"]}×'
            f'{v["uitsnede"]["uit_h"]}'
            + (' <b class="let">lage resolutie</b>' if v["uitsnede"]["lage_resolutie"] else "")
            for f, v in r["formaten"].items())
        s = k["scores"]
        t = r.get("tekst") or {}
        tekstblok = ""
        if any(t.values()):
            tekstblok = (f'<img src="{e(r["tekstvoorbeeld"])}" alt="eindclip met tekst">'
                         f'<p class="tekst"><b>Tekst:</b> {e(t.get("titel", ""))}'
                         + (f' — {e(t["onderschrift"])}' if t.get("onderschrift") else "")
                         + ' <span class="klein">(klopt dit, en is het geen belofte die '
                         'het beeld niet waarmaakt?)</span></p>')
        kaarten.append(f"""
<article class="kaart {e(st)}">
  <img src="{e(r['duimnagel'])}" alt="bronbeeld {e(k['id'])} met uitsnedes">
  {tekstblok}
  <h2>{e(k['id'])} · {e(k['categorie'])} <span class="st">{e(st)}</span></h2>
  <p>{e(k['bron'])}, {tc(k['start'])} – {tc(k['start'] + k['duur'])}</p>
  <p class="klein">score {s['score']:.2f} · scherpte {s['scherpte_rel']:.2f} ·
     schok {s['jitter']:.2f} px · belichting {s['belichting_fout']:.0%}</p>
  <p>{links}</p>
</article>""")
    afg = "".join(f"<li>{e(x['bron'])} {tc(x['van'])}–{tc(x['tot'])}: "
                  f"{e('; '.join(x['redenen']))}</li>" for x in kd["afgekeurd"])
    locks = "".join(f"<li>{e(lk)}</li>" for lk in LOCKS)
    pagina = f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GEO Video clipreview</title>
<style>
:root{{--bg:#f6f6f4;--fg:#15171c;--rand:#d5d6da;--kaart:#fff;--zacht:#5b5f6a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0d0f14;--fg:#e8e9ec;--rand:#2a2e38;--kaart:#161a22;--zacht:#9aa0ad}}}}
body{{margin:0;padding:16px;font:15px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}}
main{{max-width:1100px;margin:auto}}
.raster{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}}
.kaart{{background:var(--kaart);border:1px solid var(--rand);border-radius:10px;padding:12px}}
.kaart img{{width:100%;border-radius:6px;margin-bottom:6px}}
.tekst{{border-left:3px solid #3b82f6;padding-left:8px}}
.kaart h2{{font-size:17px;margin:8px 0 4px}}
.st{{font-size:12px;padding:2px 8px;border-radius:99px;border:1px solid var(--rand)}}
.goedgekeurd .st{{background:#1f7a3a;color:#fff}} .afgekeurd .st{{background:#9b2c2c;color:#fff}}
.klein{{color:var(--zacht);font-size:13px}} .let{{color:#c2410c}}
code{{background:var(--kaart);border:1px solid var(--rand);padding:1px 5px;border-radius:4px}}
</style></head><body><main>
<h1>Clipreview</h1>
<p>Kaders op het bronbeeld: <b style="color:red">9:16</b>, <b style="color:#b59a00">1:1</b>,
<b style="color:#0891b2">16:9</b>. Controleer per clip of de uitsnede deze locks niet
misleidend wegsnijdt of verandert:</p><ul>{locks}</ul>
<p>Goedkeuren: <code>geo_clip.py goedkeuren WERKMAP --clip c01 --door NAAM --locks-bevestigd</code>.
Uitsnede verschuiven: pas <code>uitsnede</code> in <code>kandidaten.json</code> aan (0 = links/boven,
1 = rechts/onder) en draai <code>render</code> opnieuw. Tekst toevoegen: vul <code>tekst</code>
(<code>titel</code>, <code>onderschrift</code>) in <code>kandidaten.json</code> en draai
<code>render</code> opnieuw. Een goedkeuring geldt ook voor de tekst in de clip.</p>
<div class="raster">{''.join(kaarten)}</div>
<h2>Afgekeurd bij de controle</h2><ul>{afg or '<li>geen</li>'}</ul>
</main></body></html>
"""
    (werk / "review.html").write_text(pagina, encoding="utf-8")


# ---------- goedkeuren / afkeuren (poort Review) ----------

def oordeel(a, status):
    werk = pathlib.Path(a.werk)
    rv = lees_json(werk / "review.json")
    rd = lees_json(werk / "render.json")
    if a.clip not in rd["clips"]:
        fout(f"clip {a.clip} is niet gerenderd")
    formaten = (a.formaten.split(",") if a.formaten else list(rd["clips"][a.clip]["formaten"]))
    for f in formaten:
        if f not in rd["clips"][a.clip]["formaten"]:
            fout(f"clip {a.clip} heeft geen formaat {f}")
    if status == "goedgekeurd" and not a.locks_bevestigd:
        fout("goedkeuren vraagt --locks-bevestigd: bevestig dat de uitsnede "
             + ", ".join(LOCKS) + " niet misleidend wegsnijdt of verandert")
    regel = {
        "actie": status, "door": a.door, "opmerking": a.opmerking or "",
        "wanneer": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if status == "goedgekeurd":
        regel["locks_bevestigd"] = LOCKS
        regel["formaten"] = {f: rd["clips"][a.clip]["formaten"][f]["sha256"] for f in formaten}
    c = rv["clips"].setdefault(a.clip, {"status": "concept", "spoor": []})
    c["status"] = status
    c["spoor"].append(regel)
    schrijf_json(werk / "review.json", rv)
    kd = lees_json(werk / "kandidaten.json")
    schrijf_review_html(werk, kd, rd["clips"], rv)
    print(f"OK: {a.clip} {status} door {a.door}")


# ---------- oplever en controleer ----------

def cmd_oplever(a):
    werk = pathlib.Path(a.werk)
    an = lees_json(werk / "analyse.json")
    kd = lees_json(werk / "kandidaten.json")
    rv = lees_json(werk / "review.json")
    rd = lees_json(werk / "render.json")
    uit = werk / "oplevering"
    if uit.exists():
        shutil.rmtree(uit)
    uit.mkdir()
    bron_hash = {b["naam"]: b["sha256"] for b in an["bestanden"]}
    artifacts, clips, problemen = {}, [], []
    for k in kd["kandidaten"]:
        c = rv["clips"].get(k["id"])
        if not c or c["status"] != "goedgekeurd":
            continue
        akkoord = c["spoor"][-1]
        for f, h_akkoord in sorted(akkoord["formaten"].items()):
            pad = werk / "clips" / f"{k['id']}_{f}.mp4"
            if not pad.exists() or sha256(pad) != h_akkoord:
                problemen.append(f"{k['id']} {f}: gewijzigd na goedkeuring; opnieuw beoordelen")
                continue
            naam = f"{k['id']}_{f}.mp4"
            shutil.copyfile(pad, uit / naam)
            artifacts[naam] = h_akkoord
        clips.append({"id": k["id"], "bron": k["bron"], "bron_sha256": bron_hash[k["bron"]],
                      "categorie": k["categorie"], "start": k["start"], "duur": k["duur"],
                      "goedgekeurd_door": akkoord["door"], "goedgekeurd_op": akkoord["wanneer"],
                      "locks_bevestigd": akkoord["locks_bevestigd"],
                      "tekst": rd["clips"].get(k["id"], {}).get("tekst")
                               or {"titel": "", "onderschrift": ""},
                      "formaten": sorted(akkoord["formaten"])})
    if problemen:
        shutil.rmtree(uit)
        fout("niets opgeleverd:\n  " + "\n  ".join(problemen))
    if not clips:
        shutil.rmtree(uit)
        fout("geen goedgekeurde clips; keur eerst clips goed")
    schrijf_json(uit / "clip_receipt.json", {
        "schema": "duesight.geo_clip_receipt.v1",
        "werkwijze": ("alleen knippen en bijsnijden van eigen opnames, eventueel met "
                      "tekst erover; geen gegenereerd beeld"),
        "overlay": rd.get("overlay"),
        "artifacts": artifacts, "clips": clips,
    })
    print(f"OK: {len(artifacts)} bestanden van {len(clips)} clips -> {uit}")


def cmd_controleer(a):
    map_ = pathlib.Path(a.map)
    r = lees_json(map_ / "clip_receipt.json")
    fouten = [n for n, h in sorted(r["artifacts"].items())
              if not (map_ / n).is_file() or sha256(map_ / n) != h]
    for n in fouten:
        print(f"FOUT  {n}: ontbreekt of hash wijkt af")
    print(f"{'FOUT' if fouten else 'OK'}: {len(r['artifacts']) - len(fouten)}/"
          f"{len(r['artifacts'])} hashes kloppen")
    sys.exit(1 if fouten else 0)


# ---------- CLI ----------

def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="stap", required=True)

    s = sub.add_parser("analyse", help="meet de bronbestanden")
    s.add_argument("bron", help="map met eigen opnames")
    s.add_argument("werk", help="werkmap voor tussenresultaten")
    s.add_argument("--fps", type=float, default=4.0, help="metingen per seconde (4)")
    s.add_argument("--knip-drempel", type=float, default=0.25,
                   help="beeldverschil waarboven een nieuw shot begint (0.25)")
    s.set_defaults(fn=cmd_analyse)

    s = sub.add_parser("kies", help="kies de beste stukken, keur onbruikbare shots af")
    s.add_argument("werk")
    s.add_argument("--duur", type=float, default=5.0, help="cliplengte in seconden (5)")
    s.add_argument("--max", type=int, default=12, help="maximaal aantal clips (12)")
    s.add_argument("--per-shot", type=int, default=1, help="clips per shot (1)")
    s.add_argument("--scherpte-min", type=float, default=0.35,
                   help="minimale scherpte t.o.v. de projectreferentie (0.35)")
    s.add_argument("--jitter-max", type=float, default=3.0,
                   help="maximale schok in px per meting op 160 px breed (3.0)")
    s.add_argument("--belichting-max", type=float, default=0.3,
                   help="maximaal aandeel slecht belichte metingen (0.3)")
    s.set_defaults(fn=cmd_kies)

    s = sub.add_parser("render", help="knip en snijd bij, maak duimnagels en review.html")
    s.add_argument("werk")
    s.add_argument("--formaten", default="9x16,1x1,16x9")
    s.add_argument("--lettertype", help="woff2 voor tekst (standaard Space Grotesk van de site)")
    s.add_argument("--browser", default=os.environ.get("HYPERFRAMES_BROWSER_PATH"),
                   help="Chrome of Chromium voor HyperFrames (standaard: wat HyperFrames zelf kiest)")
    s.set_defaults(fn=cmd_render)

    for naam, status in (("goedkeuren", "goedgekeurd"), ("afkeuren", "afgekeurd")):
        s = sub.add_parser(naam, help=f"menselijk oordeel: {status}")
        s.add_argument("werk")
        s.add_argument("--clip", required=True)
        s.add_argument("--door", required=True, help="naam van de beoordelaar")
        s.add_argument("--formaten", help="alleen deze formaten (standaard alle)")
        s.add_argument("--opmerking")
        if naam == "goedkeuren":
            s.add_argument("--locks-bevestigd", action="store_true")
        s.set_defaults(fn=lambda a, st=status: oordeel(a, st), locks_bevestigd=False)

    s = sub.add_parser("oplever", help="lever goedgekeurde clips op met receipt")
    s.add_argument("werk")
    s.set_defaults(fn=cmd_oplever)

    s = sub.add_parser("controleer", help="reken een clip-receipt na")
    s.add_argument("map")
    s.set_defaults(fn=cmd_controleer)

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
