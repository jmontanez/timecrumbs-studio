#!/usr/bin/env python3
"""Render a Timecrumbs long-form episode.

Input: an episode folder with episode.json (narration lines with audio URLs,
picture search terms per line, story metadata). Output in <episode>/build/:
final.mp4, chapters.txt, credits.txt, contact_*.jpg.

Pictures come from Wikimedia Commons (free licenses; credits collected in
credits.txt for the video description). Music is a soft synthesized pad, so
there is nothing for Content ID to match.
"""
import concurrent.futures as cf
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

EP = sys.argv[1]
CFG = json.load(open(os.path.join(EP, "episode.json")))
W, H, FPS = 1920, 1080, 25
TEMPO = CFG.get("tempo", 0.95)
LINE_GAP = CFG.get("line_gap", 1.2)
STORY_GAP = CFG.get("story_gap", 3.0)
SHOT = CFG.get("shot_seconds", 8.0)
XF = 0.8  # crossfade between pictures
OUT = os.path.join(EP, "build")
UA = "TimecrumbsStudio/1.0 (https://github.com/jmontanez/timecrumbs-studio)"
FONT_SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
FONT_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BAD_TITLE = re.compile(
    r"(?i)(logo|flag|coat of arms|signature|diagram|chart|stamp|icon|\.pdf|\.djvu|"
    r"poster|screenshot|banner|seal of|emblem|locator|location map|blank map)")

for sub in ("audio", "img", "still", "clip", "group", "txt"):
    os.makedirs(os.path.join(OUT, sub), exist_ok=True)


def run(cmd):
    subprocess.run(cmd, check=True)


def dur(path):
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path]).strip())


def fetch(url, dest=None, tries=4):
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if dest:
                with open(dest, "wb") as f:
                    f.write(data)
                return dest
            return data
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3 * (i + 1))
    raise err


# ---------------------------------------------------------------- narration
lines = CFG["lines"]
stories = CFG["stories"]


def prep_audio(i):
    ln = lines[i]
    mp3 = f"{OUT}/audio/{i:03d}.mp3"
    wav = f"{OUT}/audio/{i:03d}.wav"
    fetch(ln["audio"], mp3)
    first_of_story = i == 0 or lines[i - 1]["story"] != ln["story"]
    pre = 1.5 if i == 0 else (STORY_GAP if first_of_story else 0.0)
    post = LINE_GAP + (2.5 if i == len(lines) - 1 else 0.0)
    af = f"atempo={TEMPO},apad=pad_dur={post}"
    if pre:
        af = f"adelay={int(pre * 1000)}:all=1," + af
    run(["ffmpeg", "-y", "-v", "error", "-i", mp3, "-af", af,
         "-ar", "48000", "-ac", "1", wav])
    return wav


print("Narration: downloading and pacing", len(lines), "lines", flush=True)
with cf.ThreadPoolExecutor(8) as ex:
    wavs = list(ex.map(prep_audio, range(len(lines))))
line_dur = [dur(w) for w in wavs]
with open(f"{OUT}/audio/list.txt", "w") as f:
    for w in wavs:
        f.write(f"file '{os.path.abspath(w)}'\n")
run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
     "-i", f"{OUT}/audio/list.txt", "-c", "pcm_s16le", f"{OUT}/narration.wav"])

# frame-exact timeline so picture and sound never drift
starts, t = [], 0.0
for d in line_dur:
    starts.append(t)
    t += d
TOTAL = t
fr = [round(s * FPS) for s in starts] + [round(TOTAL * FPS)]
line_frames = [fr[i + 1] - fr[i] for i in range(len(lines))]
print(f"Narration length {TOTAL / 60:.1f} min", flush=True)

# ---------------------------------------------------------------- pictures
used, credits = set(), []


