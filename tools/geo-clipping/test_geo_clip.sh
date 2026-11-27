#!/usr/bin/env bash
# Proef van de hele keten op synthetische beelden:
# scherp/onscherp, schudden/rustig pannen, te donker, een harde knip,
# een staande telefoonopname met rotatie, en de poortregels.
set -euo pipefail
HIER="$(cd "$(dirname "$0")" && pwd)"
TOOL="python3 $HIER/geo_clip.py"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bron"
ff() { ffmpeg -v error -y "$@"; }

# Een stilstaande "scène" waar een virtuele camera overheen beweegt, met sensorruis.
ff -f lavfi -i "testsrc2=s=1600x1000:d=1" -frames:v 1 "$T/scene.png"
ff -f lavfi -i "testsrc2=s=1600x1000:d=1" -frames:v 1 -vf "hue=h=140,hflip" "$T/scene2.png"
cam() {  # cam <scene> <duur> <x-expr> <y-expr> <extra filter> <uit>
  ff -loop 1 -framerate 30 -t "$2" -i "$1" \
     -vf "crop=1280:720:x='$3':y='$4',noise=alls=8:allf=t,$5,format=yuv420p" \
     -c:v libx264 -crf 20 "$6"
}
# gevel: 6 s scherp en stil, daarna 4 s onscherp
cam "$T/scene.png" 10 160 140 "boxblur=luma_radius=12:luma_power=3:enable='gte(t,6)'" "$T/bron/gevel_01.mp4"
# entree: 5 s schudden, daarna 5 s rustig pannen
cam "$T/scene.png" 10 "if(lt(t,5),160+33*sin(t*23)*sin(t*7),160+(t-5)*20)" \
    "if(lt(t,5),140+33*cos(t*29),140)" "null" "$T/bron/entree_01.mp4"
# omgeving: 5 s te donker, dan een harde knip naar een andere scène
cam "$T/scene.png" 5 160 140 "eq=brightness=-0.75" "$T/donker.mp4"
cam "$T/scene2.png" 6 "130+t*10" 140 "null" "$T/licht.mp4"
ff -i "$T/donker.mp4" -i "$T/licht.mp4" -filter_complex "[0:v][1:v]concat=n=2:v=1[v]" \
   -map "[v]" -c:v libx264 -pix_fmt yuv420p "$T/bron/omgeving_01.mp4"
# staande telefoonopname: opgeslagen liggend, met rotatie-metadata
cam "$T/scene.png" 7 160 140 "null" "$T/liggend.mp4"
ff -display_rotation:v:0 90 -i "$T/liggend.mp4" -c copy "$T/bron/gevel_02_staand.mp4"

echo "== analyse"; $TOOL analyse "$T/bron" "$T/werk"
echo "== kies";    $TOOL kies "$T/werk" --duur 3
echo "== render";  $TOOL render "$T/werk"

python3 -I - "$T/werk" <<'EOF'
import json, sys, pathlib
w = pathlib.Path(sys.argv[1])
kd = json.loads((w / "kandidaten.json").read_text())
an = json.loads((w / "analyse.json").read_text())
def fail(m): print("MISLUKT:", m); sys.exit(1)
st = {b["naam"]: b for b in an["bestanden"]}
if (st["gevel_02_staand.mp4"]["breedte"], st["gevel_02_staand.mp4"]["hoogte"]) != (720, 1280):
    fail("rotatie niet herkend")
if len(st["omgeving_01.mp4"]["shots"]) != 2: fail("harde knip niet gevonden")
for k in kd["kandidaten"]:
    s, e, b = k["start"], k["start"] + k["duur"], k["bron"]
    if b == "gevel_01.mp4" and e > 6.25: fail(f"onscherp stuk gekozen: {k}")
    if b == "entree_01.mp4" and s < 4.75: fail(f"schuddend stuk gekozen: {k}")
    if b == "omgeving_01.mp4" and s < 4.75: fail(f"donker stuk gekozen: {k}")
redenen = " ".join(r for a in kd["afgekeurd"] for r in a["redenen"])
if "belichting" not in redenen: fail("donker shot niet afgekeurd")
print(f"OK: keuzes kloppen ({len(kd['kandidaten'])} kandidaten)")
EOF

echo "== deterministisch"
cp "$T/werk/render.json" "$T/render1.json"
$TOOL render "$T/werk" >/dev/null
cmp "$T/render1.json" "$T/werk/render.json" && echo "OK: tweede render byte-gelijk"

echo "== poorten"
if $TOOL oplever "$T/werk" 2>/dev/null; then echo "MISLUKT: oplever zonder goedkeuring"; exit 1; fi
if $TOOL goedkeuren "$T/werk" --clip c01 --door proef 2>/dev/null; then
  echo "MISLUKT: goedkeuren zonder locks-bevestiging"; exit 1; fi
$TOOL goedkeuren "$T/werk" --clip c01 --door proef --locks-bevestigd
$TOOL goedkeuren "$T/werk" --clip c02 --door proef --locks-bevestigd --formaten 9x16
$TOOL afkeuren "$T/werk" --clip c03 --door proef --opmerking "signage valt weg"
$TOOL oplever "$T/werk"
$TOOL controleer "$T/werk/oplevering"
n=$(ls "$T/werk/oplevering"/*.mp4 | wc -l)
[ "$n" -eq 4 ] && echo "OK: 4 bestanden opgeleverd (c01 drie formaten, c02 alleen 9x16)"

echo "== gewijzigd na goedkeuring"
printf 'x' >> "$T/werk/clips/c01_1x1.mp4"
if $TOOL oplever "$T/werk" 2>/dev/null; then echo "MISLUKT: gewijzigde clip opgeleverd"; exit 1; fi
echo "OK: gewijzigde clip geweigerd"
echo "ALLES OK"
