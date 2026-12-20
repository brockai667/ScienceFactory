"""Curio ORBIT engine - "Google Earth zahady" format (vzor: ulozeny reel C2SNZy0gL-x, fake drone/Earth prelet).
Ziadny stock, ziadne AI obrazky: skutocne satelitne snimky (Esri World Imagery dlazdice).
Glóbus z vesmiru -> let na suradnice -> plynuly satelitny zoom (prelínanie urovni dlazdic, ziadne preskakovanie),
vyhladavaci riadok s pisanim suradnic, citac vysky kamery, cerveny kruh / meranie / pin / peciatka presne na slove.
Hlas kokoro + whisper casy slov, titulky po 3 slovach (cisla a klucove slova zlte), klik pisania + whoosh pri prelete.

Pouzitie: python orbit/orbit_engine.py orbit/specs/<spec>.json [out.mp4]
"""
import difflib, json, math, os, re, subprocess, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import cv2
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
FF = CFG.get("ffmpeg", "ffmpeg")
W, H, FPS, SR = 1080, 1920, 30, 24000
PAUSE = 0.22
TILE = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
UA = {"User-Agent": "Curio/1.0 (educational science channel)"}
TDIR = os.path.join(ROOT, "assets", "tiles_esri")
FONT = os.path.join(ROOT, "assets", "fonts", "Poppins-SemiBold.ttf")
RED = (48, 59, 255)          # BGR
YEL = (40, 214, 255)
GLOBE_T = 1.6                # trvanie glóbusu (kratko: miesto musi byt vidiet do 2 s)
GLOBE_ZEND = 5.3             # zoom, na ktorom glóbus prechadza do plochej mapy
GLOBE_LEVEL = 4              # textura glóbusu (16x16 dlazdic)


# ---------------------------------------------------------------- geo
def merc(lat, lon, z):
    wz = 256 * 2 ** z
    lat = max(-85.0, min(85.0, lat))
    return (lon + 180) / 360 * wz, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * wz


def m_per_px(lat, z):
    return 156543.03 * math.cos(math.radians(lat)) / 2 ** z


def ease(u):
    u = min(1.0, max(0.0, u))
    return 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2


def dms(v, pos, neg):
    h = pos if v >= 0 else neg
    v = abs(v); d = int(v); m = int((v - d) * 60); s = int(round(((v - d) * 60 - m) * 60))
    if s == 60:
        m, s = m + 1, 0
    return f"{d}°{m:02d}'{s:02d}\"{h}"


# ---------------------------------------------------------------- dlazdice
_tiles = {}
# starsia snimka Esri Wayback pre jednu epizodu (spec "imagery_release": cislo vydania, "imagery_minz": od akej urovne)
WAYBACK = "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/{rel}/{z}/{y}/{x}"
WB = {"rel": None, "minz": 11}
def tile_path(z, x, y):
    if WB["rel"] and z >= WB["minz"]:
        return os.path.join(TDIR + f"_wb{WB['rel']}", str(z), str(y), f"{x}.jpg")
    return os.path.join(TDIR, str(z), str(y), f"{x}.jpg")


def fetch(key):
    z, x, y = key
    p = tile_path(z, x, y)
    if os.path.exists(p) and os.path.getsize(p) > 0:
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    wb = bool(WB["rel"]) and z >= WB["minz"]
    for a in range(4):
        try:
            u = WAYBACK.format(rel=WB["rel"], z=z, x=x, y=y) if wb else TILE.format(z=z, x=x, y=y)
            d = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30).read()
            open(p, "wb").write(d); return
        except urllib.error.HTTPError as e:
            if wb and e.code == 404:             # stare vydanie tu dlazdicu nema -> aktualna snimka
                wb = False; continue
            time.sleep(2 + 3 * a)
        except Exception:
            time.sleep(2 + 3 * a)
    open(p, "wb").write(b"")                    # chyba -> prazdna (ciern) dlazdica, nezhodi render


def get_tile(z, x, y):
    n = 2 ** z
    x %= n
    if y < 0 or y >= n:
        return None
    k = (z, x, y)
    if k not in _tiles:
        p = tile_path(z, x, y)
        im = cv2.imread(p) if os.path.exists(p) and os.path.getsize(p) > 0 else None
        if len(_tiles) > 3000:
            _tiles.clear()
        _tiles[k] = grade_tile(im)
    return _tiles[k]


# farebna korekcia: satelit byva tmavy (cierna voda, tmavy les) -> jedna LUT pre cele video,
# aplikovana na dlazdicu pri nacitani (lacne, rovnake vo vsetkych snimkoch, ziadne svy medzi dlazdicami)
GRADE = {}
def grade_tile(im):
    if im is None or "lut" not in GRADE:
        return im
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)
    lab[..., 0] = cv2.LUT(lab[..., 0], GRADE["lut"])
    lab = lab.astype(np.float32)
    lab[..., 1:] = (lab[..., 1:] - 128) * GRADE["sat"] + 128
    if GRADE["deep"] > 0:                                     # takmer cierna voda -> tmavomodra (nie diera)
        w = np.clip(1 - lab[..., 0] / 50, 0, 1) ** 1.5 * GRADE["deep"]
        lab[..., 0] += 22 * w; lab[..., 2] -= 20 * w; lab[..., 1] += 2 * w
    return cv2.cvtColor(np.clip(lab + 0.5, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)


def setup_grade(cams):
    GRADE.clear(); _tiles.clear()
    idx = [i for i in range(len(cams)) if i / FPS >= GLOBE_T]
    ls = []
    for i in idx[::max(1, len(idx) // 10)]:
        im = np.clip(render_flat(*cams[i]), 0, 255).astype(np.uint8)[::4, ::4]
        ls.append(cv2.cvtColor(im, cv2.COLOR_BGR2LAB)[..., 0])
    m = float(np.mean(ls)) / 255 if ls else 0.42
    g = min(1.0, max(0.55, math.log(0.42) / math.log(min(0.95, max(m, 0.05)))))   # svetle puste = bez zmeny
    x = np.arange(256) / 255.0
    y = x ** g
    k = 0.22 * (1 - g) / 0.45 + 0.08                          # jemna S-krivka (kontrast), konce drzi
    y = y - k * np.sin(2 * math.pi * y) / (2 * math.pi)
    GRADE["lut"] = np.clip(y * 255 + 0.5, 0, 255).astype(np.uint8)
    GRADE["sat"] = 1.08 + 0.22 * (1 - g) / 0.45
    GRADE["deep"] = (1 - g) / 0.45
    _tiles.clear()
    print(f"   grade: L {m:.2f} -> gamma {g:.2f}, sat {GRADE['sat']:.2f}")


def level_window(lat, lon, z, L):
    s = 2 ** (z - L)
    cx, cy = merc(lat, lon, L)
    hw, hh = W / 2 / s + 2, H / 2 / s + 2
    return int(math.floor((cx - hw) / 256)), int(math.floor((cy - hh) / 256)), \
        int(math.floor((cx + hw) / 256)), int(math.floor((cy + hh) / 256)), cx, cy, s


def levels_for(z):
    L = int(math.floor(z)); fr = z - L
    t = fr * fr * (3 - 2 * fr)                 # smoothstep prelinanie dvoch urovni
    out = []
    if 1 - t > 0.01:
        out.append((L, 1 - t))
    if t > 0.01:
        out.append((L + 1, t))
    return out


def render_level(lat, lon, z, L):
    tx0, ty0, tx1, ty1, cx, cy, s = level_window(lat, lon, z, L)
    mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), np.uint8)
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            im = get_tile(L, tx, ty)
            if im is not None:
                mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = im[:256, :256]
    M = np.float32([[s, 0, s * (tx0 * 256 - cx) + W / 2], [0, s, s * (ty0 * 256 - cy) + H / 2]])
    return cv2.warpAffine(mos, M, (W, H), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT)


def render_flat(lat, lon, z):
    acc = None
    for L, w in levels_for(z):
        im = render_level(lat, lon, z, L).astype(np.float32) * w
        acc = im if acc is None else acc + im
    return acc


# ---------------------------------------------------------------- glóbus
_globe_tex = None
def globe_tex():
    global _globe_tex
    if _globe_tex is None:
        n = 2 ** GLOBE_LEVEL
        t = np.zeros((n * 256, n * 256, 3), np.uint8)
        for y in range(n):
            for x in range(n):
                im = get_tile(GLOBE_LEVEL, x, y)
                if im is not None:
                    t[y * 256:(y + 1) * 256, x * 256:(x + 1) * 256] = im[:256, :256]
        _globe_tex = t
    return _globe_tex


_yy, _xx = np.mgrid[0:H, 0:W].astype(np.float32)
_rng = np.random.default_rng(3)
STARS = np.zeros((H, W), np.float32)
for _ in range(420):
    sy, sx = int(_rng.integers(0, H)), int(_rng.integers(0, W))
    STARS[sy, sx] = float(_rng.uniform(0.25, 1.0)) * 255
STARS = cv2.GaussianBlur(STARS, (0, 0), 0.7)[..., None] * 1.6


def render_globe(lat0, lon0, R):
    tex = globe_tex(); n = tex.shape[0]
    x = (_xx - W / 2) / R; y = -(_yy - H / 2) / R
    rho = np.sqrt(x * x + y * y)
    inside = rho < 1.0
    c = np.arcsin(np.clip(rho, 0, 1))
    p0, l0 = math.radians(lat0), math.radians(lon0)
    rs = np.where(rho == 0, 1e-9, rho)
    lat = np.arcsin(np.clip(np.cos(c) * math.sin(p0) + y * np.sin(c) * math.cos(p0) / rs, -1, 1))
    lon = l0 + np.arctan2(x * np.sin(c), rs * np.cos(c) * math.cos(p0) - y * np.sin(c) * math.sin(p0))
    latc = np.clip(lat, -1.4844, 1.4844)
    mx = ((np.degrees(lon) + 180) % 360) / 360 * n
    my = (1 - np.arcsinh(np.tan(latc)) / math.pi) / 2 * n
    img = cv2.remap(tex, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    img = img.astype(np.float32)
    shade = np.clip(np.cos(c) * 0.55 + 0.6, 0, 1)[..., None]       # stmavnutie k okraju
    out = np.where(inside[..., None], img * shade, STARS)
    glow = np.exp(-np.clip(rho - 1, 0, None) * R / 28.0) * (rho >= 1)
    rim = np.exp(-np.abs(rho - 1) * R / 10.0)
    out = out + (glow * 0.85 + rim * 0.35)[..., None] * np.array([255, 170, 90], np.float32)
    return out


# ---------------------------------------------------------------- hlas + casy
def tts(spec, beats, work):
    from kokoro_onnx import Kokoro
    md = r"C:\Users\damia\kokoro" if os.path.exists(r"C:\Users\damia\kokoro\kokoro-v1.0.onnx") else os.path.join(ROOT, "kokoro")
    os.makedirs(md, exist_ok=True)
    for fn in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):          # GitHub runner: stiahni model, ak chyba
        if not os.path.exists(os.path.join(md, fn)):
            print("   stahujem", fn)
            urllib.request.urlretrieve("https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/" + fn,
                                       os.path.join(md, fn))
    k = Kokoro(os.path.join(md, "kokoro-v1.0.onnx"), os.path.join(md, "voices-v1.0.bin"))
    parts, cur = [], 0.35                       # 0,35 s na nabeh pisania suradnic
    parts.append(np.zeros(int(cur * SR), np.float32))
    for b in beats:
        s, sr = k.create(b["text"], voice=spec.get("voice", "am_michael"), speed=float(spec.get("speed", 1.0)))
        b["t0"] = cur
        parts += [s, np.zeros(int(PAUSE * SR), dtype=s.dtype)]
        cur += len(s) / sr
        b["t_end_voice"] = cur
        cur += PAUSE
        b["t1"] = cur
    voice = np.concatenate(parts)
    sf.write(os.path.join(work, "voice.wav"), voice, SR)
    return voice, cur


def word_times(beats, work):
    from faster_whisper import WhisperModel
    m = WhisperModel("base.en", device="cpu", compute_type="int8")
    segs, _ = m.transcribe(os.path.join(work, "voice.wav"), word_timestamps=True, language="en")
    ww = [(re.sub(r"[^a-z0-9]", "", w.word.lower()), w.start, w.end) for sg in segs for w in (sg.words or [])]
    orig = [{"t": t, "k": re.sub(r"[^a-z0-9]", "", t.lower()), "b": b} for b in beats for t in b["text"].split()]
    sm = difflib.SequenceMatcher(a=[o["k"] for o in orig], b=[w[0] for w in ww], autojunk=False)
    for a, bb, n in sm.get_matching_blocks():
        for j in range(n):
            orig[a + j]["s"], orig[a + j]["e"] = ww[bb + j][1], ww[bb + j][2]
    i = 0
    while i < len(orig):
        if "s" in orig[i]:
            i += 1; continue
        j = i; bi = orig[i]["b"]                 # nenajdene slova (cisla slovom) ostanu vo svojom beate
        while j < len(orig) and "s" not in orig[j] and orig[j]["b"] is bi:
            j += 1
        lo = orig[i - 1]["e"] if i > 0 and orig[i - 1]["b"] is bi else bi["t0"]
        hi = orig[j]["s"] if j < len(orig) and orig[j]["b"] is bi else bi["t_end_voice"]
        lo = min(max(lo, bi["t0"]), bi["t_end_voice"]); hi = max(lo + 0.05, min(hi, bi["t_end_voice"]))
        tot = sum(len(o["k"]) + 1 for o in orig[i:j]); t = lo
        for o in orig[i:j]:
            d = (hi - lo) * (len(o["k"]) + 1) / tot
            o["s"], o["e"] = t, t + d; t += d
        i = j
    return orig


def word_at(words, beat, needle, default):
    for w in words:
        if w["b"] is beat and needle and str(needle).lower() in w["k"]:
            return w["s"]
    return beat["t0"] + default


def ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


NUMW = set("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
           "seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand "
           "million billion trillion".split())
UNITW = set("kilometers kilometres kilometer kilometre km meters metres meter metre m miles mile feet foot yards "
            "centimeters millimeters inches years year degrees degree percent tons tonnes kilograms kg hectares acres "
            "lightyears people times days hours minutes seconds celsius fahrenheit kmh mph".split())


def is_num(w):
    p = re.sub(r"[^a-z0-9\-]", "", w["t"].lower()).split("-")[0]
    return p.isdigit() or p in NUMW


def cap_units(words):
    """Slova do nedelitelnych jednotiek: cisla slovom (two hundred fourteen million) + nasledujuca jednotka."""
    stop = lambda w: re.search(r"[.,?!;:]$", w["t"])
    same = lambda i, j: j < len(words) and words[j]["b"] is words[i]["b"]
    out, i = [], 0
    while i < len(words):
        j = i
        if is_num(words[i]):
            while same(i, j + 1) and not stop(words[j]) and (is_num(words[j + 1]) or (
                    words[j + 1]["k"] in ("and", "point") and same(i, j + 2) and is_num(words[j + 2]))):
                j += 1
            k = j
            if not stop(words[k]) and same(i, k + 1):
                if words[k + 1]["k"] in ("cubic", "square") and not stop(words[k + 1]) and same(i, k + 2) \
                        and words[k + 2]["k"] in UNITW:
                    k += 2
                elif words[k + 1]["k"] in UNITW:
                    k += 1
            j = k
        u = words[i:j + 1]
        while len(u) > 5:                        # dlhe cislo: rez za thousand/million/billion
            c = max([a + 1 for a in range(4) if u[a]["k"] in ("thousand", "million", "billion")] or [5])
            out.append(u[:c]); u = u[c:]
        out.append(u)
        i = j + 1
    return out


def build_ass(words, keys, work):
    # titulky nad Orbim (ako bublina, hovori on): spodok tesne nad antenou, zarovnane vlavo od x=60
    st = "Style: C,Poppins SemiBold,94,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,1,0,1,7,2,1,60,60,0,1"
    lines = ["[Script Info]", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             st, "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    chunks, cur = [], []
    for u in cap_units(words):                   # max 3 slova; cislo slovom (+ jednotka) je nedelitelne, az 5 slov
        mx = 4 if len(cur) == 1 and len(u) > 1 else 3          # osamele "about" sa prilepi ku kratkemu cislu
        if cur and (len(cur) + len(u) > mx or cur[-1]["b"] is not u[0]["b"] or re.search(r"[.,?!]$", cur[-1]["t"])):
            chunks.append(cur); cur = []
        cur += u
    if cur:
        chunks.append(cur)
    for i, ch in enumerate(chunks):
        end = chunks[i + 1][0]["s"] if i + 1 < len(chunks) and chunks[i + 1][0]["b"] is ch[0]["b"] else ch[-1]["e"] + 0.2
        if i + 1 < len(chunks):                  # nikdy dva titulky naraz (kratka medzera medzi beatmi)
            end = min(end, chunks[i + 1][0]["s"])
        txt = []
        for w in ch:
            t = re.sub(r"[^\w'’\-?]", "", w["t"]).upper()
            hot = any(c.isdigit() for c in t) or w["k"] in keys
            txt.append("{\\c&H0033D4FF&}" + t + "{\\c&H00FFFFFF&}" if hot else t)
        lines.append(f"Dialogue: 0,{ass_time(ch[0]['s'])},{ass_time(max(end, ch[0]['s'] + 0.2))},C,,0,0,0,,"
                     "{\\an1\\pos(60,1395)\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}" + " ".join(txt))
    open(os.path.join(work, "caps.ass"), "w", encoding="utf-8").write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- kamera
def out_times(spec, total):
    """v2 slucka: (zaciatok odletu, koniec odletu) - zrkadlo uvodneho priletu, posledny snimok = prvy snimok."""
    t1 = total - (0.05 if open_pattern(spec) else GLOBE_T - 0.3)    # studeny start: navrat na 1. zaber, bez globusu
    return t1 - float(spec.get("out_fly", 1.6 if open_pattern(spec) else 1.3)), t1


# ---------------------------------------------------------------- studeny start (spec "open")
# Data 12/2026: polovica ludi odide hned, zvysok v 4.-8. s po odhaleni miesta. Preto: snimok 0 = miesto zblizka + hak,
# ziadny globus na zaciatku; 3 vzory otvorenia sa striedaju podla cisla dielu; druhy hak (spec "hook2") v 4.-8. s.
OPENS = ("pullback", "snap", "locator")
OPEN_END = 2.6               # kamera je na zabere haku (kruh okolo miesta)
LOC_T = (0.25, 1.2)          # locator: maly globus s pinom (<= 1 s)


def open_pattern(spec):
    """None = stary uvod (prilet z globusu). "auto" -> vzor podla cisla dielu (po sebe iduce diely sa lisia)."""
    o = spec.get("open")
    if not o or not spec.get("v2"):
        return None
    if o in OPENS:
        return o
    return OPENS[int(spec.get("series_no") or 0) % len(OPENS)]


def open_end(spec, beats):
    """kedy kamera dorazi na zaber haku: najneskor 0,4 s pred druhou vetou"""
    nb = beats[1]["t0"] if len(beats) > 1 and "t0" in beats[1] else 99.0
    return max(1.6, min(OPEN_END, nb - 0.4))


def open_detail(spec):
    """najzvlastnejsi detail = najblizsi zaber, ktory si scenar vybral (alebo spec "open_at"); aspon +1,4 nad hakom"""
    c0 = spec["beats"][0]["cam"]
    if spec.get("open_at"):
        d = spec["open_at"]
        return (d["lat"], d["lon"], float(d.get("z", c0["z"] + 1.8)))
    mid = spec["beats"][1:-1] or spec["beats"]
    c = max(mid, key=lambda b: b["cam"]["z"])["cam"]
    return (c["lat"], c["lon"], min(18.6, c0["z"] + 2.0, max(c["z"], c0["z"] + 1.4)))


def open_keys(spec, beats):
    """kluce kamery pre uvod: (druh, t0, t1, odkial, kam); prvy kluc zacina v 0 s = prvy snimok"""
    pat = open_pattern(spec)
    E = open_end(spec, beats)
    c = beats[0]["cam"]; c0 = (c["lat"], c["lon"], c["z"])
    d = open_detail(spec)
    if pat == "pullback":                    # zacne tesne na detaile a hned couva na cele miesto
        return [("pull", 0.0, E, d, c0)]
    if pat == "snap":                        # miesto + peciatka haku, pomaly ponor, v ~1 s prudky zoom na detail, spat
        a = (c0[0], c0[1], c0[2] + 0.6)       # zaber tesnejsi nez cele miesto: velky utvar (15 km ostrov) nie je drobny
        return [("lin", 0.0, 0.36 * E, a, (c0[0], c0[1], c0[2] + 0.85)),
                ("snap", 0.36 * E, 0.51 * E, None, d), ("zfly", 0.7 * E, E, None, c0)]
    a = (c0[0], c0[1], c0[2] + 0.9)           # locator: miesto zblizka, cuvne, maly globus s pinom, uder dnu na detail, spat
    return [("lin", 0.0, 0.46 * E, a, (c0[0], c0[1], c0[2] + 0.35)),
            ("snap", 0.46 * E, 0.61 * E, None, d), ("zfly", 0.76 * E, E, None, c0)]


ZOOMK = ("pull", "snap", "lin", "zfly")


def unmerc(x, y, z):
    wz = 256 * 2 ** z
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / wz)))), x / wz * 360 - 180