def commons(query, limit=15):
    if os.environ.get("OFFLINE_TEST"):  # local dry run with sample pictures
        d = os.environ["OFFLINE_TEST"]
        return [{"title": f"File:{query}-{k}", "url": f"file://{d}/{k % 3}.jpg",
                 "page": "", "w": 1600 if k % 2 else 900, "h": 900 if k % 2 else 1400,
                 "artist": "test", "license": "test"} for k in range(4)]
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": "6",
        "gsrlimit": str(limit), "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "2400",
    }
    try:
        data = json.loads(fetch("https://commons.wikimedia.org/w/api.php?"
                                + urllib.parse.urlencode(params)))
    except Exception as e:  # noqa: BLE001
        print("  search failed:", query, e, flush=True)
        return []
    pages = sorted(data.get("query", {}).get("pages", {}).values(),
                   key=lambda p: p.get("index", 99))
    out = []
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        w, h = ii.get("width", 0), ii.get("height", 0)
        if ii.get("mime") not in ("image/jpeg", "image/png", "image/tiff", "image/webp"):
            continue
        if w < 1200 or h < 700 or BAD_TITLE.search(p["title"]):
            continue
        em = ii.get("extmetadata", {})
        artist = re.sub(r"<[^>]+>", "", em.get("Artist", {}).get("value", "")).strip()
        out.append({
            "title": p["title"], "url": ii.get("thumburl") or ii["url"],
            "page": ii.get("descriptionurl", ""), "w": w, "h": h,
            "artist": re.sub(r"\s+", " ", artist)[:120],
            "license": em.get("LicenseShortName", {}).get("value", ""),
        })
    return out


search_cache = {}


def candidates(q):
    if q not in search_cache:
        ban = set(CFG.get("ban", []))
        search_cache[q] = [c for c in commons(q)
                           if c["title"].replace("File:", "") not in ban]
        time.sleep(0.3)
    return search_cache[q]


def pick(n, queries):
    chosen = []
    for q in queries:
        for c in candidates(q):
            if c["title"] in used or any(x["title"] == c["title"] for x in chosen):
                continue
            chosen.append(c)
            if len(chosen) >= n:
                return chosen
    return chosen


def narrow(p):
    return p["w"] / p["h"] < 1.3


def pick_narrow(k, queries):
    out = []
    for q in queries:
        for c in candidates(q):
            if (c["title"] in used or not narrow(c)
                    or any(x["title"] == c["title"] for x in out)):
                continue
            out.append(c)
            used.add(c["title"])
            if len(out) >= k:
                return out
    return out


shots = []  # dicts: line, story, frames, pics (1-3 pictures shown side by side)
prev = None
for i, ln in enumerate(lines):
    n = max(1, round(line_dur[i] / SHOT))
    st = stories[ln["story"]]
    qs = ln.get("q", [])
    fb = st.get("fallback", []) + CFG.get("fallback", [])
    pics = []
    for title in ln.get("files", []):  # hand-picked overrides
        pics += [c for c in candidates(f'"{title.replace("File:", "")}"')
                 if c["title"] == title][:1]
    pics += pick(n - len(pics), qs)
    if len(pics) < n:
        pics += pick(n - len(pics), fb)
    for p in pics:
        used.add(p["title"])
    groups = []
    for p in pics:
        if narrow(p):  # fill the frame: put 2-3 tall pictures side by side
            k = 3 if p["w"] / p["h"] < 0.8 else 2
            extra = pick_narrow(k - 1, qs + fb)
            groups.append([p] + extra)
        else:
            groups.append([p])
    if not groups:
        groups = [prev]
    k = len(groups)
    base = line_frames[i] // k
    for j, g in enumerate(groups):
        f = base + (line_frames[i] - base * k if j == k - 1 else 0)
        shots.append({"line": i, "story": ln["story"], "frames": f, "pics": g})
    prev = groups[-1]
    print(f"line {i:3d} {line_dur[i]:5.1f}s -> {k} shot(s), "
          f"{sum(len(g) for g in groups)} picture(s)", flush=True)

pics = {}
for s_ in shots:
    for p in s_["pics"]:
        pics[p["title"]] = p
print("Distinct pictures:", len(pics), "in", len(shots), "shots", flush=True)


