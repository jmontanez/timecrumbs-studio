#!/usr/bin/env python3
"""Make thumbnail options in the Timecrumbs style: a real Wikimedia Commons
photo, a small TIMECRUMBS tag, a white hook line and a yellow payoff line.

Usage: thumbnail.py <episode dir>   (reads thumbnail.json)
Writes <episode>/thumbs/thumb_<n>.jpg (1280x720) and thumbs/credits.txt.
"""
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

EP = sys.argv[1]
cfg = json.load(open(os.path.join(EP, "thumbnail.json")))
OUT = os.path.join(EP, "thumbs")
os.makedirs(OUT, exist_ok=True)
UA = "TimecrumbsStudio/1.0 (https://github.com/jmontanez/timecrumbs-studio)"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def font(spec):
    return subprocess.check_output(["fc-match", "-f", "%{file}", spec]).decode()


BLACK = font("Roboto:black") or font("DejaVu Sans:bold")
BOLD = font("Roboto:bold") or BLACK
print("fonts:", BLACK, BOLD)

picks = []
for q in cfg["queries"]:
    params = {"action": "query", "format": "json", "generator": "search",
              "gsrsearch": f"filetype:bitmap {q}", "gsrnamespace": "6", "gsrlimit": "12",
              "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": "1920"}
    data = json.loads(get("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)))
    pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    taken = 0
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        if ii.get("width", 0) < 1200 or p["title"] in [x["title"] for x in picks]:
            continue
        em = ii.get("extmetadata", {})
        picks.append({"title": p["title"], "url": ii.get("thumburl") or ii["url"],
                      "page": ii.get("descriptionurl", ""),
                      "artist": re.sub(r"<[^>]+>", "", em.get("Artist", {}).get("value", "")).strip(),
                      "license": em.get("LicenseShortName", {}).get("value", "")})
        taken += 1
        if taken >= cfg.get("per_query", 3):
            break
picks = picks[: cfg.get("max", 6)]

for name, text in (("tag", "TIMECRUMBS"), ("l1", cfg["line1"]), ("l2", cfg["line2"])):
    open(f"{OUT}/{name}.txt", "w").write(text)

credits = []
for n, p in enumerate(picks, 1):
    raw = f"{OUT}/raw_{n}"
    open(raw, "wb").write(get(p["url"]))
    vf = (
        "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
        "eq=contrast=1.12:saturation=1.1:brightness=-0.03,"
        # darken the lower part so the words read on a phone
        "drawbox=x=0:y=ih*0.52:w=iw:h=ih*0.48:color=black@0.55:t=fill,"
        f"drawtext=fontfile={BOLD}:textfile={OUT}/tag.txt:fontsize=30:fontcolor=black:x=40:y=36:"
        "box=1:boxcolor=0xF2C230:boxborderw=10,"
        f"drawtext=fontfile={BLACK}:textfile={OUT}/l1.txt:fontsize=96:fontcolor=white:"
        "x=40:y=h*0.56:borderw=5:bordercolor=black,"
        f"drawtext=fontfile={BLACK}:textfile={OUT}/l2.txt:fontsize=96:fontcolor=0xF2C230:"
        "x=40:y=h*0.56+108:borderw=5:bordercolor=black"
    )
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-vf", vf,
                    "-frames:v", "1", "-q:v", "2", f"{OUT}/thumb_{n}.jpg"], check=True)
    credits.append(f"thumb_{n}: {p['title']} | {p['artist']} | {p['license']} | {p['page']}")
open(f"{OUT}/credits.txt", "w").write("\n".join(credits) + "\n")
print("\n".join(credits))