def zoom_center(p0, p1, z):
    """stred kamery pri zoome z p0 do p1 tak, aby jeden bod obrazu ostal na mieste (bez bocneho sklzu detailu)"""
    if abs(p1[2] - p0[2]) < 0.3:
        u = 0.0 if p1[2] == p0[2] else (z - p0[2]) / (p1[2] - p0[2])
        return p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u
    x0, y0 = merc(p0[0], p0[1], 0); x1, y1 = merc(p1[0], p1[1], 0)
    s0, s1, sz = 2 ** p0[2], 2 ** p1[2], 2 ** z
    fx, fy = (s1 * x1 - s0 * x0) / (s1 - s0), (s1 * y1 - s0 * y0) / (s1 - s0)
    return unmerc(fx + (x0 - fx) * s0 / sz, fy + (y0 - fy) * s0 / sz, 0)


def retime_ring(spec, beats, words):
    """studeny start: kruh okolo miesta az ked kamera doleti na zaber haku (pocas zoomu by bol mimo obrazovky)"""
    r = beats[0].get("rings")
    if not open_pattern(spec) or not r:
        return
    E = open_end(spec, beats) - 0.25
    if word_at(words, beats[0], r.get("on"), 0.3) >= E:
        return
    later = [w for w in words if w["b"] is beats[0] and w["s"] >= E and len(w["k"]) > 2]
    ws = [w for w in words if w["b"] is beats[0]]
    pick = later[0] if later else (ws[-1] if ws else None)
    if pick:
        r["on"] = pick["k"]


def hook2_time(spec, beats, words):
    h = spec.get("hook2")
    if not h:
        return None
    b = beats[min(len(beats) - 1, int(h.get("beat", 1)))]
    return word_at(words, b, h.get("on"), 0.3) if "t0" in b else None


def camera_track(spec, beats, total, words=()):
    """Pre kazdy snimok (lat, lon, z)."""
    v2 = bool(spec.get("v2"))
    drift_k = float(spec.get("drift", 0.11 if v2 else 0.035))
    drift0 = float(spec.get("drift0", 0.24)) if v2 else drift_k   # v2: po pristati kamera hned pokracuje dnu (ziadne statie)
    keys = []
    prev = None
    pat = open_pattern(spec)
    for i, b in enumerate(beats):
        c = b["cam"]
        if i == 0 and pat:                                    # studeny start: snimok 0 = miesto, ziadny globus
            for j, (k, a, e, p0, p1) in enumerate(open_keys(spec, beats)):
                keys.append((k, a, e, p0 or keys[-1][4], p1))  # zaciatok = ciel predosleho (v2 ho aj tak prepocita)
        elif i == 0:
            t_fly0 = GLOBE_T - 0.3
            keys.append(("fly", t_fly0, t_fly0 + float(spec.get("fly0", 1.5)),   # miesto musi byt na obrazovke do ~3 s (hook)
                         (c["lat"], c["lon"], GLOBE_ZEND), (c["lat"], c["lon"], c["z"])))
        else:
            mv = min(1.7, max(0.9, 0.4 * (b["t1"] - b["t0"]))) if abs(c["z"] - prev["z"]) > 0.5 else 1.0
            if c.get("hop"):                                  # let k dalsiemu cielu: von do vesmiru, presun, dnu
                mv = min(3.2, max(2.2, 0.5 * (b["t1"] - b["t0"])))
            k0 = b["t0"] - 0.15
            h2 = hook2_time(spec, beats, words) if pat and spec.get("hook2") and i == int(spec["hook2"].get("beat", 1)) else None
            if h2 is not None:                                # druhy hak: pohyb od zaciatku beatu az cez uder (ziadne ticho
                mv = max(mv, min(b["t1"] - k0, h2 + 1.2 - k0))   # pred hakom ani po nom, aj ked hak pada neskoro vo vete)
            kind = "hop" if c.get("hop") else "zfly" if h2 is not None else "fly"
            keys.append((kind, k0, k0 + mv,
                         (prev["lat"], prev["lon"], prev["z"]), (c["lat"], c["lon"], c["z"])))
        prev = c
        for m in b.get("moves", []):                          # v2: dalsie pohyby kamery vnutri beatu (na slovo)
            ts = word_at(words, b, m.get("on"), 0.5 * (b["t1"] - b["t0"])) - 0.15
            keys.append(("fly", ts, ts + float(m.get("dur", 1.2)),
                         (prev["lat"], prev["lon"], prev["z"]), (m["lat"], m["lon"], m["z"])))
            prev = m
    if spec.get("outro") == "loop":                           # v2: odlet spat na globus (slucka)
        a0, a1 = out_times(spec, total)
        c0 = beats[0]["cam"]
        tgt = keys[0][3] if pat else (c0["lat"], c0["lon"], GLOBE_ZEND)   # studeny start: spat na prvy snimok
        keys.append(("out", a0, a1, (prev["lat"], prev["lon"], prev["z"]), tgt))
    j_land = len(open_keys(spec, beats)) - 1 if pat else 0    # po tomto kluci kamera "dycha" drift0

    def at(t, upto, starts):
        cur = None
        for j in range(upto):
            kind, a, bnd, _, p1 = keys[j]
            if t < a:
                continue
            p0 = starts[j]
            x = min(1.0, max(0.0, (t - a) / max(0.05, bnd - a)))
            u = x if kind == "lin" else 1 - (1 - x) ** 3 if kind == "pull" else 1 - (1 - x) ** 2 if kind == "snap" else ease(x)
            # z: pri velkej zmene "skok von a dnu" by bol prehnany - staci plynuly log-zoom
            lat = p0[0] + (p1[0] - p0[0]) * u
            lon = p0[1] + (p1[1] - p0[1]) * u
            z = p0[2] + (p1[2] - p0[2]) * u
            if kind in ZOOMK or (pat and kind == "out"):    # studeny start: cisty zoom okolo pevneho bodu (detail nevyleti)
                lat, lon = zoom_center(p0, p1, z)
            if kind == "hop":                               # obluk: presun sa deje vysoko nad Zemou (z ~4 v strede)
                v = min(1.0, max(0.0, (t - a) / max(0.05, bnd - a)))
                w = ease(min(1.0, max(0.0, (v - 0.25) / 0.5)))
                lat, lon = p0[0] + (p1[0] - p0[0]) * w, p0[1] + (p1[1] - p0[1]) * w
                dip = max(0.0, (p0[2] + p1[2]) / 2 - 4.0)
                z = p0[2] + (p1[2] - p0[2]) * ease(v) - dip * math.sin(math.pi * v)
            drift = 0.0 if kind == "out" else max(0.0, t - bnd) * (drift0 if j == j_land else drift_k)   # pomaly dych kamery po dolete
            cur = (lat, lon, z + drift)
        return cur

    # v2: kazdy pohyb zacina tam, kde kamera naozaj je (aj s dychom) -> ziadny skok na hrane beatu
    starts = [k[3] for k in keys]
    if v2:
        for j in range(1, len(keys)):
            starts[j] = at(keys[j][1], j, starts) or keys[j][3]
    frames = []
    n = int(math.ceil(total * FPS))
    for f in range(n):
        cur = at(f / FPS, len(keys), starts)
        if cur is None:
            cur = (beats[0]["cam"]["lat"], beats[0]["cam"]["lon"], GLOBE_ZEND)
        frames.append(tuple(float(v) for v in cur))          # numpy skalar by spravil snimku float64 (efekty s cv2 padnu)
    return frames