def safe(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", name)[:80]


def raw_path(p):
    return f"{OUT}/img/{safe(p['title'])}"


def fetch_raw(p):
    try:
        if not os.path.exists(raw_path(p)):
            fetch(p["url"], raw_path(p))
        subprocess.run(["ffprobe", "-v", "error", raw_path(p)], check=True)
        return True
    except Exception as e:  # noqa: BLE001
        print("  picture failed:", p["title"], e, flush=True)
        return False


print("Downloading pictures", flush=True)
with cf.ThreadPoolExecutor(6) as ex:
    ok = dict(zip(pics.keys(), ex.map(fetch_raw, pics.values())))
if not any(ok.values()):
    sys.exit("No pictures could be downloaded")
last = None
for s_ in shots:
    s_["pics"] = [p for p in s_["pics"] if ok.get(p["title"])]
    if s_["pics"]:
        last = s_["pics"]
for s_ in shots:  # a shot whose pictures all failed reuses its neighbour
    if not s_["pics"]:
        s_["pics"] = last
    last = s_["pics"]
for t_, v in ok.items():
    if v:
        p = pics[t_]
        credits.append(f'{p["title"].replace("File:", "")} | {p["artist"] or "unknown"} | '
                       f'{p["license"]} | {p["page"]}')


def still_path(group):
    return f"{OUT}/still/" + safe("_".join(safe(p["title"])[:20] for p in group)) + ".jpg"


def prep_still(group):
    still = still_path(group)
    if os.path.exists(still):
        return
    grade = "eq=brightness=-0.04:saturation=0.9"
    if len(group) == 1:
        p = group[0]
        a = p["w"] / p["h"]
        if 1.3 <= a <= 2.2:  # landscape: fill the frame
            vf = f"scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160,{grade}"
            run(["ffmpeg", "-y", "-v", "error", "-i", raw_path(p), "-vf", vf,
                 "-frames:v", "1", "-q:v", "2", still])
        else:  # lone tall or very wide picture: soft backdrop behind it
            fc = ("[0:v]scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160,"
                  "boxblur=40:3,eq=brightness=-0.22:saturation=0.7[bg];"
                  "[0:v]scale=3840:2160:force_original_aspect_ratio=decrease[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{grade}")
            run(["ffmpeg", "-y", "-v", "error", "-i", raw_path(p), "-filter_complex", fc,
                 "-frames:v", "1", "-q:v", "2", still])
        return
    n = len(group)
    gap = 16
    pw = (3840 - gap * (n - 1)) // n
    args, fc, labs = [], [], []
    for k, p in enumerate(group):
        args += ["-i", raw_path(p)]
        padw = pw + (gap if k < n - 1 else 0)
        fc.append(f"[{k}:v]scale={pw}:2160:force_original_aspect_ratio=increase,"
                  f"crop={pw}:2160,pad={padw}:2160:0:0:black,setsar=1[p{k}]")
        labs.append(f"[p{k}]")
    fc.append("".join(labs) + f"hstack=inputs={n},scale=3840:2160,setsar=1,{grade}")
    run(["ffmpeg", "-y", "-v", "error", *args, "-filter_complex", ";".join(fc),
         "-frames:v", "1", "-q:v", "2", still])


def _safe_still(idx):
    try:
        prep_still(shots[idx]["pics"])
        return True
    except Exception as e:  # noqa: BLE001
        print("  still failed, using first picture alone:", e, flush=True)
        shots[idx]["pics"] = shots[idx]["pics"][:1]
        prep_still(shots[idx]["pics"])
        return True


print("Composing", len(shots), "frames", flush=True)
with cf.ThreadPoolExecutor(os.cpu_count() or 4) as ex:
    list(ex.map(_safe_still, range(len(shots))))

# ---------------------------------------------------------------- clips
MOVES = ["in", "out", "pan_r", "in", "pan_l", "out"]


def render_clip(idx):
    s = shots[idx]
    n = s["frames"] + (round(XF * FPS) if s["xf_tail"] else 0)
    n = max(n, round(XF * FPS) + 2)
    still = still_path(s["pics"])
    mv = MOVES[idx % len(MOVES)]
    if mv == "in":
        z, x, y = f"1.0+0.10*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif mv == "out":
        z, x, y = f"1.10-0.10*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif mv == "pan_r":
        z, x, y = "1.10", f"(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"
    else:
        z, x, y = "1.10", f"(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"
    vf = (f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={FPS},"
          "vignette=PI/5,format=yuv420p")
    out = f"{OUT}/clip/{idx:04d}.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-i", still, "-vf", vf, "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-r", str(FPS), out])
    s["clip"] = out


