"""Offline test v2 pisania (bez LLM tokenu a bez siete).
python -I -X utf8 orbit/tests/test_v2_writer.py
1) build() v2 z navrhov podla rucnych dielov #011-#020, 2) validate_v2 dobry/zle navrhy, 3) publish.texts(),
4) stary v1 build()/validate() = verzia z HEAD (git show), 5) kamera v2 cez orbit_engine.camera_track (bez renderu)."""
import copy, json, os, re, subprocess, sys, types

ORBIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(ORBIT)
sys.path.insert(0, ORBIT)
sys.path.insert(0, ROOT)
import write_spec as W   # noqa: E402
import publish as P      # noqa: E402


def no_net(*a, **k):
    raise AssertionError("test nesmie volat LLM ani siet")


W.llm = W.vision = W.commons_photos = W.locate_osm = W.osm_shape = no_net
W.requests = types.SimpleNamespace(get=no_net, post=no_net, RequestException=Exception)


def load(p):
    return json.load(open(os.path.join(ORBIT, p), encoding="utf-8"))


def head_module(path, name):
    """povodny subor z HEAD ako modul (HERE ukazuje do orbit/, aby nasiel topics/)"""
    src = subprocess.run(["git", "show", f"HEAD:orbit/{path}"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    m = types.ModuleType(name)
    m.__file__ = os.path.join(ORBIT, path)
    exec(compile(src, name, "exec"), m.__dict__)
    return m


def tok(t):
    return [re.sub(r"[^a-z0-9']", "", w.lower()) for w in t.split()]


# ---------------------------------------------------------------- navrhy v2 z rucnych dielov
REF = {"surtsey": ("surtsey", "surtsey"), "meteor_crater": ("meteor_crater", "meteor"),     # spec: (facts, photos/)
       "great_salt_lake": ("great_salt_lake", "saltlake"), "kawah_ijen": ("ijen", "ijen"),
       "palm_jumeirah": ("palm_jumeirah", "palm"), "grand_prismatic_spring": ("grand_prismatic_spring", "prismatic"),
       "manicouagan_ring": ("manicouagan_reservoir", "mani"), "hashima_island": ("hashima_island", "hashima")}
BUILD = ("surtsey", "meteor_crater", "great_salt_lake")
GOOD = [k for k in REF if k != "great_salt_lake"]   # rucny #016 opakuje cislo "two" a nema reakciu -> validator ho vrati


H2 = {"surtsey": {"title": "BORN IN ONE ERUPTION", "on": "eruption"},
      "meteor_crater": {"title": "BEST PRESERVED CRATER", "on": "preserved"},
      "palm_jumeirah": {"title": "ONLY SAND AND STONE", "on": "sand"},
      "grand_prismatic_spring": {"title": "LARGEST HOT SPRING", "on": "largest"},
      "manicouagan_ring": {"title": "EYE OF QUEBEC", "on": "eye"},
      "hashima_island": {"title": "BATTLESHIP ISLAND", "on": "Battleship"}}


def draft_from_ref(slug):
    fslug, pdir = REF[slug]
    ref = load(f"specs/{slug}.json")
    photos = load(f"photos/{pdir}/credits.json")
    files = [p["file"] for p in photos]
    beats = []
    for i, b in enumerate(ref["beats"]):
        nb = {"text": b["text"], "overlay": None, "react": None, "photo": None}
        if i == 0 and "rings" in b:
            nb["overlay"] = {"type": "rings", "on": b["rings"]["on"]}
        for k in ("ruler", "stamp", "tag"):
            if i and k in b and not nb["overlay"]:
                nb["overlay"] = {"type": k, "on": b[k]["on"], **({"label": b[k]["label"]} if "label" in b[k] else {})}
        if "react" in b:
            nb["react"] = {"expr": b["react"]["expr"], "on": b["react"]["on"]}
        if "photo" in b and b["photo"]["file"] in files:
            nb["photo"] = {"index": files.index(b["photo"]["file"]), "label": b["photo"]["label"], "on": b["photo"]["on"]}
        beats.append(nb)
    desc = re.sub(r"\s[^.?!]*\?$", "", ref["description"].split(" Imagery:")[0])
    w2 = [w.strip(".,!?;:'\"") for w in beats[1]["text"].split()]
    w2 = [w for w in w2 if w and w.lower() not in W._STOPW and w.lower() not in ("it", "is")][:3]   # ako by dal model
    hook2 = {"title": " ".join(w2).upper()[:22].strip(), "on": w2[0]}
    hook2 = H2.get(slug, hook2)                              # ako by dal dobry model: napatie z beatu 2, nie meno miesta
    s = {"title": ref["title"], "feature_km": ref["feature_km"], "beats": beats, "v2": True,
         "hooks": [{"text": beats[0]["text"], "title": ref["hook"]}, {"text": beats[0]["text"], "title": ref["hook"]}],
         "hook_title": ref["hook"], "question": ref.get("outro_text") or ["WOULD YOU", "GO THERE?"],
         "description": desc, "hashtags": ref["hashtags"], "hook2": hook2}
    fact = load(f"topics/facts/{fslug}.json")
    fact["lat"], fact["lon"] = ref["start"]["lat"], ref["start"]["lon"]
    return fact, s, photos, ref


def check_v2_spec(spec, s, no):
    assert spec["v2"] is True and spec["outro"] == "loop", "v2/outro"
    assert len(spec["beats"]) == 7, len(spec["beats"])
    b0 = spec["beats"][0]
    assert "rings" in b0 and b0["rings"]["km"][0] > 0, "kruh na beate 1"
    assert ("outro_text" in spec) == (no % 2 == 1), "otazka len pri neparnych"
    assert spec["tail"] == 1.4 and spec["fly0"] == 1.3 and spec["hook"]
    cams = [(b["cam"]["lat"], b["cam"]["lon"], b["cam"]["z"]) for b in spec["beats"]]
    assert len(set(cams)) == 7, f"kamera sa opakuje: {cams}"
    for b in spec["beats"]:
        assert not W.SIGNOFF_RX.search(b["text"]) and "?" not in b["text"], b["text"]
        for c in [b["cam"]] + b.get("moves", []):
            assert W.V2_ZOOM[0] <= c["z"] <= W.V2_ZOOM[1], f"zoom {c['z']}"
        t = tok(b["text"])
        cues = [b[k] for k in ("rings", "ruler", "tag", "stamp", "photo", "react", "impact", "highlight") if k in b]
        cues += b.get("fx", []) + b.get("moves", [])
        for c in cues:
            if c.get("on") is not None:
                assert re.sub(r"[^a-z0-9']", "", str(c["on"]).lower()) in t, f"'{c['on']}' nie je v: {b['text']}"
    assert "photo" in spec["beats"][1] or not any(x.get("photo") for x in s["beats"]), "dokaz (foto) v beate 2"
    last = spec["beats"][-1]
    assert last["moves"] and last["moves"][0]["z"] < last["cam"]["z"] and last["cam"]["lat"] == spec["start"]["lat"], "odlet na cely utvar"
    assert not {t.lower() for t in spec["hashtags"]} & {"#orbit", "#shorts"}, spec["hashtags"]
    d = spec["description"]
    assert d.startswith(s["description"]) and "Imagery: Esri, Maxar, Earthstar Geographics." in d and d.endswith("Source: Wikipedia."), d
    assert ("Photo" in d) == any("photo" in b for b in spec["beats"])


results = []


def test(name):
    def deco(fn):
        try:
            fn()
            results.append((name, "PASS", ""))
        except Exception as e:                               # noqa: BLE001
            results.append((name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


@test("1 build_v2 z navrhov (surtsey, meteor_crater, great_salt_lake), neparny aj parny diel")
def _():
    for slug in BUILD:
        fact, s, photos, ref = draft_from_ref(slug)
        for no in (21, 22):
            spec = W.build(fact, copy.deepcopy(s), photos, None, None, no, None)
            check_v2_spec(spec, s, no)
            assert spec == W.build(fact, copy.deepcopy(s), photos, None, None, no, None), "build nie je deterministicky"
        assert set(spec) >= set(ref) - {"imagery_release", "imagery_minz", "outro_text"}, set(ref) - set(spec)


@test("2a validate_v2: navrhy z 7 rucnych dielov prejdu, #016 (great_salt_lake) nie")
def _():
    fact, s, photos, _ = draft_from_ref("great_salt_lake")
    assert W.validate_v2(s, photos, {"article": fact["extract"], "scale": None, "next": None})
    for slug in GOOD:
        fact, s, photos, _ = draft_from_ref(slug)
        W.repair_v2(s)                                           # ako write(): chybajuce peciatky doplni kod
        errs = W.validate_v2(s, photos, {"article": fact["extract"], "scale": None, "next": None})
        assert not errs, f"{slug}: {errs}"


@test("2c v2: peciatka z cisla, cislo bez jednotky a vypln (UNESCO, turisti) su chyba, repair doplni popisy")
def _():
    assert W.auto_stamp("Thirty eight thousand tonnes of salt are harvested each year.")["label"] == "38,000 TONNES"
    assert W.auto_stamp("This lake holds up to forty percent salt.")["label"] == "40% SALT"
    assert W.auto_stamp("Its base circles nine point four kilometers around.")["label"] == "9.4 KILOMETERS"
    assert W.auto_stamp("This monolith was named Ayers Rock in eighteen seventy three.") is None
    assert W.auto_stamp("Only one family owns it.") is None
    fact, s, photos, _ = draft_from_ref("surtsey")
    ctx = {"article": fact["extract"], "scale": None, "next": None}
    x = copy.deepcopy(s); x["beats"][3]["text"] = "The crater is one hundred twenty nine wide."
    assert any("without its unit" in e for e in W.validate_v2(x, photos, ctx))
    x = copy.deepcopy(s); x["beats"][4]["text"] = "It is listed as a UNESCO World Heritage Site."
    assert any("listing or tourism line" in e for e in W.validate_v2(x, photos, ctx))
    x = copy.deepcopy(s)
    for b in x["beats"][2:]:
        b["overlay"] = None
    x["beats"][2]["text"] = "The eruption began one hundred thirty meters under water."
    W.repair_v2(x)
    assert (x["beats"][2].get("overlay") or {}).get("label") == "130 METERS", x["beats"][2]


@test("2b validate_v2: zle navrhy neprejdu (8 beatov, sign-off, Next target, dlhy, otazka, chyba foto)")
def _():
    fact, s, photos, _ = draft_from_ref("surtsey")
    ctx = {"article": fact["extract"], "scale": None, "next": None}
    def bad(fn, want):
        x = copy.deepcopy(s); fn(x)
        errs = W.validate_v2(x, photos, ctx)
        assert any(re.search(want, e) for e in errs), f"chyba '{want}' nenajdena: {errs}"
    bad(lambda x: x["beats"].append({"text": "Scientists still visit it every summer.", "overlay": None, "react": None, "photo": None}),
        r"exactly 7 beats")
    bad(lambda x: x["beats"][-1].update(text="Follow for the next scan. Orbi out."), r"signs off")
    bad(lambda x: x["beats"][-1].update(text="Next target: a lake that is pink."), r"signs off")
    bad(lambda x: [b.update(text=b["text"] + " It is a small island near the coast of Iceland today.") for b in x["beats"][2:6]],
        r"need 70-88 words|longer than 16")
    bad(lambda x: x["beats"][2].update(text="So what made this island rise?"), r"is a question")
    bad(lambda x: x["beats"][1].update(photo=None), r"beat 2 needs a photo")
    bad(lambda x: x.update(question=["would you go"]), r'"question"')


@test("3 publish.texts: v2 bez zdvojeneho haku, #orbit raz; v1 bajt po bajte ako HEAD")
def _():
    sp = load("specs/surtsey.json")
    _, cap = P.texts(sp)
    assert cap.count("This island did not exist before") == 1, cap
    assert cap.lower().count("#orbit") == 1 and cap.count("#shorts") == 1 and cap.endswith("#orbit #shorts"), cap
    old = head_module("publish.py", "publish_head")
    n = 0
    for f in sorted(os.listdir(os.path.join(ORBIT, "specs"))):
        spec = load(f"specs/{f}")
        if spec.get("v2"):
            continue
        tags = [t.lower() for t in spec.get("hashtags") or []]
        if len(set(tags)) == len(tags) and not set(tags) & {"#orbit", "#shorts"}:
            assert P.texts(spec) == old.texts(spec), f
            n += 1
    assert n >= 5, f"len {n} v1 specov"
    v1 = load("specs/area_51.json")
    assert P.texts(v1)[1].startswith(v1["beats"][0]["text"] + "\n\n")


@test("4 v1 build()/validate()/SYSTEM = HEAD pre vsetky navrhy zo zasoby (orbit/bank)")
def _():
    old = head_module("write_spec.py", "write_spec_head")
    assert old.SYSTEM == W.SYSTEM
    for m in (old,):
        m.llm = m.vision = no_net
    n = 0
    for f in sorted(os.listdir(os.path.join(ORBIT, "bank"))):
        bk = load(f"bank/{f}")
        if not isinstance(bk, dict) or not bk.get("draft"):
            continue
        slug = f[:-5]
        fact = load(f"topics/facts/{slug}.json")
        fact["lat"], fact["lon"] = bk["lat"], bk["lon"]
        photos = copy.deepcopy(bk["photos"])
        for i in {b["photo"]["index"] for b in bk["draft"]["beats"] if b.get("photo")}:
            photos[i]["file"] = f"photos/{slug}/p{i}.jpg"            # co by dorobil download()
        q = {x["slug"]: x for x in load("topics/queue.json")}
        nq = q.get(bk.get("next"))
        args = (fact, bk["draft"], photos, bk["scale"], bk["shape"], 7, (nq["lat"], nq["lon"]) if nq else None)
        a, b = old.build(*copy.deepcopy(args)), W.build(*copy.deepcopy(args))
        assert json.dumps(a, sort_keys=False) == json.dumps(b, sort_keys=False), f"{slug}: v1 build sa zmenil"
        nxt = load(f"topics/facts/{nq['slug']}.json") if nq and os.path.exists(os.path.join(ORBIT, "topics/facts", nq["slug"] + ".json")) else None
        ctx = {"article": fact["extract"], "scale": bk["scale"], "next": nxt}
        assert old.validate(bk["draft"], photos, ctx) == W.validate(bk["draft"], photos, ctx), f"{slug}: v1 validate sa zmenil"
        assert old.prompt(fact, photos, bk["scale"], nxt, bk.get("km")) == W.prompt(fact, photos, bk["scale"], nxt, bk.get("km"))
        n += 1
    assert n >= 5, f"len {n} navrhov"


@test("5 visible(): primaly utvar hned nie; zlyhany model -> statistika obrazka")
def _():
    fact = load("topics/facts/darvaza_gas_crater.json")
    ok, why = W.visible(fact, 40.2525, 58.4396, 0.07)
    assert not ok and "bodka" in why, why
    import numpy as np, cv2
    flat = cv2.imencode(".jpg", np.full((768, 768, 3), 120, np.uint8))[1].tobytes()
    assert W.img_score(flat) <= 1.5, W.img_score(flat)
    snap, real = W.snapshot, W.vision
    try:                                                     # zaber z cache dlazdic (Surtsey), model nedostupny
        W.vision = lambda *a, **k: None
        W.snapshot = lambda *a, **k: flat
        ok, why = W.visible(load("topics/facts/surtsey.json"), 63.303, -20.605, 1.5)
        assert not ok and "statistika" in why, why
    finally:
        W.snapshot, W.vision = snap, real


@test("6 kamera v2 v engine (camera_track): ziadny skok, kamera sa hybe v kazdom beate, slucka konci na globuse")
def _():
    import orbit_engine as E
    fact, s, photos, _ = draft_from_ref("surtsey")
    spec = W.build(fact, s, photos, None, None, 21, None)
    spec.pop("open")                                         # stary uvod (prilet z globusu) pre stare specy
    t, beats = 0.15, copy.deepcopy(spec["beats"])
    for b in beats:                                          # casy ako z TTS: ~2,6 slova/s pri speed 1.1
        b["t0"], t = t, t + len(b["text"].split()) / 2.6 + 0.25
        b["t1"] = t
    total = t + spec["tail"]
    cams = E.camera_track(spec, beats, total, ())
    assert len(cams) == int(-(-total * E.FPS // 1))
    jumps = [abs(cams[i + 1][2] - cams[i][2]) for i in range(len(cams) - 1)]
    land = int((E.GLOBE_T - 0.3 + spec["fly0"]) * E.FPS)
    out0 = int(E.out_times(spec, total)[0] * E.FPS)
    assert max(jumps[land:out0]) < 0.12, f"skok zoomu {max(jumps[land:out0]):.3f}"
    still = max(len(x) for x in re.split("1+", "".join("0" if (abs(cams[i + 1][0] - cams[i][0]) + abs(cams[i + 1][1] - cams[i][1]) < 1e-7
                                                                and jumps[i] < 1e-9) else "1" for i in range(land, out0))) or [""])
    assert still < 0.5 * E.FPS, f"kamera stoji {still} snimok"
    assert abs(cams[-1][2] - E.GLOBE_ZEND) < 0.3, cams[-1]
    print(f"   kamera: {len(cams)} snimok, {total:.1f} s, z {min(c[2] for c in cams[land:out0]):.2f}-{max(c[2] for c in cams[land:out0]):.2f}")


@test("7 studeny start: snimok 0 = miesto (nie globus), pohyb do 0,5 s, 3 vzory striedane, slucka = 1. snimok, hook2")
def _():
    import orbit_engine as E
    fact, s, photos, _ = draft_from_ref("surtsey")
    pats = []
    for no in (21, 22, 23):
        spec = W.build(fact, copy.deepcopy(s), photos, None, None, no, None)
        assert spec["open"] == "auto" and spec["hook2"]["beat"] == 1, spec.get("hook2")
        assert spec["hook2"]["on"].lower() in tok(spec["beats"][1]["text"]), spec["hook2"]
        pats.append(E.open_pattern(spec))
        t, beats = 0.35, copy.deepcopy(spec["beats"])
        for b in beats:
            b["t0"], t = t, t + len(b["text"].split()) / 2.6 + 0.25
            b["t1"] = t
        total = t + spec["tail"]; spec["_total"] = total
        cams = E.camera_track(spec, beats, total, ())
        c0 = spec["beats"][0]["cam"]
        assert cams[0][2] >= c0["z"] - 0.3 and cams[0][2] > E.GLOBE_ZEND + 5, f"{pats[-1]}: snimok 0 z={cams[0][2]:.2f}"
        mv = abs(cams[int(0.5 * E.FPS)][2] - cams[0][2]) + abs(cams[int(0.5 * E.FPS)][0] - cams[0][0]) * 1e3
        assert mv > 0.05, f"{pats[-1]}: kamera sa do 0,5 s nehybe ({mv:.3f})"
        e = int(E.open_end(spec, beats) * E.FPS)
        assert abs(cams[e][2] - c0["z"]) < 0.25, f"{pats[-1]}: po uvode nie je na zabere haku ({cams[e][2]:.2f})"
        jumps = [abs(cams[i + 1][2] - cams[i][2]) for i in range(len(cams) - 1)]
        assert max(jumps[:e]) < 0.35 and max(jumps[e:int(E.out_times(spec, total)[0] * E.FPS)]) < 0.15, f"{pats[-1]}: skok zoomu {max(jumps):.3f}"   # uder dnu je zamerny
        assert all(abs(a - b) < 0.02 for a, b in zip(cams[-1], cams[0])), f"slucka: {cams[-1]} vs {cams[0]}"
        assert E.out_times(spec, total)[1] > total - 0.1
    assert len(set(pats)) == 3, pats                         # po sebe iduce diely maju iny uvod
    x = copy.deepcopy(s); x.pop("hook2"); x["beats"][1]["text"] = "It burst out of the sea off Iceland in a single eruption."
    W.repair_v2(x)                                           # bez cisla v beate 2 kod hook2 nedoplni -> model ho musi dat
    assert any("hook2" in e for e in W.validate_v2(x, photos, {"article": fact["extract"], "scale": None, "next": None}))
    assert "hook2" not in W.build(fact, x, photos, None, None, 24, None)
    x["beats"][1]["text"] = "For over a hundred years, incoming ships were held here."
    W.repair_v2(x)
    assert x["hook2"]["on"] == "hundred" and "100" in x["hook2"]["title"], x["hook2"]
    x["hook2"] = {"title": "SURTSEY", "on": "ships"}
    assert any("hook2 title" in e for e in W.v_hook2(x))
    old = load("specs/surtsey.json")                         # stary spec bez "open": po starom (globus)
    assert E.open_pattern(old) is None


@test("8 pisar #044: zrezane vety, hak prezradi pointu, popisny titulok, hook2 sa opravi kodom, mierne dlhe = makka chyba")
def _():
    d = load("drafts/deception_island.json")
    s, photos = copy.deepcopy(d["draft"]), d["photos"]
    fixed = copy.deepcopy(s); fixed["v2"] = True; W.repair_v2(fixed)   # rucne opraveny #044 prejde celou kontrolou
    art = load("topics/facts/deception_island.json")["extract"]
    assert not W.validate_v2(fixed, photos, {"article": art, "scale": None, "next": None}), W.validate_v2(fixed, photos, {"article": art, "scale": None, "next": None})
    bad = ["This circular island spans fifteen kilometers and hides volcano.",          # navrh z behu 50628300728
           "Port Foster stretches ten kilometers, forming harbour.",
           "Neptune's Bellows narrows to five hundred meters, entrance.",
           "Fifty seven percent glaciated, ice up to ten meters thick.",
           "Argentina and Spain operate research stations each summer.",
           "Over fifteen thousand visitors come each year.",
           "The island is the exposed portion of an active shield volcano thirty kilometers in diameter."]
    for b, t in zip(s["beats"], bad):
        b["text"] = t
    s["hooks"] = [{"text": bad[0], "title": "CIRCULAR ISLAND"}] + s["hooks"][1:]
    s["hook2"] = {"title": "SHELTERED HARBOUR", "on": "Port"}
    ctx = {"article": " ".join(b["text"] for b in s["beats"]), "scale": None, "next": None}
    errs = W.validate_v2(s, photos, ctx)
    for want in ("misses an article ('hides volcano')", "misses an article ('forming harbour')", "clipped sentence (ends on ', entrance')",
                 "gives away the ending ('volcano'", "title 'CIRCULAR ISLAND' only describes"):
        assert any(want in e for e in errs), (want, errs)
    assert W.v_grammar([{"text": "It forms a natural harbour ten kilometers long."}, {"text": "It lies off Dakar, Senegal."},
                        {"text": "Ships enter through a gap called Neptune's Bellows."}, {"text": "It holds salt."}]) == []
    assert W.leak_words("This island was poisoned for decades.", "It was used in a wartime trial.") == []
    x = copy.deepcopy(s)                                     # hak bez pointy z kandidatov vymeni kod, nie novy pokus
    x["hooks"] = [{"text": x["beats"][0]["text"], "title": "CIRCULAR ISLAND"},
                  {"text": "Ships sail straight into this island every summer.", "title": "SHIPS SAIL INSIDE"}]
    x["hook2"] = {"title": "SHELTERED HARBOUR", "on": "Harbour"}
    x["beats"][1]["text"] = "Inside lies a harbour ten kilometers long."
    W.repair_v2(x)
    y = copy.deepcopy(x); y["hook2"] = {"title": "10 KILOMETERS LONG", "on": "Port"}   # "on" mimo beatu 2 -> cislo
    W.repair_v2(y)
    assert y["hook2"]["on"] == "ten", y["hook2"]
    assert x["beats"][0]["text"].startswith("Ships sail") and not W.v_leak(x), x["beats"][0]
    assert x["hook2"]["on"] == "ten" and x["hook2"]["title"] == "10 KILOMETERS LONG", x["hook2"]
    assert not any("hook2" in e for e in W.v_hook2(x) + W.v_titles(x)), W.v_hook2(x) + W.v_titles(x)
    long = [{"text": ("word " * 110)[:515]}]                 # 500-530 znakov: makka (od 3. pokusu prejde), nad 530 tvrda
    e1 = [e for e in W.validate_v2({"beats": long}, [], ctx) if "too long" in e]
    assert e1 and W.SOFT.search(e1[0]) and W.fine(e1, 2, True) and not W.fine(e1, 1, True) and not W.fine(e1, 2), e1
    e2 = [e for e in W.validate_v2({"beats": [{"text": ("word " * 120)[:560]}]}, [], ctx) if "too long" in e]
    assert e2 and not W.SOFT.search(e2[0]), e2


@test("9 cisla na obrazovke = cisla hlasu (#026, #036, #041, #042, #045, #047, #049), popis nezacina zamietnutym hakom")
def _():
    lab = lambda t: (W.auto_stamp(t) or {}).get("label")
    two = "Eruptions in two thousand seven and two thousand eight affected the region."
    assert W.num_label(two) == "Eruptions in 2007 and 2008 affected the region." and lab(two) is None, (W.num_label(two), lab(two))
    assert W.stamp_fix("2007-2008 ERUPTIONS", two) == "2007-2008 ERUPTIONS"
    assert W.num_label("1.7 BILLION YEARS") == "1.7 BILLION YEARS" and W.num_label("460 MILLION YEARS") == "460 MILLION YEARS"
    assert W.num_label("NINETEEN SIXTIES") == "1960s" and lab("The idea emerged in the nineteen sixties.") is None
    assert W.num_label("In March two thousand twenty six two missiles missed.") == "In March 2026 2 missiles missed."
    assert W.num_label("Established in eighteen hundred and forty-nine.") == "Established in 1849."
    assert W.num_label("It rises two thousand and ten metres, one hundred and five wide.") == "It rises 2,010 metres, 105 wide."
    ring = "The land ring around the lagoon is one point seven square kilometres."
    assert lab(ring) == W.stamp_fix("7 SQUARE KILOMETRES", ring) == "1.7 SQUARE KILOMETRES"
    assert W.stamp_fix("1927 EMERGED", "Anak Krakatoa emerged in nineteen twenty seven, growing yearly.") == "1927 EMERGED"
    for label, text, want in (("135 KM", "The island covers one hundred thirty five square kilometres.", "135 SQUARE KILOMETRES"),
                              ("2,243", "The city had a population of two thousand two hundred forty-three in two thousand twenty.", None),
                              ("110", "The figure stretches one hundred ten metres, carved into chalk.", "110"),
                              ("15 KM", "Its northern basin is fifteen kilometres wide at its widest point.", "15 KM"),
                              ("9.4 KM", "Its base circles nine point four kilometers around.", "9.4 KM")):
        x = {"v2": True, "beats": [{"text": "This island is quiet."}, {"text": "It lies far away."},
                                   {"text": text, "overlay": {"type": "ruler", "on": text.split()[1], "label": label}}]}
        W.repair_v2(x)
        o = x["beats"][2]["overlay"]
        assert (o or {}).get("label") == want and (o is None or (o["type"] == "ruler") == (want == label) or o["type"] == "highlight"), (label, o)
    s = {"description": "This crater formed fourteen hundred million years ago. It lies in Australia.", "beats": [{"text": "This uplift is high."}],
         "hooks": [{"text": "This crater formed fourteen hundred million years ago."}, {"text": "This uplift is high."}]}
    assert W.own_hook(s) == "This uplift is high. It lies in Australia."
    assert W.own_hook(dict(s, description="Krakatoa blew up. It lies in Indonesia.")) == "Krakatoa blew up. It lies in Indonesia."


for name, st, msg in results:
    print(f"{st}  {name}" + (f"\n      {msg}" if msg else ""))
sys.exit(1 if any(st != "PASS" for _, st, _ in results) else 0)