def globe_params(spec, t):
    tgt = spec["beats"][0]["cam"]
    u = ease(t / GLOBE_T)
    lat = 0.6 * tgt["lat"] + 0.4 * tgt["lat"] * u                # od 1. snimku vidno spravnu cast sveta, nie Afriku
    lon = tgt["lon"] + 25 * (1 - u)
    zc = GLOBE_ZEND
    rend = 256 * 2 ** zc / (2 * math.pi * math.cos(math.radians(tgt["lat"])))
    r0 = 360
    ui = min(1.0, t / GLOBE_T) ** 2.2                       # rast najprv pomaly, potom ponor
    return lat, lon, r0 * (rend / r0) ** ui


# ---------------------------------------------------------------- UI vrstvy
_fcache = {}
def font(sz):
    if sz not in _fcache:
        _fcache[sz] = ImageFont.truetype(FONT, sz)
    return _fcache[sz]


def paste_rgba(frame, rgba, x, y, alpha=1.0):
    h, w = rgba.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    sub = rgba[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    a = sub[..., 3:4] / 255.0 * alpha
    frame[y0:y1, x0:x1] = frame[y0:y1, x0:x1] * (1 - a) + sub[..., 2::-1] * a


_sb = {}
def search_bar(text, cursor):
    k = (text, cursor)
    if k not in _sb:
        im = Image.new("RGBA", (960, 110), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((4, 8, 955, 104), 48, fill=(255, 255, 255, 240))
        d.ellipse((44, 34, 78, 68), outline=(90, 90, 90, 255), width=5)
        d.line((74, 64, 88, 78), fill=(90, 90, 90, 255), width=6)
        d.text((112, 56), text + ("|" if cursor else ""), font=font(44), fill=(30, 30, 30, 255), anchor="lm")
        _sb[k] = np.array(im)
    return _sb[k]


def text_rgba(txt, sz, fill=(255, 255, 255, 255), box=None, pad=18):
    f = font(sz)
    l, t, r, b = f.getbbox(txt)
    w, h = r - l + 2 * pad, b - t + 2 * pad
    im = Image.new("RGBA", (w + 8, h + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if box:
        d.rounded_rectangle((0, 0, w, h), 14, fill=box)
    else:
        d.text((pad - l + 3, pad - t + 3), txt, font=f, fill=(0, 0, 0, 170))
    d.text((pad - l, pad - t), txt, font=f, fill=fill)
    return np.array(im)


def screen_xy(lat, lon, cam):
    cx, cy = merc(cam[0], cam[1], cam[2]); px, py = merc(lat, lon, cam[2])
    return px - cx + W / 2, py - cy + H / 2


def draw_overlays(fr, t, cam, spec, beats, words):
    # citac kamery (vlavo dole) + atribucia
    alt = 45.0 * 2 ** (11.8 - cam[2])
    alts = f"{alt:,.0f} km" if alt >= 10 else f"{alt:.1f} km"
    paste_rgba(fr, text_rgba(f"{dms(cam[0], 'N', 'S')}  {dms(cam[1], 'E', 'W')}   ALT {alts}", 30,
                             fill=(255, 255, 255, 230)), 40, 1770)
    paste_rgba(fr, text_rgba("Imagery: Esri, Maxar, Earthstar Geographics", 22, fill=(255, 255, 255, 150)), 40, 1830)
    # vyhladavaci riadok: pise suradnice 0,15-1,4 s, drzi do konca 1. beatu
    b0 = beats[0]
    hold = float(spec.get("intro_hold", 2.3)) if spec.get("v2") else b0["t1"]   # v2: banner zmizne, ked kamera doleti
    pat = open_pattern(spec)
    if pat:                                                   # studeny start: hak drzi celu 1. vetu, suradnice za 0,5 s
        hold = b0["t1"] - 0.1
    if spec.get("outro") == "loop":                           # v2: koniec = globus + (volitelne) otazka pre divaka
        tau = spec.get("_total", 1e9) - t
        if tau < 0.45:
            paste_rgba(fr, search_bar("", True), 60, 130, ease(min(1.0, (0.45 - tau) / 0.3)))
        ot = spec.get("outro_text")
        if ot and tau < 1.5:
            for i, ln in enumerate(ot if isinstance(ot, list) else [ot]):
                lab = text_rgba(ln, 84, fill=(255, 214, 0, 255) if i else (255, 255, 255, 255), box=(0, 0, 0, 185))
                paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), 330 + i * 130, ease(min(1.0, (1.5 - tau) / 0.3)))
        if not ot and spec.get("hook") and tau < 0.45:        # bez otazky: hak sa vrati -> posledny snimok = prvy
            hw = spec["hook"].split()
            cut = len(hw) if len(spec["hook"]) <= 12 or len(hw) < 2 else min(
                range(1, len(hw)), key=lambda c: max(len(" ".join(hw[:c])), len(" ".join(hw[c:]))))
            ua = ease(min(1.0, (0.45 - tau) / 0.4))
            if open_pattern(spec):                            # studeny start: presne ako snimok 0
                hook_title(fr, 0.0, [" ".join(hw[:cut]), " ".join(hw[cut:])], open_pattern(spec), ua)
            else:
                for i, ln in enumerate([" ".join(hw[:cut]), " ".join(hw[cut:])]):
                    if ln:
                        lab = text_rgba(ln, 104, fill=(255, 214, 0, 255) if i else (255, 255, 255, 255), box=(0, 0, 0, 185))
                        paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), 300 + i * 150 - int(25 * ua), ua)
    if t < hold + 0.3:
        s = spec["coords"]
        k = int(len(s) * min(1.0, max(0.0, t / 0.5 if pat else (t - 0.15) / 1.25)))
        a = 1.0 if t < hold - 0.1 else max(0.0, 1 - (t - hold + 0.1) / 0.4)
        paste_rgba(fr, search_bar(s[:k], k < len(s)), 60, 130, a)
        if spec.get("series_no") is not None:                 # odznak serie nad pravym koncom vyhladavaca
            bd = badge(int(spec["series_no"]))
            paste_rgba(fr, bd, 60 + 955 - (bd.shape[1] - 8), 130 + 8 - 12 - (bd.shape[0] - 8),
                       a * ease(min(1.0, max(0.0, (t - 0.2) / 0.3))))
        # titulok hooku: velky text od prvej sekundy, aby bolo hned jasne, preco pozerat
        if spec.get("hook"):
            hw = spec["hook"].split()
            cut = len(hw) if len(spec["hook"]) <= 12 or len(hw) < 2 else min(
                range(1, len(hw)), key=lambda c: max(len(" ".join(hw[:c])), len(" ".join(hw[c:]))))
            if pat:
                hook_title(fr, t, [" ".join(hw[:cut]), " ".join(hw[cut:])], pat, a)
            else:
                for i, ln in enumerate([" ".join(hw[:cut]), " ".join(hw[cut:])]):
                    if ln:
                        lab = text_rgba(ln, 104, fill=(255, 214, 0, 255) if i else (255, 255, 255, 255), box=(0, 0, 0, 185))
                        paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), 300 + i * 150 - int(25 * (1 - ease(min(1, t / 0.25)))), a)
    for b in beats:
        if not (b["t0"] - 0.1 <= t < b["t1"] + 0.1):
            continue
        if "ruler" in b:
            r = b["ruler"]; ts = word_at(words, b, r.get("on"), 0.4)
            if t >= ts:
                u = ease((t - ts) / 0.6)
                half = r["km"] * 500 / m_per_px(r["lat"], cam[2])
                x, y = screen_xy(r["lat"], r["lon"], cam)
                xa, xb = x - half, x - half + 2 * half * u
                yl = y + 60
                cv2.line(fr, (int(xa), int(yl)), (int(xb), int(yl)), (255, 255, 255), 6, cv2.LINE_AA)
                for xx in (xa, xb):
                    cv2.line(fr, (int(xx), int(yl - 24)), (int(xx), int(yl + 24)), (255, 255, 255), 6, cv2.LINE_AA)
                if u > 0.1:                                   # cislo sa napocitava spolu s pravitkom
                    m = re.match(r"^(\d+)(.*)$", r["label"])
                    txt = f"{round(int(m.group(1)) * min(1.0, u / 0.95))}{m.group(2)}" if m else r["label"]
                    lab = text_rgba(txt, 64, fill=(255, 255, 255, 255), box=(0, 0, 0, 160))
                    paste_rgba(fr, lab, int(x - lab.shape[1] / 2), int(yl - 150), min(1, (u - 0.1) / 0.2))
        if "rings" in b:
            r = b["rings"]; ts = word_at(words, b, r.get("on"), 0.3)
            if t >= ts:
                x, y = screen_xy(r["lat"], r["lon"], cam)
                for i, km in enumerate(r["km"]):
                    u = ease((t - ts - i * 0.18) / 0.55)
                    if u <= 0:
                        continue
                    rad = km * 1000 / m_per_px(r["lat"], cam[2])
                    cv2.ellipse(fr, (int(x), int(y)), (int(rad), int(rad)), -90, 0, 360 * u, RED, 7, cv2.LINE_AA)
        if "tag" in b:
            r = b["tag"]; ts = word_at(words, b, r.get("on"), 0.5)
            if ts <= t < b["t1"]:                             # do konca beatu, nie do preletu k dalsiemu cielu
                u = ease((t - ts) / 0.35) * min(1.0, (b["t1"] - t) / 0.25)
                x, y = screen_xy(r["lat"], r["lon"], cam)
                cv2.circle(fr, (int(x), int(y)), int(16 * u) + 1, RED, -1, cv2.LINE_AA)
                cv2.circle(fr, (int(x), int(y)), int(16 * u) + 1, (255, 255, 255), 4, cv2.LINE_AA)
                cv2.line(fr, (int(x), int(y - 20)), (int(x), int(y - 20 - 150 * u)), (255, 255, 255), 4, cv2.LINE_AA)
                lab = text_rgba(r["label"], 66, fill=(255, 255, 255, 255), box=(214, 40, 40, 235))
                paste_rgba(fr, lab, int(x - lab.shape[1] / 2), int(y - 20 - 150 * u - lab.shape[0]), u)
        if "stamp" in b:
            r = b["stamp"]; ts = word_at(words, b, r.get("on"), 0.5)
            if ts <= t < b["t1"] and not any(c0 - 0.1 <= t < c1 for c0, c1, _ in ORBI.get("cards", [])):   # nie pod fotkou
                u = ease((t - ts) / 0.3) * min(1.0, (b["t1"] - t) / 0.25)
                lab = text_rgba(r["label"], 70, fill=(255, 255, 255, 255), box=(0, 0, 0, 170))
                paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), 330 - int(30 * (1 - u)), u)
        if "scale" in b and b["scale"].get("poly_km") and t < b["t1"]:
            # porovnanie velkosti: obrys mesta/krajiny v skutocnej mierke, vycentrovany na miesto
            r = b["scale"]; ts = word_at(words, b, r.get("on"), 0.4)
            if t >= ts:
                st = spec.get("start") or b["cam"]
                x0, y0 = screen_xy(st["lat"], st["lon"], cam); s = 1000 / m_per_px(st["lat"], cam[2])
                pts = np.array([[x0 + p[0] * s, y0 - p[1] * s] for p in r["poly_km"]], np.float32)
                part = poly_part(pts, ease((t - ts) / 0.8))
                soft_shadow(fr, part, 12, 0.55)
                cv2.polylines(fr, [np.round(part * 4).astype(np.int32)], False, YEL, 6, cv2.LINE_AA, 2)
                u = (t - ts - 0.5) / 0.3
                if u > 0 and r.get("name"):
                    lab = text_rgba(r["name"], 52, fill=(20, 20, 20, 255), box=(255, 214, 40, 240), pad=14)
                    ly = max(240, int(pts[:, 1].min() - (lab.shape[0] - 8) / 2))
                    paste_rgba(fr, lab, int(pts[:, 0].mean() - lab.shape[1] / 2), ly, min(1.0, u))


def hook_title(fr, t, lines, pat, a=1.0):
    """hak pri studenom starte: citatelny uz na snimku 0. snap = cervena peciatka (dopad 1,18 -> 1), inak dva riadky
    (biely + zlty) a druhy riadok dobehne zboku za 0,3 s (pohyb do 0,5 s)."""
    if a <= 0:
        return
    if pat == "snap":
        s = 1 + 0.18 * (1 - ease(min(1.0, t / 0.22)))
        for i, ln in enumerate(l for l in lines if l):
            k = ("hookstamp", ln, i)
            if k not in _sb:
                im, p = rotate_rgba(text_rgba(ln, 112, fill=(255, 255, 255, 255), box=(214, 40, 40, 240)), -4 if i == 0 else 3)
                _sb[k] = im
            paste_scaled(fr, _sb[k], W / 2, 380 + i * 160, s, a)
        return
    for i, ln in enumerate(lines):
        if ln:
            k = ("hookline", ln, i)
            if k not in _sb:
                _sb[k] = text_rgba(ln, 104, fill=(255, 214, 0, 255) if i else (255, 255, 255, 255), box=(0, 0, 0, 185))
            lab = _sb[k]
            s = 1 + 0.1 * (1 - ease(min(1.0, t / 0.35))) if i else 1.0      # zlty riadok dosadne (citatelny od 0 s)
            paste_scaled(fr, lab, W / 2, 300 + i * 150 + lab.shape[0] / 2, s, a)