# group shots by story so pictures crossfade inside a story
groups = []
for idx, s in enumerate(shots):
    if not groups or groups[-1]["story"] != s["story"]:
        groups.append({"story": s["story"], "shots": []})
    groups[-1]["shots"].append(idx)
for g in groups:
    for k, idx in enumerate(g["shots"]):
        shots[idx]["xf_tail"] = k < len(g["shots"]) - 1

print("Rendering", len(shots), "picture clips", flush=True)
with cf.ThreadPoolExecutor(os.cpu_count() or 4) as ex:
    list(ex.map(render_clip, range(len(shots))))


def render_group(gi):
    g = groups[gi]
    st = stories[g["story"]]
    idxs = g["shots"]
    args, fc, prev = [], [], "0:v"
    for k, idx in enumerate(idxs):
        args += ["-i", shots[idx]["clip"]]
    off = 0.0
    for k in range(1, len(idxs)):
        off += shots[idxs[k - 1]]["frames"] / FPS
        lab = f"x{k}"
        fc.append(f"[{prev}][{k}:v]xfade=transition=fade:duration={XF}:offset={off:.3f}[{lab}]")
        prev = lab
    total = sum(shots[i]["frames"] for i in idxs) / FPS
    first = gi == 0  # the very first frame must already say what the video is about
    post = ([] if first else ["fade=t=in:st=0:d=1.2"]) + [
        f"fade=t=out:st={max(total - 1.2, 0):.3f}:d=1.2"]
    if st.get("kicker") or st.get("title"):
        tdir = f"{OUT}/txt"
        for key in ("kicker", "title", "place"):
            with open(f"{tdir}/{gi}_{key}.txt", "w") as f:
                f.write(st.get(key, ""))
        alpha = ("'if(lt(t,6.5),1,if(lt(t,7.5),7.5-t,0))'" if first else
                 "'if(lt(t,1),0,if(lt(t,2),t-1,if(lt(t,6.5),1,if(lt(t,7.5),7.5-t,0))))'")
        post += [
            "drawbox=x=0:y=ih*0.32:w=iw:h=ih*0.31:color=black@0.35:t=fill:"
            f"enable='between(t,{0 if first else 1.2},7.3)'",
            f"drawtext=fontfile={FONT_SANS}:textfile={tdir}/{gi}_kicker.txt:"
            f"fontcolor=0xE8D9B5:fontsize=40:x=(w-text_w)/2:y=h*0.36:alpha={alpha}:"
            "shadowcolor=black@0.7:shadowx=2:shadowy=2",
            f"drawtext=fontfile={FONT_SERIF}:textfile={tdir}/{gi}_title.txt:"
            f"fontcolor=white:fontsize=78:x=(w-text_w)/2:y=h*0.43:alpha={alpha}:"
            "shadowcolor=black@0.8:shadowx=3:shadowy=3",
            f"drawtext=fontfile={FONT_SANS}:textfile={tdir}/{gi}_place.txt:"
            f"fontcolor=0xD0D0D0:fontsize=38:x=(w-text_w)/2:y=h*0.55:alpha={alpha}:"
            "shadowcolor=black@0.7:shadowx=2:shadowy=2",
        ]
    fc.append(f"[{prev}]" + ",".join(post) + ",format=yuv420p[v]")
    out = f"{OUT}/group/{gi:02d}.mp4"
    run(["ffmpeg", "-y", "-v", "error", *args, "-filter_complex", ";".join(fc),
         "-map", "[v]", "-c:v", "libx264", "-preset", "medium", "-b:v", "2200k",
         "-maxrate", "2800k", "-bufsize", "5600k", "-g", "125", "-keyint_min", "50",
         "-r", str(FPS), "-pix_fmt", "yuv420p", out])
    return out