_mg = {}
def mini_globe(lat0, lon0, R):
    """maly globus (RGBA) so stredom na mieste - locator pri studenom starte"""
    n = 2 * R + 60
    if n not in _mg:
        _mg[n] = np.mgrid[0:n, 0:n].astype(np.float32)
    yy, xx = _mg[n]
    tex = globe_tex(); m = tex.shape[0]
    x = (xx - n / 2) / R; y = -(yy - n / 2) / R
    rho = np.sqrt(x * x + y * y); c = np.arcsin(np.clip(rho, 0, 1))
    p0, l0 = math.radians(lat0), math.radians(lon0)
    rs = np.where(rho == 0, 1e-9, rho)
    lat = np.arcsin(np.clip(np.cos(c) * math.sin(p0) + y * np.sin(c) * math.cos(p0) / rs, -1, 1))
    lon = l0 + np.arctan2(x * np.sin(c), rs * np.cos(c) * math.cos(p0) - y * np.sin(c) * math.sin(p0))
    latc = np.clip(lat, -1.4844, 1.4844)
    mx = ((np.degrees(lon) + 180) % 360) / 360 * m
    my = (1 - np.arcsinh(np.tan(latc)) / math.pi) / 2 * m
    img = cv2.remap(tex, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    img = img.astype(np.float32) * np.clip(np.cos(c) * 0.55 + 0.6, 0, 1)[..., None]
    rim = np.exp(-np.abs(rho - 1) * R / 6.0)
    img = img + rim[..., None] * np.array([255, 170, 90], np.float32) * 0.6
    alpha = np.clip((1 - rho) * R + 0.5, 0, 1) + np.exp(-np.clip(rho - 1, 0, None) * R / 10.0) * (rho >= 1) * 0.8
    out = np.dstack([np.clip(img[..., ::-1], 0, 255), np.clip(alpha, 0, 1) * 255])   # RGBA ako text_rgba
    return out.astype(np.uint8)


def punch(fr, k):
    """digitalny zoom do stredu (uder kamery)"""
    M = np.float32([[k, 0, (1 - k) * W / 2], [0, k, (1 - k) * H / 2]])
    return cv2.warpAffine(fr, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def flash(fr, t, t0, dur=0.12, k=0.45):
    if 0 <= t - t0 < dur:
        f = k * (1 - (t - t0) / dur) ** 2
        fr[:] = fr * (1 - f) + 255 * f


def draw_open(fr, t, cam, spec, beats, words, pat, h2):
    """studeny start: bliesk pri udere dnu, locator (maly globus <= 1 s), druhy hak v 4.-8. s (bliesk + peciatka)"""
    if pat:
        for k, a, *_ in open_keys(spec, beats):
            if k == "snap":
                flash(fr, t, a, 0.1, 0.35)
    if pat == "locator" and LOC_T[0] <= t < LOC_T[1]:
        st = spec.get("start") or beats[0]["cam"]
        u = (t - LOC_T[0]) / (LOC_T[1] - LOC_T[0])
        sc = back_ease(t - LOC_T[0], 0.25) * min(1.0, (LOC_T[1] - t) / 0.2)
        g = mini_globe(st["lat"], st["lon"] + 14 * (1 - u), 150)
        gx, gy = W - 230, 790
        if sc > 0.05:
            px, py = screen_xy(st["lat"], st["lon"], cam)
            cv2.line(fr, (int(gx), int(gy)), (int(px), int(py)), (255, 255, 255), 3, cv2.LINE_AA)
            paste_scaled(fr, g, gx, gy, sc)
            rr = int((14 + 30 * ((t - LOC_T[0]) % 0.5) / 0.5) * sc)
            cv2.circle(fr, (int(gx), int(gy)), 12, RED, -1, cv2.LINE_AA)
            cv2.circle(fr, (int(gx), int(gy)), rr, RED, 4, cv2.LINE_AA)
    h = spec.get("hook2")
    if h2 is None or not h or t < h2:
        return
    b = beats[min(len(beats) - 1, int(h.get("beat", 1)))]
    end = b["t1"] - 0.05
    if t >= end:
        return
    flash(fr, t, h2, 0.12, 0.45)
    if any(c0 - 0.1 <= t < c1 for c0, c1, _ in ORBI.get("cards", [])):   # fotka prisla po hake: peciatka ustupi
        return
    y = 420
    words_ = str(h["label"]).split()
    cut = len(words_) if len(h["label"]) <= 13 or len(words_) < 2 else min(
        range(1, len(words_)), key=lambda c: max(len(" ".join(words_[:c])), len(" ".join(words_[c:]))))
    for i, ln in enumerate([" ".join(words_[:cut]), " ".join(words_[cut:])]):
        dt = t - h2 - 0.5 * i                                 # druhy riadok dopadne o 0,5 s neskor (dalsia udalost)
        if not ln or dt < 0:
            continue
        sc = 1 + 0.4 * (1 - back_ease(dt, 0.22)) if dt < 0.22 else 1.0
        al = min(1.0, dt / 0.06, (end - t) / 0.25)
        k = ("hook2", ln, i)
        if k not in _sb:
            _sb[k] = rotate_rgba(text_rgba(ln, 96, fill=(20, 20, 20, 255), box=(255, 214, 0, 245)), 3 if i == 0 else -2)[0]
        paste_scaled(fr, _sb[k], W / 2, y + i * 140, sc, al)


def badge(no):
    k = ("badge", no)
    if k not in _sb:
        _sb[k] = text_rgba(f"ORBIT #{no:03d}", 34, fill=(255, 214, 40, 255), box=(0, 0, 0, 190), pad=12)
    return _sb[k]


def poly_part(pts, u):
    """Uzavrety obrys nakresleny do podielu u (0..1) obvodu - animacia kreslenia ciary."""
    pts = np.vstack([pts, pts[:1]])
    seg = np.hypot(*np.diff(pts, axis=0).T); cum = np.concatenate([[0], np.cumsum(seg)])
    L = cum[-1] * min(1.0, max(0.0, u))
    i = int(np.searchsorted(cum, L, side="right")) - 1
    if i >= len(seg):
        return pts
    f = (L - cum[i]) / max(seg[i], 1e-6)
    return np.vstack([pts[:i + 1], pts[i] + (pts[i + 1] - pts[i]) * f])


def roi(pts, pad):
    x0, y0 = np.floor(pts.min(0) - pad).astype(int); x1, y1 = np.ceil(pts.max(0) + pad).astype(int)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    return (x0, y0, x1, y1) if x1 > x0 + 2 and y1 > y0 + 2 else None


def soft_shadow(fr, pts, thick, strength):
    bb = roi(pts, 30)
    if bb is None or len(pts) < 2:
        return
    x0, y0, x1, y1 = bb
    lay = np.zeros((y1 - y0, x1 - x0), np.float32)
    cv2.polylines(lay, [np.round((pts + (2 - x0, 4 - y0)) * 4).astype(np.int32)], False, 1.0, thick, cv2.LINE_AA, 2)
    lay = cv2.GaussianBlur(lay, (0, 0), 4)
    fr[y0:y1, x0:x1] *= (1 - strength * np.clip(lay, 0, 1))[..., None]


def feature_px(spec, cam):
    """Obrys samotneho miesta (spec["shape"] = [[lat, lon], ...]) v pixeloch; inak kruh feature_km/2."""
    if spec.get("shape") and len(spec["shape"]) >= 12:          # 4 body z OSM = trojuholnik, nie obrys -> kruh
        return np.array([screen_xy(la, lo, cam) for la, lo in spec["shape"]], np.float32)
    st = spec.get("start") or spec["beats"][0]["cam"]
    x0, y0 = screen_xy(st["lat"], st["lon"], cam)
    R = float(spec.get("feature_km") or 20) / 2 * 1.05 * 1000 / m_per_px(st["lat"], cam[2])
    a = np.linspace(0, 2 * math.pi, 72, endpoint=False) - math.pi / 2
    return np.stack([x0 + R * np.cos(a), y0 + R * np.sin(a)], 1).astype(np.float32)


IMPACT_FALL = 0.85                                           # let meteoritu pred dopadom (s)


def impact_time(b, words):
    return word_at(words, b, b["impact"].get("on"), 0.6)


def draw_impact(fr, t, cam, spec, beats, words):
    # dopad: ohnivy meteorit priletí zhora sprava, bliesk, tlakova vlna, prach, otras kamery
    for b in beats:
        if "impact" not in b:
            continue
        th = impact_time(b, words); dt = t - th
        if not (-IMPACT_FALL <= dt < 2.2):
            continue
        st = spec.get("start") or b["cam"]
        x, y = screen_xy(st["lat"], st["lon"], cam)
        R = max(80.0, float(spec.get("feature_km") or 20) / 2 * 1000 / m_per_px(st["lat"], cam[2]))
        if 0 <= dt < 0.45:                                   # otras
            k = (1 - dt / 0.45) ** 2
            dx, dy = int(26 * k * math.sin(dt * 95)), int(20 * k * math.cos(dt * 77))
            fr[:] = np.roll(fr, (dy, dx), (0, 1))
        if dt < 0:
            u = (1 + dt / IMPACT_FALL) ** 1.2                    # zrychluje
            sx, sy = x + 0.4 * W, y - 0.6 * H                     # start na okraji obrazovky vpravo hore
            hx, hy = sx + (x - sx) * u, sy + (y - sy) * u
            lay = np.zeros((H, W, 3), np.float32)
            n = 30
            for i in range(n):                                   # chvost: od hlavy dozadu, slabne a rednie
                f = i / n; q = u - 0.3 * f
                px, py = sx + (x - sx) * q, sy + (y - sy) * q
                col = (40 + 140 * (1 - f) ** 2, 110 + 130 * (1 - f), 255 * (1 - 0.4 * f))
                cv2.circle(lay, (int(px), int(py)), int(34 * (1 - f) + 5), col, -1, cv2.LINE_AA)
            lay = cv2.GaussianBlur(lay, (0, 0), 12) * 1.7
            cv2.circle(lay, (int(hx), int(hy)), 26, (235, 250, 255), -1, cv2.LINE_AA)
            fr += cv2.GaussianBlur(lay, (0, 0), 3)
            continue
        lay = np.zeros((H, W, 3), np.float32)
        g = max(0.0, 1 - dt / 1.3) ** 1.5                        # ohnova gula v strede: biele jadro, oranzovy okraj
        rb = R * (0.18 + 0.22 * ease(min(1, dt / 0.35)))
        cv2.circle(lay, (int(x), int(y)), int(rb), (30, 100, 255), -1, cv2.LINE_AA)
        cv2.circle(lay, (int(x), int(y)), int(rb * 0.5), (200, 240, 255), -1, cv2.LINE_AA)
        lay = cv2.GaussianBlur(lay, (0, 0), max(5.0, rb * 0.35)) * 1.3 * g
        for i, (sp, col) in enumerate(((1.0, (200, 235, 255)), (0.72, (40, 120, 255)))):  # dve tlakove vlny
            u = ease(min(1.0, dt / (0.9 + 0.3 * i)))
            rr = int(R * (0.2 + 1.3 * u) * sp)
            a = max(0.0, 1 - dt / (1.1 + 0.3 * i))
            if a > 0 and rr > 2:
                cv2.circle(lay, (int(x), int(y)), rr, tuple(c * a for c in col), int(8 + 12 * (1 - u)), cv2.LINE_AA)
        rng = np.random.default_rng(3)                           # zhave ulomky letia von a hasnu
        for _ in range(70):
            ang = rng.uniform(0, 2 * math.pi); v = rng.uniform(0.3, 1.1) * R
            d = v * (1 - math.exp(-dt * 3.5)); a = max(0.0, 1 - dt / rng.uniform(0.7, 1.4))
            if a > 0:
                c, s_ = math.cos(ang), math.sin(ang)
                cv2.line(lay, (int(x + 0.75 * d * c), int(y + 0.75 * d * s_)), (int(x + d * c), int(y + d * s_)),
                         (60 * a, 170 * a, 255 * a), int(rng.uniform(4, 10)), cv2.LINE_AA)
        fr += cv2.GaussianBlur(lay, (0, 0), 2)
        if dt < 0.35:                                            # biely bliesk cez cely obraz
            fl = (1 - dt / 0.35) ** 2
            fr[:] = fr * (1 - 0.75 * fl) + 255 * 0.75 * fl


# ---------------------------------------------------------------- efekty k slovam (b["fx"] = [{kind, on, ...}])
def back_ease(dt, d=0.35):
    u = min(1.0, max(0.0, dt / d)) - 1
    return 1 + 2.70158 * u ** 3 + 1.70158 * u ** 2 if dt > 0 else 0.0


def paste_scaled(fr, rgba, cx, cy, s, alpha=1.0):
    h, w = rgba.shape[:2]
    if s <= 0.03 or alpha <= 0:
        return
    im = cv2.resize(rgba, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_LINEAR)
    paste_rgba(fr, im, int(cx - im.shape[1] / 2), int(cy - im.shape[0] / 2), alpha)


def glyph(txt, sz, fill, stroke=(0, 0, 0, 255), sw=8):
    k = ("glyph", txt, sz, fill)
    if k not in _sb:
        f = font(sz); l, t_, r, b = f.getbbox(txt, stroke_width=sw)
        im = Image.new("RGBA", (r - l + 12, b - t_ + 12), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((6 - l, 6 - t_), txt, font=f, fill=fill, stroke_width=sw, stroke_fill=stroke)
        _sb[k] = np.array(im)
    return _sb[k]


def bubble(ph):
    k = ("bubble", ph)
    if k not in _sb:
        im = Image.new("RGBA", (320, 230), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        d.polygon([(70, 150), (130, 150), (40, 222)], fill=(255, 255, 255, 245))
        d.rounded_rectangle((6, 6, 314, 170), 70, fill=(255, 255, 255, 245), outline=(30, 30, 30, 255), width=6)
        d.rectangle((70, 160, 128, 172), fill=(255, 255, 255, 245))
        for i in range(3):                                   # tri bodky "niekto pise"
            y = 88 - 16 * max(0.0, math.sin(2 * math.pi * (ph / 12 - i * 0.18)))
            d.ellipse((92 + i * 56 - 17, y - 17, 92 + i * 56 + 17, y + 17), fill=(70, 70, 70, 255))
        _sb[k] = np.array(im)
    return _sb[k]


def follow_btn(done):
    k = ("follow", done)
    if k not in _sb:
        txt = "FOLLOWING" if done else "+  FOLLOW"
        f = font(64); l, t_, r, b = f.getbbox(txt)
        w, h = r - l + 110, 130
        im = Image.new("RGBA", (w + 8, h + 8), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        d.rounded_rectangle((4, 4, w, h), 62, fill=(235, 235, 235, 250) if done else (254, 44, 85, 255))
        d.text((4 + w / 2, 4 + h / 2), txt, font=f, fill=(40, 40, 40, 255) if done else (255, 255, 255, 255), anchor="mm")
        _sb[k] = np.array(im)
    return _sb[k]


_cracks = {}
def crack_paths():
    """Praskliny z miesta dopadu v jednotkach polomeru utvaru (seed pevny -> rovnake v kazdom snimku)."""
    if not _cracks:
        rng = np.random.default_rng(7); out = []
        for i in range(10):
            a = 2 * math.pi * i / 10 + rng.uniform(-0.25, 0.25); p = [(0.0, 0.0)]; L = rng.uniform(0.8, 1.25)
            for k in range(9):
                a += rng.uniform(-0.45, 0.45); x, y = p[-1]
                p.append((x + L / 9 * math.cos(a), y + L / 9 * math.sin(a)))
                if k in (3, 6) and rng.random() < 0.7:          # odbocka
                    b_ = a + rng.choice([-1, 1]) * rng.uniform(0.5, 1.0); q = [p[-1]]
                    for _ in range(3):
                        b_ += rng.uniform(-0.4, 0.4); x2, y2 = q[-1]
                        q.append((x2 + L / 12 * math.cos(b_), y2 + L / 12 * math.sin(b_)))
                    out.append((k / 9, np.array(q, np.float32)))
            out.append((0.0, np.array(p, np.float32)))
        _cracks["p"] = out
    return _cracks["p"]


def open_part(pts, u):
    seg = np.hypot(*np.diff(pts, axis=0).T); cum = np.concatenate([[0], np.cumsum(seg)])
    L = cum[-1] * min(1.0, max(0.0, u)); i = int(np.searchsorted(cum, L, side="right")) - 1
    if i >= len(seg):
        return pts
    f = (L - cum[i]) / max(seg[i], 1e-6)
    return np.vstack([pts[:i + 1], pts[i] + (pts[i + 1] - pts[i]) * f])


def glow_lines(fr, polys, col, thick, closed=False, core=(255, 250, 230), alpha=1.0):
    polys = [p for p in polys if len(p) >= 2]
    if not polys or alpha <= 0:
        return
    bb = roi(np.vstack(polys), 40)
    if bb is None:
        return
    x0, y0, x1, y1 = bb
    lay = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
    pi = [np.round((p - (x0, y0)) * 4).astype(np.int32) for p in polys]
    cv2.polylines(lay, pi, closed, col, thick * 2, cv2.LINE_AA, 2)
    lay = cv2.GaussianBlur(lay, (0, 0), 6) * 1.3
    cv2.polylines(lay, pi, closed, core, max(2, thick // 2), cv2.LINE_AA, 2)
    fr[y0:y1, x0:x1] += lay * alpha


def fx_time(b, f, words):
    return word_at(words, b, f.get("on"), 0.4)


def sepia_window(beats, words):
    """(zaciatok, koniec) pretacania casu: od slova rewind po vodu/dnesok v dalsom beate, inak koniec beatu."""
    for i, b in enumerate(beats):
        for f in b.get("fx", []):
            if f["kind"] == "rewind":
                t0 = fx_time(b, f, words); t1 = b["t1"]
                for b2 in beats[i:i + 2]:
                    for f2 in b2.get("fx", []):
                        if f2["kind"] == "water":
                            t1 = fx_time(b2, f2, words) + 0.5
                return t0, t1
    return None


def draw_fx(fr, t, cam, spec, beats, words):
    st = spec.get("start") or beats[0]["cam"]
    cx, cy = screen_xy(st["lat"], st["lon"], cam)
    R = max(80.0, float(spec.get("feature_km") or 20) / 2 * 1000 / m_per_px(st["lat"], cam[2]))
    sw = sepia_window(beats, words)
    if sw and sw[0] <= t < sw[1] + 0.5:                      # minulost: sepia, pri navrate plynulo spat
        a = 0.85 * min(1.0, (t - sw[0]) / 0.4, (sw[1] + 0.5 - t) / 0.5)
        gray = fr.mean(2, keepdims=True)
        fr[:] = fr * (1 - a) + gray * np.array([0.72, 0.93, 1.15], np.float32) * a
    for b in beats:
        if not (b["t0"] - 0.1 <= t < b["t1"] + 0.1):
            continue
        out = min(1.0, max(0.0, (b["t1"] + 0.1 - t) / 0.35))   # vsetko zmizne s koncom beatu
        for f in b.get("fx", []):
            ts = fx_time(b, f, words); dt = t - ts
            if dt < 0:
                continue
            k = f["kind"]
            if k == "trace":                                  # obkreslenie utvaru ziarou
                glow_lines(fr, [poly_part(feature_px(spec, cam), ease(dt / 0.9))], YEL, 10, alpha=out)
            elif k == "ask":                                  # otazniky vyskakuju okolo miesta
                cols = ((255, 214, 40, 255), (255, 255, 255, 255), (78, 240, 255, 255))
                for i, (ang, sz) in enumerate(((-55, 170), (-115, 130), (200, 150), (25, 120), (150, 110))):
                    s = back_ease(dt - 0.13 * i)
                    if s <= 0.03:
                        continue
                    g, p = rotate_rgba(glyph("?", sz, cols[i % 3]), 14 * math.sin(t * 7 + i * 1.7), s)   # kyvanie
                    rr = min(R, 400)                          # pri velkom utvare by otazniky vypadli z obrazu
                    x = min(W - 100, max(100, cx + rr * math.cos(math.radians(ang))))
                    y = min(H - 600, max(300, cy + 0.9 * rr * math.sin(math.radians(ang))))
                    y -= 25 * min(1.0, dt / 1.5)                  # pomaly stupaju
                    paste_rgba(fr, g, int(x - g.shape[1] / 2), int(y + 10 * math.sin(t * 5 + i) - g.shape[0] / 2), out)
            elif k == "speech":                               # bublina: niekto prave pise
                ph = int(t * 12) % 12
                paste_scaled(fr, bubble(ph), cx + 0.45 * R + 60, cy - 0.75 * R, back_ease(dt), out)
            elif k == "rewind":                               # pretacanie: pocitadlo rokov + pasy ako na VHS
                end = min(1.4, max(0.5, ((word_at(words, b, b["stamp"]["on"], 0.5) if "stamp" in b else ts + 1.4) - ts - 0.05)))
                if dt < end:
                    v = int(f["n"] * ease(min(1.0, dt / (end * 0.55))))   # rychlo na cielove cislo, potom drzi
                    lab = text_rgba(f"{v:,} YEARS AGO", 70, fill=(255, 255, 255, 255), box=(0, 0, 0, 170))
                    paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), 330)
            elif k == "cracks":                               # zhave praskliny sa rozbehnu z miesta dopadu
                g = ease(dt / 0.55); al = out * max(0.0, min(1.0, (2.6 - dt) / 0.6))
                if al > 0:
                    ps = []
                    for s0, p in crack_paths():
                        u = (g - s0) / max(0.05, 1 - s0)
                        if u > 0:
                            ps.append(np.array([cx, cy], np.float32) + open_part(p, u) * R)
                    bb = roi(np.vstack(ps), 10) if ps else None
                    if bb:
                        x0, y0, x1, y1 = bb
                        m = np.zeros((y1 - y0, x1 - x0), np.float32)
                        cv2.polylines(m, [np.round((p - (x0, y0)) * 4).astype(np.int32) for p in ps], False, 1.0, 9, cv2.LINE_AA, 2)
                        fr[y0:y1, x0:x1] *= (1 - 0.85 * al * m)[..., None]
                    glow_lines(fr, ps, (30, 110, 255), 4, core=(120, 210, 255), alpha=al * 0.9)
            elif k == "water":                                # voda zaleje utvar od stredu, s vlnkami
                al = out * max(0.0, min(1.0, (2.6 - dt) / 0.7)) * 0.55
                pts = feature_px(spec, cam); c = pts.mean(0)
                pp = c + (pts - c) * ease(min(1.0, dt / 1.1))
                bb = roi(pp, 4)
                if bb and al > 0:
                    x0, y0, x1, y1 = bb
                    m = np.zeros((y1 - y0, x1 - x0), np.float32)
                    cv2.fillPoly(m, [np.round((pp - (x0, y0)) * 16).astype(np.int32)], 1.0, cv2.LINE_AA, 4)
                    m = cv2.GaussianBlur(m, (0, 0), 3)
                    d = np.hypot(_xx[y0:y1, x0:x1] - c[0], _yy[y0:y1, x0:x1] - c[1])
                    rip = 0.5 + 0.5 * np.sin(d / 16 - dt * 7)
                    col = np.array([215, 140, 30], np.float32) + rip[..., None] * np.array([40, 60, 40], np.float32)
                    a = (al * m)[..., None]
                    fr[y0:y1, x0:x1] = fr[y0:y1, x0:x1] * (1 - a) + col * a
            elif k == "eye":                                  # oko okolo utvaru, potom zmurkne
                Rx, Ry = 1.3 * R, 0.68 * R
                xs = np.linspace(-Rx, Rx, 60)
                bl = 1 - math.sin(math.pi * min(1.0, max(0.0, (dt - 1.0) / 0.3)))   # 1 otvorene, 0 zatvorene
                prof = Ry * (1 - (xs / Rx) ** 2)
                up = np.stack([cx + xs, cy - prof * (2 * bl - 1)], 1).astype(np.float32)
                lo = np.stack([cx + xs, cy + prof], 1).astype(np.float32)
                if bl < 0.98:                                 # vecko
                    lid = np.vstack([np.stack([cx + xs, cy - prof], 1), up[::-1]]).astype(np.float32)
                    cv2.fillPoly(fr, [np.round(lid * 16).astype(np.int32)], (60, 95, 80), cv2.LINE_AA, 4)
                d = ease(dt / 0.6)
                lash = [np.array([up[j], up[j] + (0, -55 * bl - 10)], np.float32) for j in range(12, 49, 6)] if d >= 1 else []
                glow_lines(fr, [open_part(up, d), open_part(lo, d)] + lash, (255, 255, 255), 9, core=(255, 255, 255), alpha=out)
            elif k == "scan":                                 # nahradny efekt: satelit skenuje miesto (ramik + ciara)
                rr = min(R, 420)
                x0, x1 = max(70.0, cx - rr), min(W - 70.0, cx + rr)
                y0, y1 = max(300.0, cy - rr), min(H - 620.0, cy + rr)
                s = ease(min(1.0, dt / 0.35)); L = 70
                cs = []
                for px, py, sx, sy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
                    px -= sx * 60 * (1 - s); py -= sy * 60 * (1 - s)    # rohy priletia zvonka
                    cs.append(np.array([[px, py + sy * L], [px, py], [px + sx * L, py]], np.float32))
                glow_lines(fr, cs, CYAN, 7, core=(255, 255, 230), alpha=out * s)
                u = (dt - 0.25) / 1.1
                if 0 <= u < 1:
                    y = y0 + (y1 - y0) * ease(u); ya = int(max(0, y - 110)); xa, xb = int(x0), int(x1)
                    if int(y) > ya:
                        g = (np.linspace(0, 0.35, int(y) - ya, dtype=np.float32) * out)[:, None, None]
                        fr[ya:int(y), xa:xb] = fr[ya:int(y), xa:xb] * (1 - g) + np.array(CYAN, np.float32) * g
                    glow_lines(fr, [np.array([[x0, y], [x1, y]], np.float32)], CYAN, 6, alpha=out)
                if dt < 1.6:
                    lab = text_rgba("SCANNING" + "." * (int(dt * 6) % 4), 38, fill=(78, 240, 255, 255), box=(0, 0, 0, 140), pad=10)
                    paste_rgba(fr, lab, int(x0), int(y0 - lab.shape[0] - 14), out)
            elif k == "pulse":                                # nahradny efekt: sonarovy ping z miesta
                a = np.linspace(0, 2 * math.pi, 90, endpoint=False)
                for j in range(3):
                    u = (dt - 0.3 * j) / 1.4
                    if 0 <= u < 1:
                        r = 30 + min(R, 480) * 1.1 * ease(u)
                        ring = np.stack([cx + r * np.cos(a), cy + r * np.sin(a)], 1).astype(np.float32)
                        glow_lines(fr, [ring], CYAN, max(2, int(8 * (1 - u))), closed=True, alpha=out * (1 - u))
                s = back_ease(dt, 0.3)
                cr = [np.array([[cx + sx * 14 * s, cy + sy * 14 * s], [cx + sx * 46 * s, cy + sy * 46 * s]], np.float32)
                      for sx, sy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                glow_lines(fr, cr, CYAN, 5, core=(255, 255, 230), alpha=out)
            elif k == "depth":                                # hlbkomer: znacka klesa ku dnu, jama tmavne
                cd = min(1.6, max(0.5, b["t1"] - 0.6 - (ts + 0.3)))          # pocitadlo dobehne pred koncom beatu
                rr = min(R, 420); u = ease(min(1.0, max(0.0, dt - 0.3) / cd))
                m = np.zeros((H, W), np.float32)
                cv2.fillPoly(m, [np.round(feature_px(spec, cam) * 16).astype(np.int32)], 1.0, cv2.LINE_AA, 4)
                bb = roi(feature_px(spec, cam), 30)
                if bb:
                    x0, y0, x1, y1 = bb
                    mm = cv2.GaussianBlur(m[y0:y1, x0:x1], (0, 0), 12)
                    d = np.clip(1 - np.hypot(_xx[y0:y1, x0:x1] - cx, _yy[y0:y1, x0:x1] - cy) / max(rr, 1), 0, 1)
                    a = (mm * (0.25 + 0.45 * d) * u * out)[..., None]          # do stredu tmavsie = hlbsie
                    fr[y0:y1, x0:x1] = fr[y0:y1, x0:x1] * (1 - a) + np.array([70, 25, 5], np.float32) * a
                gx = min(W - 170.0, cx + rr + 90); top = max(450.0, cy - 0.8 * rr); bot = min(H - 650.0, top + 640)
                g = ease(min(1.0, dt / 0.4))
                ln = [np.array([[gx, top], [gx, top + (bot - top) * g]], np.float32)]
                ln += [np.array([[gx - 22, y], [gx, y]], np.float32) for y in np.linspace(top, bot, 6) if y <= top + (bot - top) * g]
                glow_lines(fr, ln, CYAN, 8, core=(255, 255, 230), alpha=out)
                if dt > 0.3:
                    y = top + (bot - top) * u
                    tri = np.array([[gx + 8, y], [gx + 40, y - 18], [gx + 40, y + 18]], np.float32)
                    cv2.fillPoly(fr, [np.round(tri * 16).astype(np.int32)], (255, 255, 255), cv2.LINE_AA, 4)
                    v = f"-{int(round(f['n'] * u))} {f.get('unit', 'M')}" if f.get("n") else "DEPTH"
                    lab = text_rgba(v, 60, fill=(78, 240, 255, 255), box=(0, 0, 0, 170), pad=12)
                    paste_rgba(fr, lab, int(min(W - lab.shape[1] - 10, gx + 48)), int(y - lab.shape[0] / 2), out)
                for j in range(2):                            # sonarove pingy zo dna
                    uu = (dt - 0.6 - 0.7 * j) / 1.2
                    if 0 <= uu < 1:
                        a2 = np.linspace(0, 2 * math.pi, 90, endpoint=False); r = 20 + rr * ease(uu)
                        ring = np.stack([cx + r * np.cos(a2), cy + r * np.sin(a2)], 1).astype(np.float32)
                        glow_lines(fr, [ring], CYAN, max(2, int(6 * (1 - uu))), closed=True, alpha=out * (1 - uu) * 0.8)
            elif k == "sea":                                  # hladina mora klesa / stupa cez cely zaber
                al = out * min(1.0, dt / 0.3, max(0.0, (2.6 - dt) / 0.5))
                if al > 0:
                    u = ease(min(1.0, dt / 1.8)); up = f.get("dir", -1) > 0
                    ya, yb = 420.0, H - 640.0
                    y0 = yb + (ya - yb) * u if up else ya + (yb - ya) * u       # horna hrana vody
                    xs = np.arange(0, W, 8, dtype=np.float32)
                    edge = y0 + 12 * np.sin(xs / 55 + t * 6)
                    iy = int(max(0, edge.min()))
                    if iy < H:
                        msk = (_yy[iy:] >= np.interp(_xx[0], xs, edge)[None, :]).astype(np.float32)
                        a = (cv2.GaussianBlur(msk, (0, 0), 3) * 0.38 * al)[..., None]
                        fr[iy:] = fr[iy:] * (1 - a) + np.array([215, 140, 30], np.float32) * a
                    glow_lines(fr, [np.stack([xs, edge], 1)], CYAN, 5, core=(255, 255, 230), alpha=al)
                    lab = text_rgba("SEA LEVEL RISES" if up else "SEA LEVEL FALLS", 54, fill=(255, 255, 255, 255), box=(0, 0, 0, 160), pad=14)
                    paste_rgba(fr, lab, int(W / 2 - lab.shape[1] / 2), int(min(H - 700, max(300, y0 - lab.shape[0] - 30))), al)
            elif k == "follow":                               # tlacidlo sledovat + tuknutie
                draw_follow(fr, t, dt, out, spec)
            else:                                             # dalsie efekty (fx_new.py, variety_catalog visual_effects)
                fx_new.draw(k, fr, t, dt, cx, cy, R, out, f, cam, spec)


def avatar():
    """Okruhly avatar kanala s Orbim (ako profilovka na TikToku)."""
    if "avatar" not in _sb:
        from PIL import ImageFilter
        D = 320
        im = Image.new("RGBA", (D + 40, D + 40), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        d.ellipse((12, 12, D + 28, D + 28), fill=(78, 240, 255, 90))             # svetelny okraj
        d.ellipse((20, 20, D + 20, D + 20), fill=(16, 28, 54, 255))
        o = mascots.draw("orbi", 0.2, 0, 0, h_out=int(D * 0.95), expr="happy")   # telo vyplni kruh, panely orezane
        face = Image.new("RGBA", (D, D), (0, 0, 0, 0))
        face.alpha_composite(o, (int(D / 2 - o.width / 2), int(D / 2 - o.height / 2 + D * 0.08)))
        m = Image.new("L", (D, D), 0); ImageDraw.Draw(m).ellipse((0, 0, D - 1, D - 1), fill=255)
        face.putalpha(Image.fromarray(np.minimum(np.array(face.split()[3]), np.array(m))))
        im.alpha_composite(face, (20, 20))
        d = ImageDraw.Draw(im); d.ellipse((20, 20, D + 20, D + 20), outline=(255, 255, 255, 255), width=9)
        _sb["avatar"] = np.array(im.filter(ImageFilter.SMOOTH))
    return _sb["avatar"]


def draw_follow(fr, t, dt, out, spec):
    # moderne CTA: avatar s cervenym "+", prst tukne, "+" sa zmeni na fajku, vystrelia iskry
    cx, cy = W / 2, 860                                    # nad titulkami (~1300)
    tap = 0.75
    press = 1 - 0.1 * math.sin(math.pi * min(1.0, max(0.0, (dt - tap + 0.12) / 0.24)))
    av = avatar()
    paste_scaled(fr, av, cx, cy, back_ease(dt, 0.4) * press, out)
    bx, by = cx, cy + 165 * press
    s = back_ease(dt - 0.15, 0.3)
    if s > 0.03:
        if dt < tap:                                         # cerveny odznak s "+"
            cv2.circle(fr, (int(bx), int(by)), int(38 * s), (85, 44, 254), -1, cv2.LINE_AA)
            for a in (0, 90):
                ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
                cv2.line(fr, (int(bx - 18 * s * ca), int(by - 18 * s * sa)), (int(bx + 18 * s * ca), int(by + 18 * s * sa)),
                         (255, 255, 255), 8, cv2.LINE_AA)
        else:                                                # fajka, odznak sa nafukne a zmizne
            u = dt - tap; k = back_ease(u, 0.25) * max(0.0, min(1.0, (1.6 - u) / 0.3))
            if k > 0.03:
                cv2.circle(fr, (int(bx), int(by)), int(38 * k), (255, 255, 255), -1, cv2.LINE_AA)
                pts = np.array([[bx - 16 * k, by + 1 * k], [bx - 4 * k, by + 13 * k], [bx + 18 * k, by - 12 * k]], np.int32)
                cv2.polylines(fr, [pts], False, (85, 44, 254), 8, cv2.LINE_AA)
            rng = np.random.default_rng(9)                   # iskry
            for i in range(16):
                ang = 2 * math.pi * i / 16 + rng.uniform(-0.2, 0.2); v = rng.uniform(140, 260)
                d = v * (1 - math.exp(-u * 4)); a = max(0.0, 1 - u / 0.9)
                if a > 0:
                    col = ((85, 44, 254), (40, 214, 255), (255, 240, 78))[i % 3]
                    cv2.circle(fr, (int(bx + d * math.cos(ang)), int(by + d * math.sin(ang) + 120 * u * u)),
                               int(9 * a + 2), tuple(c * a for c in col), -1, cv2.LINE_AA)
    if dt < tap + 0.2:                                       # prst (polopriehladny kruh) priletí a tukne
        u = ease(min(1.0, max(0.0, (dt - 0.3) / (tap - 0.35))))
        fx_, fy_ = bx + 220 * (1 - u), by + 260 * (1 - u)
        if dt > 0.3:
            ov = fr.copy(); r = int(34 * (0.8 if abs(dt - tap) < 0.1 else 1))
            cv2.circle(ov, (int(fx_), int(fy_)), r, (255, 255, 255), -1, cv2.LINE_AA)
            fr[:] = fr * 0.5 + ov * 0.5
    if dt > tap and dt - tap < 0.5:                          # vlna po tuknuti
        u = (dt - tap) / 0.5
        cv2.circle(fr, (int(bx), int(by)), int(40 + 120 * u), (255, 255, 255), max(1, int(8 * (1 - u))), cv2.LINE_AA)
    nxt = (spec.get("series_no") or 0) + 1
    lab = text_rgba(f"FOLLOW FOR SCAN #{nxt:03d}" if dt < tap else "SEE YOU AT THE NEXT SCAN", 46,
                    fill=(255, 255, 255, 255), box=(0, 0, 0, 150), pad=16)
    paste_scaled(fr, lab, cx, cy + 290, back_ease(dt - 0.25, 0.35), out)


FILM_EDGE = 64
def film_post(fr, t, sw):
    # stary film cez cely obraz: zrno, skrabance, prach, blikanie, chvenie, perforacia, prepalenie na prechodoch
    if not sw or not (sw[0] <= t < sw[1] + 0.5):
        return
    a = min(1.0, (t - sw[0]) / 0.3, (sw[1] + 0.5 - t) / 0.5)
    rng = np.random.default_rng(int(t * FPS) * 7 + 1)
    if a > 0.5:                                              # chvenie obrazu v projektore
        fr[:] = np.roll(fr, int(rng.integers(-4, 5)), 0)
    fr *= 1 + a * rng.uniform(-0.08, 0.05)                   # blikanie
    n = cv2.resize(rng.normal(0, 1, (H // 3, W // 3)).astype(np.float32), (W, H))
    fr += (n * 16 * a)[..., None]                            # zrno
    v = np.clip(((_xx - W / 2) / (W * 0.62)) ** 2 + ((_yy - H / 2) / (H * 0.58)) ** 2, 0, 1)
    fr *= (1 - a * 0.55 * v ** 1.5)[..., None]               # silna vineta
    srng = np.random.default_rng(int(t / 0.45))              # skrabance drzia par snimok, len sa trasu
    for _ in range(int(srng.integers(1, 4))):
        x = int(srng.uniform(120, W - 120) + rng.uniform(-3, 3)); y0 = int(srng.uniform(-200, H * 0.5))
        lt = srng.random() < 0.6
        sl = fr[max(0, y0):min(H, y0 + int(srng.uniform(600, 1600))), x:x + 3]
        sl[:] = sl * (1 - 0.6 * a) + (235 if lt else 20) * 0.6 * a
    for _ in range(int(rng.integers(0, 5))):                 # prach a chlpy
        x, y = int(rng.uniform(0, W)), int(rng.uniform(0, H)); c = (25, 25, 25) if rng.random() < 0.7 else (230, 230, 230)
        if rng.random() < 0.7:
            cv2.circle(fr, (x, y), int(rng.uniform(2, 8)), c, -1, cv2.LINE_AA)
        else:
            pts = np.cumsum(rng.normal(0, 9, (8, 2)), 0) + (x, y)
            cv2.polylines(fr, [pts.astype(np.int32)], False, c, 2, cv2.LINE_AA)
    e = FILM_EDGE; off = (t * 700) % 140                     # perforacia filmoveho pasu po stranach
    for x0 in (0, W - e):
        fr[:, x0:x0 + e] *= 1 - 0.9 * a
        for y in np.arange(-140, H + 140, 140) + off:
            cv2.rectangle(fr, (x0 + 16, int(y)), (x0 + e - 16, int(y + 60)), (200 * a, 205 * a, 210 * a), -1, cv2.LINE_AA)
    for tb, dur in ((sw[0], 0.35), (sw[1] - 0.1, 0.6)):      # prepalenie filmu pri vstupe a vystupe
        u = (t - tb) / dur
        if 0 <= u < 1:
            k = math.sin(math.pi * u)
            g = np.clip(1 - np.hypot(_xx - W * 0.85, _yy - H * 0.2) / (H * (0.4 + 1.2 * u)), 0, 1) ** 1.2
            fr[:] = fr * (1 - k * g[..., None]) + np.array([150, 215, 255], np.float32) * (k * g[..., None]) * 1.1


def draw_highlight(fr, t, cam, spec, beats, words):
    # zvyraznenie miesta: okolie stmavene na ~45 % s makkym okrajom + svietiaci azurovy obrys
    for b in beats:
        r = b.get("highlight")
        if not r or not (b["t0"] - 0.1 <= t < b["t1"]):
            continue
        ts = word_at(words, b, r.get("on"), 0.3)
        if t < ts:
            continue
        al = max(0.0, min(1.0, (t - ts) / 0.3, (b["t1"] - t) / 0.3))
        pts = feature_px(spec, cam)
        c = pts.mean(0); pp = c + (pts - c) * 1.06
        q = 4
        m = np.zeros((H // q, W // q), np.uint8)
        cv2.fillPoly(m, [np.round(pp / q * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
        m = cv2.GaussianBlur(m.astype(np.float32) / 255, (0, 0), 5)
        m = cv2.resize(m, (W, H), interpolation=cv2.INTER_LINEAR)
        fr *= (1 - 0.55 * al * (1 - m))[..., None]
        part = poly_part(pts, ease((t - ts) / 1.0))
        bb = roi(part, 40)
        if bb is None:
            continue
        x0, y0, x1, y1 = bb
        lay = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
        pi = [np.round((part - (x0, y0)) * 4).astype(np.int32)]
        cv2.polylines(lay, pi, False, CYAN, 12, cv2.LINE_AA, 2)
        lay = cv2.GaussianBlur(lay, (0, 0), 6) * 1.3
        cv2.polylines(lay, pi, False, (255, 250, 215), 4, cv2.LINE_AA, 2)
        fr[y0:y1, x0:x1] += lay * al


# ---------------------------------------------------------------- Orbi (rozpravac) + foto karty
sys.path.insert(0, HERE)
import mascots
import fx_new
fx_new.E = sys.modules[__name__]

ORBI_H, ORBI_X, ORBI_BOTTOM = 330, 30, 1745
CYAN = (255, 240, 78)                                        # BGR
ORBI = {}                                                    # env, blinks, events, photos (naplni prep_orbi)


def prep_orbi(spec, beats, words, work):
    v, _ = sf.read(os.path.join(work, "voice.wav"))
    hop = SR // FPS
    n = len(v) // hop + 1
    env = np.array([np.sqrt(np.mean(v[i * hop:(i + 1) * hop] ** 2)) if i * hop < len(v) else 0 for i in range(n)])
    env = np.clip(env / (np.percentile(env[env > 1e-4], 90) + 1e-9), 0, 1)
    sm = np.zeros_like(env)
    for i in range(1, n):                                    # rychly nabeh, pomalsi dobeh (ako usta)
        sm[i] = env[i] if env[i] > sm[i - 1] else sm[i - 1] * 0.55 + env[i] * 0.45
    ORBI["env"] = sm
    rng = np.random.default_rng(11); t, bl = 1.2, []
    while t < 400:
        bl.append(t); t += rng.uniform(2.4, 4.8)
    ORBI["blinks"] = bl
    ev = []                                                  # (t0, t1, druh, data)
    h2 = hook2_time(spec, beats, words)
    for b in beats:
        r = b.get("react")
        if r:
            t0 = word_at(words, b, r.get("on"), 0.3)
            ev.append((t0, t0 + r.get("dur", 1.1), "expr", r["expr"]))
        for k in ("ruler", "rings", "tag"):
            if k in b:
                t0 = word_at(words, b, b[k].get("on"), 0.4)
                ev.append((t0, t0 + 1.0, "point", (b[k]["lat"], b[k]["lon"])))
        st = spec.get("start") or b["cam"]
        for k in ("scale", "highlight"):                     # luc na stred miesta
            if k in b:
                t0 = word_at(words, b, b[k].get("on"), 0.4)
                ev.append((t0, t0 + 1.0, "point", (st["lat"], st["lon"])))
        for f in b.get("fx", []):
            t0 = word_at(words, b, f.get("on"), 0.4)
            if f["kind"] in ("trace", "cracks", "water", "eye", "depth"):
                ev.append((t0, t0 + 1.0, "point", (st["lat"], st["lon"])))
            if f["kind"] == "eye":                           # oko zmurkne -> Orbi zmurkne naspat
                ev.append((t0 + 1.35, t0 + 2.0, "expr", "wink"))
            if f["kind"] == "follow":
                ev.append((t0 + 0.75, t0 + 2.2, "expr", "happy"))
    if h2 is not None:                                       # druhy hak: Orbi sa zlakne
        ev.append((h2, h2 + 1.0, "expr", "surprised"))
    ORBI["events"] = ev
    mods = []                                                # klobuk v minulosti, otocka pri dopade, naklon pri otazke
    sw = sepia_window(beats, words)
    if sw:
        mods.append((sw[0] + 0.3, sw[1] + 0.2, "hat"))
    for b in beats:
        if "impact" in b:
            th = impact_time(b, words); mods.append((th + 0.05, th + 0.85, "spin"))
        for f in b.get("fx", []):
            if f["kind"] == "ask":
                t0 = word_at(words, b, f.get("on"), 0.4); mods.append((t0, t0 + 1.8, "tilt"))
    ORBI["mods"] = mods
    cards = []
    ov = [word_at(words, b, b[k].get("on"), 0.4) for b in beats            # zaciatky dalsich overlayov
          for k in ("ruler", "rings", "tag", "stamp", "scale", "highlight") if k in b]
    for b in beats:
        p = b.get("photo")
        if p:
            t0 = word_at(words, b, p.get("on"), 0.3)
            if h2 is not None and h2 - 1.5 < t0 < h2 + 1.4:  # druhy hak ma 1,4 s pre seba, fotka az po nom
                t0 = min(h2 + 1.4, b["t1"] - 1.2)
            t1 = min([t0 + p.get("dur", 2.8)] + [s - 0.15 for s in ov if s > t0 + 1.2])   # fotka nezakryje dalsi overlay
            cards.append((t0, t1, photo_card(os.path.join(HERE, p["file"]), p["label"], p["credit"])))
    ORBI["cards"] = cards
    ORBI["loop_total"] = spec.get("_total") if spec.get("outro") == "loop" else None


_sprites = {}
def orbi_sprite(mouth, blink, look, expr, hat=False):
    k = (round(mouth * 4) / 4, round(blink * 3) / 3, round(look * 2) / 2, expr, hat)
    if k not in _sprites:
        _sprites[k] = np.array(mascots.draw("orbi", *k[:3], h_out=ORBI_H, expr=expr, hat=hat).convert("RGBA"))
    return _sprites[k]


def rotate_rgba(im, ang, sc=1.0):
    h, w = im.shape[:2]; p = int(max(h, w) * 0.25)
    im = cv2.copyMakeBorder(im, p, p, p, p, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
    M = cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), ang, sc)
    return cv2.warpAffine(im, M, (im.shape[1], im.shape[0]), flags=cv2.INTER_LINEAR), p


def photo_card(path, label, credit):
    im = Image.open(path).convert("RGB")
    cw, ch = 820, 600                                        # vyrez 41:30 zo stredu
    s = max(cw / im.width, ch / im.height)
    im = im.resize((int(im.width * s + 1), int(im.height * s + 1)), Image.LANCZOS)
    x0, y0 = (im.width - cw) // 2, (im.height - ch) // 2
    im = im.crop((x0, y0, x0 + cw, y0 + ch))
    bw = 18
    card = Image.new("RGBA", (cw + 2 * bw, ch + 2 * bw + 56), (255, 255, 255, 255))
    card.paste(im, (bw, bw))
    ImageDraw.Draw(card).text((bw, ch + bw + 12), credit, font=font(30), fill=(90, 90, 90, 255))
    sh = Image.new("RGBA", (card.width + 80, card.height + 80), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", card.size, (0, 0, 0, 150)), (40, 52))
    from PIL import ImageFilter
    sh = sh.filter(ImageFilter.GaussianBlur(18))
    sh.alpha_composite(card, (40, 40))
    sh = sh.rotate(-3, resample=Image.BICUBIC, expand=True)
    lab = Image.fromarray(text_rgba(label, 46, fill=(255, 255, 255, 255), box=(214, 40, 40, 245)))
    out = Image.new("RGBA", (sh.width, sh.height + lab.height - 30), (0, 0, 0, 0))
    out.alpha_composite(sh, (0, lab.height - 30))
    out.alpha_composite(lab, (70, 0))
    return np.array(out)


def draw_orbi(fr, t, cam):
    f = int(t * FPS)
    env = ORBI["env"]
    mouth = float(env[f]) if f < len(env) else 0.0
    blink = 0.0
    for b in ORBI["blinks"]:
        if b <= t < b + 0.16:
            blink = 1 - abs((t - b) / 0.08 - 1)
    expr, look, target = "normal", 0.25 * math.sin(t * 0.7), None
    for t0, t1, kind, data in ORBI["events"]:
        if t0 <= t < t1:
            if kind == "expr":
                expr = data
            else:
                target = data
    pop = ease((t - 0.35) / 0.35) if t < 0.7 else 1.0
    lt = ORBI.get("loop_total")
    if lt and lt - t < 0.6:                                  # slucka: Orbi pred koncom zmizne (1. snimok je bez neho)
        pop = min(pop, ease((lt - t - 0.15) / 0.35))
    if pop <= 0:
        return
    if target:
        look = 1.0
    hat, ang = False, 3 * math.sin(t * 1.9)                  # jemne kolisanie aj v klude
    for t0, t1, kind in ORBI.get("mods", []):
        if t0 <= t < t1:
            if kind == "hat":
                hat = True
            elif kind == "spin":                             # odhodi ho tlakova vlna: otocka dookola
                ang = -360 * ease((t - t0) / (t1 - t0))
            elif kind == "tilt":                             # nakloni hlavu nad otaznikmi
                ang = 16 * ease(min(1.0, (t - t0) / 0.3)) * min(1.0, (t1 - t) / 0.3) + 3 * math.sin(t * 6)
    sp = orbi_sprite(mouth, blink, look, expr, hat)
    bob = 7 * math.sin(t * 2.4)
    jump = 0.0
    for t0, t1, kind, data in ORBI["events"]:
        if kind == "expr" and t0 <= t < t0 + 0.35:
            jump = -38 * math.sin((t - t0) / 0.35 * math.pi)
    if pop < 1:                                              # vyskoci zdola s prekmitom
        sc = max(0.05, pop * (1 + 0.15 * math.sin(pop * math.pi)))
        sp = cv2.resize(sp, (max(2, int(sp.shape[1] * sc)), max(2, int(sp.shape[0] * sc))))
    x = ORBI_X + (ORBI_H * 1.12 - sp.shape[1]) / 2
    y = ORBI_BOTTOM - sp.shape[0] + bob + jump
    if target:                                               # luc z oci na miesto, o ktorom hovori
        tx, ty = screen_xy(target[0], target[1], cam)
        ox, oy = x + sp.shape[1] * 0.5, y + sp.shape[0] * 0.55
        tt0 = [e for e in ORBI["events"] if e[2] == "point" and e[0] <= t < e[1]][0][0]
        u = ease((t - tt0) / 0.35); fade = min(1.0, (tt0 + 1.0 - t) / 0.25)
        ex, ey = ox + (tx - ox) * u, oy + (ty - oy) * u
        lay = np.zeros_like(fr)
        cv2.line(lay, (int(ox), int(oy)), (int(ex), int(ey)), CYAN, 14, cv2.LINE_AA)
        lay = cv2.GaussianBlur(lay, (0, 0), 6) * 1.4
        cv2.line(lay, (int(ox), int(oy)), (int(ex), int(ey)), (255, 255, 255), 4, cv2.LINE_AA)
        if u >= 1:
            rr = int(20 + 70 * ((t - tt0 - 0.35) % 0.6) / 0.6)
            cv2.circle(lay, (int(tx), int(ty)), rr, CYAN, 6, cv2.LINE_AA)
        fr += lay * fade
    if abs(ang) > 0.5:
        sp, p = rotate_rgba(sp, ang)
        x, y = x - p, y - p
    paste_rgba(fr, sp, int(x), int(y))


def draw_cards(fr, t):
    for t0, t1, card in ORBI["cards"]:
        if t0 <= t < t1:
            u_in = ease((t - t0) / 0.35); u_out = ease((t - (t1 - 0.3)) / 0.3)
            x = int((W - card.shape[1]) / 2 + (1 - u_in) * W - u_out * W)
            paste_rgba(fr, card, x, 240)


# ---------------------------------------------------------------- zvuk
def sfx_click(rng):
    n = int(0.012 * SR); s = rng.normal(0, 1, n) * np.exp(-np.linspace(0, 9, n))
    return np.convolve(s, [1, -0.85], "same") * 0.12


def sfx_whoosh(dur, rng):
    n = int(dur * SR); s = rng.normal(0, 1, n)
    out = np.zeros(n); y = 0.0
    env = np.sin(np.linspace(0, math.pi, n)) ** 1.6
    cut = 0.02 + 0.18 * env                         # jednopolovy dolny priepust, otvara sa v strede
    for i in range(n):
        y += cut[i] * (s[i] - y); out[i] = y
    return out / (np.abs(out).max() + 1e-9) * env * 0.16


def sfx_boom(rng, dur=1.6):
    n = int(dur * SR); tt = np.arange(n) / SR
    rum = rng.normal(0, 1, n); y = 0.0; out = np.zeros(n)
    for i in range(n):                                  # hlboky sum (dolny priepust ~150 Hz)
        y += 0.04 * (rum[i] - y); out[i] = y
    out = out / (np.abs(out).max() + 1e-9) + 0.8 * np.sin(2 * math.pi * (55 - 20 * tt) * tt)
    crack = rng.normal(0, 1, n) * np.exp(-tt * 40) * 0.5   # ostry uder na zaciatku
    return (out * np.exp(-tt * 2.6) + crack) * np.minimum(1, tt / 0.004)


def mix_audio(spec, voice, total, beats, work, words=()):
    import sfx
    rng = np.random.default_rng(5)
    n = int(total * SR)
    v = np.pad(voice.astype(np.float64), (0, max(0, n - len(voice))))[:n]
    v = v / (np.sqrt(np.mean(v[np.abs(v) > 0.01] ** 2)) + 1e-9) * 0.16
    fx = np.zeros(n); ev = np.zeros(n)                      # ev = efekty k overlayom (podla nich sa duckuje hudba)
    s = spec["coords"]
    for i in range(len(s)):
        t = 0.15 + 1.25 * i / len(s)
        c = sfx_click(rng) * rng.uniform(0.6, 1.0); a = int(t * SR); fx[a:a + len(c)] += c[:max(0, n - a)]
    def put(t, x, arr=fx):
        a = max(0, int(t * SR)); arr[a:a + len(x)] += x[:max(0, n - a)]
    vp = float(np.percentile(np.abs(v), 99.9))              # spicka hlasu; efekty -18 az -12 dB pod nou
    db = lambda d: vp * 10 ** (d / 20)
    pat = open_pattern(spec)
    if not pat:
        put(GLOBE_T - 1.0, sfx_whoosh(1.8, rng) * 1.2)      # ponor z glóbusu
    else:                                                   # studeny start: svist pri cuvnuti / udere dnu, pop locatora
        for k, a, *_ in open_keys(spec, beats):
            if k in ("pull", "snap"):
                w = sfx_whoosh(0.9 if k == "snap" else 1.6, rng)
                put(max(0.0, a - (0.35 if k == "snap" else 0.0)), w / (np.abs(w).max() + 1e-9) * db(-12))
        if pat == "locator":
            put(LOC_T[0], sfx.pop(SR, rng, f0=1100) * db(-15))
    h2 = hook2_time(spec, beats, words)
    if spec.get("outro") == "loop":
        put(out_times(spec, total)[0] - 0.1, sfx_whoosh(1.8, rng)[::-1])   # odlet spat na globus
    prev = beats[0]["cam"]
    for b in beats[1:]:
        c = b["cam"]
        px = math.hypot(*np.subtract(merc(c["lat"], c["lon"], prev["z"]), merc(prev["lat"], prev["lon"], prev["z"])))
        if abs(c["z"] - prev["z"]) > 1.2 or px > 0.6 * W:   # velky zoom alebo presun kamery
            put(b["t0"] - 0.35, sfx_whoosh(1.2, rng))
        prev = c
    stamps = []
    for b in beats:
        for k, d0, f0 in (("ruler", 0.4, 900), ("rings", 0.3, 700), ("tag", 0.5, 820), ("stamp", 0.5, 620),
                          ("scale", 0.4, 760), ("highlight", 0.3, 980), ("photo", 0.3, 860)):
            if k in b:
                ts = word_at(words, b, b[k].get("on"), d0)
                put(ts, sfx.pop(SR, rng, f0=f0 * rng.uniform(0.95, 1.05)) * db(-14), ev)
                if k in ("ruler", "scale", "highlight"):
                    put(ts + 0.09, sfx.tick(SR, rng) * db(-20), ev)
                if k == "stamp":
                    stamps.append(ts)
                    put(ts - 0.1 - 0.9, sfx.riser(SR, rng, 0.9) * db(-13), ev)
        r = b.get("react")
        if r:
            put(word_at(words, b, r.get("on"), 0.3) + 0.05, sfx.chirp(SR, rng) * db(-15), ev)
        if "impact" in b:                                   # svist padajuceho meteoritu + vybuch
            th = impact_time(b, words)
            w = sfx_whoosh(IMPACT_FALL + 0.1, rng); w *= np.linspace(0.3, 1.0, len(w)) ** 2
            put(th - IMPACT_FALL, w / (np.abs(w).max() + 1e-9) * db(-12), ev)
            put(th, sfx_boom(rng) / 1.5 * db(-9), ev)
        for f in b.get("fx", []):                           # zvuky k efektom
            ts = word_at(words, b, f.get("on"), 0.4); k = f["kind"]
            if k == "ask":
                for i in range(5):
                    put(ts + 0.13 * i, sfx.pop(SR, rng, f0=700 + 120 * i) * db(-17), ev)
            elif k in ("speech", "follow"):
                put(ts, sfx.pop(SR, rng, f0=980) * db(-14), ev)
                if k == "follow":
                    put(ts + 0.75, sfx_click(rng) / 0.12 * db(-10), ev); put(ts + 0.8, sfx.chirp(SR, rng) * db(-15), ev)
            elif k == "trace":
                put(ts, sfx.riser(SR, rng, 0.9) * db(-18), ev)
            elif k == "rewind":
                w = sfx_whoosh(1.3, rng)[::-1]
                put(ts, w / (np.abs(w).max() + 1e-9) * db(-13), ev)
                for i in range(14):
                    put(ts + 0.08 * i, sfx.tick(SR, rng) * db(-22), ev)
            elif k == "cracks":
                for i in range(6):
                    c = rng.normal(0, 1, int(0.05 * SR)) * np.exp(-np.linspace(0, 6, int(0.05 * SR)))
                    put(ts + 0.07 * i + rng.uniform(0, 0.03), c / 3 * db(-12), ev)
            elif k == "water":
                w = sfx_whoosh(1.6, rng)
                put(ts, w / (np.abs(w).max() + 1e-9) * db(-16), ev)
            elif k == "eye":
                put(ts + 1.0, sfx.tick(SR, rng) * db(-14), ev); put(ts + 1.3, sfx.tick(SR, rng) * db(-14), ev)
            elif k == "scan":
                put(ts + 0.25, sfx.riser(SR, rng, 1.1)[::-1] * db(-22), ev)
                for i in range(4):
                    put(ts + 0.1 * i, sfx.tick(SR, rng, f=1800) * db(-20), ev)
            elif k == "depth":                                # klesajuci ton + 2 pingy
                n0 = int(1.6 * SR); tt = np.arange(n0) / SR
                put(ts + 0.3, np.sin(2 * math.pi * np.cumsum(np.linspace(520, 180, n0)) / SR) * np.sin(math.pi * tt / 1.6) * db(-22), ev)
                for j in range(2):
                    n1 = int(0.5 * SR); t1 = np.arange(n1) / SR
                    put(ts + 0.6 + 0.7 * j, np.sin(2 * math.pi * 1100 * t1) * np.exp(-t1 / 0.15) * db(-17), ev)
            elif k == "sea":
                w = sfx_whoosh(1.8, rng)
                w = w if f.get("dir", -1) > 0 else w[::-1]
                put(ts, w / (np.abs(w).max() + 1e-9) * db(-17), ev)
            elif fx_new.SOUND.get(k):                          # zvuky dalsich efektov
                snd = fx_new.SOUND[k]
                if snd == "boom":
                    put(ts, sfx_boom(rng, 1.2) / 1.5 * db(-12), ev)
                elif snd == "whoosh":
                    w = sfx_whoosh(1.2, rng); put(ts, w / (np.abs(w).max() + 1e-9) * db(-17), ev)
                elif snd == "riser":
                    put(ts, sfx.riser(SR, rng, 0.9) * db(-19), ev)
                elif snd == "pop":
                    put(ts, sfx.pop(SR, rng, f0=900) * db(-15), ev)
                elif snd == "tick":
                    for i in range(8):
                        put(ts + 0.09 * i, sfx.tick(SR, rng) * db(-22), ev)
                elif snd == "ping":
                    for j in range(2):
                        n0 = int(0.5 * SR); tt = np.arange(n0) / SR
                        put(ts + 0.6 * j, np.sin(2 * math.pi * 1150 * tt) * np.exp(-tt / 0.13) * db(-18), ev)
                elif snd in ("glitch", "crack"):
                    for i in range(5):
                        c = rng.normal(0, 1, int(0.05 * SR)) * np.exp(-np.linspace(0, 6, int(0.05 * SR)))
                        put(ts + 0.08 * i + rng.uniform(0, 0.03), c / 3 * db(-14 if snd == "crack" else -18), ev)
            elif k == "pulse":
                for j in range(3):
                    n0 = int(0.5 * SR); tt = np.arange(n0) / SR
                    put(ts + 0.3 * j, np.sin(2 * math.pi * 1250 * tt) * np.exp(-tt / 0.12) * db(-18 - 4 * j), ev)
    if h2 is not None:                                      # druhy hak: nabeh + uder
        put(h2 - 0.75, sfx.riser(SR, rng, 0.75) * db(-14), ev)
        put(h2, sfx_boom(rng, 0.9) / 1.5 * db(-13), ev)
        stamps.append(h2)
    fx += ev
    msrc = os.path.join(ROOT, "assets", "music", spec.get("music", "cine_616.mp3"))
    subprocess.run([FF, "-y", "-i", msrc, "-t", str(total + 3), "-ar", str(SR), "-ac", "1", "m.wav"],
                   cwd=work, check=True, capture_output=True)
    m, _ = sf.read(os.path.join(work, "m.wav"))
    m = np.pad(m, (0, max(0, n - len(m))))[:n]
    m = m / (np.sqrt(np.mean(m ** 2)) + 1e-9) * 0.03
    fo = int(1.2 * SR); m[-fo:] *= np.linspace(1, 0, fo)
    k = int(0.08 * SR)                                      # hudba mierne ustupi efektom
    g = 1 - 0.35 * np.clip(np.convolve(np.abs(ev), np.ones(k) / k, "same") / (db(-14) * 0.25), 0, 1)
    for ts in stamps:                                       # 0,3 s ticho hudby pred peciatkou
        a, b2 = int((ts - 0.3) * SR), int(ts * SR)
        g[max(0, a):max(0, b2)] *= 0.3
    g = np.convolve(g, np.ones(int(0.04 * SR)) / int(0.04 * SR), "same")
    m = m * g
    mix = np.tanh((v + m + fx) * 1.5) / 1.5
    sf.write(os.path.join(work, "mix.wav"), mix.astype(np.float32), SR)
    # TikTok verzia bez hudby: hudbu a jej hlasitost vyberie v appke ten, kto nahrava (user 29.10.)
    dry = np.tanh((v + fx) * 1.5) / 1.5
    sf.write(os.path.join(work, "mix_tt.wav"), dry.astype(np.float32), SR)


# ---------------------------------------------------------------- render
def prefetch(spec, cams):
    need = set()
    n = 2 ** GLOBE_LEVEL
    need |= {(GLOBE_LEVEL, x, y) for x in range(n) for y in range(n)}
    for i, (lat, lon, z) in enumerate(cams):
        if i * 1.0 / FPS < GLOBE_T - 0.35 and not open_pattern(spec):   # studeny start: mapa uz od snimku 0
            continue
        for L, _ in levels_for(z):
            tx0, ty0, tx1, ty1, *_ = level_window(lat, lon, z, L)
            for ty in range(max(0, ty0), min(2 ** L - 1, ty1) + 1):
                for tx in range(tx0, tx1 + 1):
                    need.add((L, tx % 2 ** L, ty))
    todo = [k for k in need if not os.path.exists(tile_path(*k))]
    print(f"   dlazdice: {len(need)} (nove {len(todo)})")
    with ThreadPoolExecutor(4) as ex:              # 8 vlakien -> Esri obcas odmietne (prazdne dlazdice)
        list(ex.map(fetch, todo))


def render(spec, beats, words, cams, total, work, out):
    cmd = [FF, "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", "mix.wav", "-vf", "subtitles=caps.ass:fontsdir=fonts", "-c:v", "libx264", "-preset", "medium",
           "-crf", "21", "-maxrate", "5M", "-bufsize", "10M", "-pix_fmt", "yuv420p",   # strop ~25 MB (zrno filmu) "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-shortest", "-movflags", "+faststart", out]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    elog = open(os.path.join(work, "ffmpeg.log"), "wb")
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, cwd=work, stderr=elog)
    yy, xx = _yy, _xx
    vig = np.clip(1.12 - (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 1.1, 0.55, 1)[..., None]
    sw = sepia_window(beats, words)
    loop = spec.get("outro") == "loop"
    total = spec.get("_total", len(cams) / FPS)
    pat = open_pattern(spec)
    h2 = hook2_time(spec, beats, words)
    for f, cam in enumerate(cams):
        t = f / FPS
        tg = t if t < GLOBE_T else (total - t if loop and total - t < GLOBE_T else None)   # cas na globuse (uvod / zrkadlovy koniec)
        if pat:
            tg = None                                         # studeny start: globus len ako maly locator
        if tg is not None:
            g = render_globe(*globe_params(spec, tg))
            mix = min(1.0, max(0.0, (tg - (GLOBE_T - 0.3)) / 0.3))
            fr = g if mix <= 0 else g * (1 - mix) + render_flat(*cam) * mix
        else:
            fr = render_flat(*cam)
        if h2 is not None and 0 <= t - h2 < 0.45:              # druhy hak: uder kamery (digitalny zoom) + bliesk
            fr = punch(fr, 1 + 0.09 * (1 - ease((t - h2) / 0.45)))
        fr = fr * vig
        gp = globe_params(spec, tg) if tg is not None and tg < GLOBE_T - 0.3 else None
        ocam = cam if gp is None else (gp[0], gp[1], math.log2(2 * math.pi * gp[2] / 256))
        draw_highlight(fr, t, ocam, spec, beats, words)
        draw_fx(fr, t, ocam, spec, beats, words)
        draw_impact(fr, t, ocam, spec, beats, words)
        draw_overlays(fr, t, ocam, spec, beats, words)
        draw_cards(fr, t)
        draw_open(fr, t, ocam, spec, beats, words, pat, h2)
        draw_orbi(fr, t, ocam)
        film_post(fr, t, sw)
        if t < 0.12 and not loop:                             # slucka: prvy snimok = posledny, bez stmievacky
            fr *= t / 0.12 * 0.6 + 0.4
        p.stdin.write(np.clip(fr, 0, 255).astype(np.uint8).tobytes())
        if f % 150 == 0:
            print(f"   {f}/{len(cams)}")
    p.stdin.close(); p.wait(); elog.close()
    if p.returncode:
        sys.exit("ffmpeg zlyhal: " + open(os.path.join(work, "ffmpeg.log"), encoding="utf-8", errors="replace").read()[-1500:])


def main():
    spec_path = sys.argv[1]
    spec = json.load(open(spec_path, encoding="utf-8"))
    if spec.get("imagery_release"):
        WB["rel"] = int(spec["imagery_release"]); WB["minz"] = int(spec.get("imagery_minz", 11))
    slug = os.path.splitext(os.path.basename(spec_path))[0]
    work = os.path.join(ROOT, "temp", "orbit_" + slug)
    os.makedirs(os.path.join(work, "fonts"), exist_ok=True)
    fdst = os.path.join(work, "fonts", "Poppins-SemiBold.ttf")
    if not os.path.exists(fdst):
        open(fdst, "wb").write(open(FONT, "rb").read())
    out = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "output", f"orbit_{slug}.mp4"))
    beats = spec["beats"]
    print("1) hlas"); voice, total = tts(spec, beats, work); total += float(spec.get("tail", 0.6)); spec["_total"] = total; print(f"   {total:.1f} s")
    print("2) casy slov"); words = word_times(beats, work)
    retime_ring(spec, beats, words)
    keys = set()
    for b in beats:
        for k in ("ruler", "rings", "tag", "stamp", "scale", "highlight"):
            if k in b and b[k].get("on"):
                keys.add(re.sub(r"[^a-z0-9]", "", b[k]["on"].lower()))
    build_ass(words, keys, work)
    prep_orbi(spec, beats, words, work)
    print("3) kamera + dlazdice"); cams = camera_track(spec, beats, total, words); prefetch(spec, cams); setup_grade(cams)
    print("4) zvuk"); mix_audio(spec, voice, total, beats, work, words)
    if spec.get("outro") == "loop":                           # efekty a popisky posledneho beatu skoncia s odletom
        beats[-1]["t1"] = max(beats[-1]["t0"] + 0.5, min(beats[-1]["t1"], out_times(spec, total)[0] + 0.25))
    print("5) render"); render(spec, beats, words, cams, total, work, out)
    out_tt = os.path.splitext(out)[0] + "_tiktok.mp4"          # rovnaky obraz, zvuk bez hudby
    subprocess.run([FF, "-y", "-i", out, "-i", "mix_tt.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", out_tt],
                   cwd=work, check=True, capture_output=True)
    print("hotovo:", out, "+", out_tt)


if __name__ == "__main__":
    main()