print("Joining", len(groups), "story sections", flush=True)
with cf.ThreadPoolExecutor(2) as ex:
    gfiles = list(ex.map(render_group, range(len(groups))))
with open(f"{OUT}/group/list.txt", "w") as f:
    for g in gfiles:
        f.write(f"file '{os.path.abspath(g)}'\n")
run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
     "-i", f"{OUT}/group/list.txt", "-c", "copy", f"{OUT}/video.mp4"])

# ---------------------------------------------------------------- music + mix
T = math.ceil(TOTAL) + 2
pad = ("0.050*sin(2*PI*110*t)*(0.6+0.4*sin(2*PI*0.050*t))"
       "+0.040*sin(2*PI*164.81*t)*(0.6+0.4*sin(2*PI*0.037*t))"
       "+0.030*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*0.029*t))"
       "+0.022*sin(2*PI*277.18*t)*(0.5+0.5*sin(2*PI*0.021*t))"
       "+0.018*sin(2*PI*329.63*t)*(0.5+0.5*sin(2*PI*0.017*t))")
run(["ffmpeg", "-y", "-v", "error",
     "-f", "lavfi", "-i", f"aevalsrc='{pad}':s=48000:d={T}",
     "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.4:d={T}:r=48000",
     "-filter_complex",
     "[1]lowpass=f=260,volume=0.5[n];[0][n]amix=inputs=2:normalize=0,"
     "lowpass=f=1400,aecho=0.8:0.6:900|1700:0.25|0.2,"
     f"afade=t=in:d=6,afade=t=out:st={T - 8}:d=8,loudnorm=I=-38:TP=-9[m]",
     "-map", "[m]", "-ar", "48000", f"{OUT}/music.wav"])
run(["ffmpeg", "-y", "-v", "error", "-i", f"{OUT}/narration.wav", "-i", f"{OUT}/music.wav",
     "-filter_complex",
     "[0]loudnorm=I=-17:TP=-1.5:LRA=9[v];[v][1]amix=inputs=2:duration=first:normalize=0[a]",
     "-map", "[a]", "-ar", "48000", "-ac", "2", f"{OUT}/mix.wav"])
run(["ffmpeg", "-y", "-v", "error", "-i", f"{OUT}/video.mp4", "-i", f"{OUT}/mix.wav",
     "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
     "-shortest", "-movflags", "+faststart", f"{OUT}/final.mp4"])

# ---------------------------------------------------------------- extras
chap, seen = [], set()
for i, ln in enumerate(lines):
    if ln["story"] in seen:
        continue
    seen.add(ln["story"])
    s = int(starts[i]) if i else 0
    label = stories[ln["story"]].get("chapter", ln["story"])
    chap.append(f"{s // 60}:{s % 60:02d} {label}")
open(f"{OUT}/chapters.txt", "w").write("\n".join(chap) + "\n")
open(f"{OUT}/credits.txt", "w").write(
    "Pictures from Wikimedia Commons (title | author | license | source):\n"
    + "\n".join(credits) + "\n")
n_sheets = 4
for k in range(n_sheets):
    st_, en_ = TOTAL * k / n_sheets, TOTAL * (k + 1) / n_sheets
    step = (en_ - st_) / 30
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{st_:.2f}", "-i", f"{OUT}/final.mp4",
         "-vf", f"fps=1/{step:.3f},scale=480:-1,tile=6x5", "-frames:v", "1",
         "-q:v", "4", f"{OUT}/contact_{k + 1}.jpg"])
print("Done:", f"{dur(OUT + '/final.mp4') / 60:.1f} min", flush=True)
