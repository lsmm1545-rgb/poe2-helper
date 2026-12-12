"""Price check: an item copied in game (Ctrl+C) is looked up on the Kakao trade site.

Only the item text you copied and the public trade-site search are used; nothing is read from or sent to the
game. The trade site allows few searches (about 5 per 10 s, 15 per minute, 30 per 5 minutes per IP), so every
search goes through a limiter that refuses rather than risk a lock-out, and identical searches are cached.
"""
import datetime as dt, json, math, re, threading, time, urllib.error, urllib.parse, urllib.request

import gamedata

API = "https://poe.kakaogames.com/api/trade2/"
SITE = "https://poe.kakaogames.com/trade2/search/poe2/"
UA = gamedata.UA
WEEK = 7 * 86400

STATE = {"seq": 0, "item": None, "opts": None, "res": None, "busy": False, "error": None, "t": 0}
_lock = threading.Lock()
_tbl = {}
_cache = {}                     # query json -> (time, result)
# max hits : period (s) : lock-out (s), as the site reports them; updated from every response
RULES = {"search": [(5, 10), (15, 60), (30, 300)], "fetch": [(12, 4), (16, 12), (50, 300)]}
HITS = {"search": [], "fetch": []}
BLOCK = {"until": 0}


# ----------------------------------------------------------------------------------------------
# Korean option text -> trade-site stat ids
def _tables():
    if _tbl:
        return _tbl
    ks = gamedata._fetch(gamedata.KR + "stats", "kr_stats", WEEK)["result"]
    exact, rx = {}, []
    for g in ks:
        for x in g["entries"]:
            t = x["text"]
            if "\n" in t:
                continue
            local = "(특정)" in t or "(Local)" in t
            k = gamedata._strip_local(t)
            row = (g["id"], x["id"], local)
            if k not in exact:
                exact[k] = []
                if "#" in k:
                    rx.append((k.split("#")[0], gamedata._tmpl_regex(k), k))
            exact[k].append(row)
    rx.sort(key=lambda r: -len(r[2]))          # the longest (most specific) template wins
    f = gamedata._fetch(gamedata.KR + "filters", "kr_filters", WEEK)["result"]
    cats = {}
    for grp in f:
        for fl in grp["filters"]:
            if fl["id"] == "category":
                for o in (fl.get("option") or {}).get("options", []):
                    if o.get("id"):
                        cats.setdefault(o["text"].replace(" ", ""), o["id"])
    st = gamedata._fetch(gamedata.KR + "static", "kr_static", WEEK)["result"]
    cur = {x["id"]: x["text"] for g in st for x in g["entries"]}
    _tbl.update(exact=exact, rx=rx, cats=cats, cur=cur)
    return _tbl


def _match(line):
    """Korean option line (numbers as copied) -> (template, [numbers]) or None."""
    t = _tables()
    if line in t["exact"]:
        return line, []
    for prefix, r, k in t["rx"]:
        if line.startswith(prefix):
            m = r.match(line)
            if m:
                return k, [float(v) for v in m.groups()]
    return None


GROUP_HDR = [("고정", "implicit"), ("룬", "rune"), ("인챈트", "enchant"), ("분열", "fractured"), ("훼손", "desecrated"),
             ("접두어", "explicit"), ("접미어", "explicit"), ("고유", "explicit")]
TAGS = {"implicit": "implicit", "고정": "implicit", "rune": "rune", "룬": "rune", "enchant": "enchant", "인챈트": "enchant",
        "fractured": "fractured", "분열": "fractured", "desecrated": "desecrated", "훼손": "desecrated",
        "crafted": "explicit", "제작": "explicit"}
PROPS = {"방어도": "ar", "회피": "ev", "에너지 보호막": "es", "정신력": "spirit", "막기 확률": "block"}
GROUP_KO = {"implicit": "고정", "rune": "룬", "enchant": "인챈트", "fractured": "분열", "desecrated": "훼손", "explicit": ""}


def parse(text):
    text = text.replace("\r\n", "\n").strip()
    secs = [s.strip().split("\n") for s in re.split(r"\n-{4,}\n", text)]
    head = [l.strip() for l in secs[0] if l.strip()]
    cls, rarity, names = "", "rare", []
    for l in head:
        if l.startswith("아이템 종류:"):
            cls = l.split(":", 1)[1].strip()
        elif "희귀도:" in l:
            rarity = {"일반": "normal", "마법": "magic", "희귀": "rare", "고유": "unique"}.get(l.split(":", 1)[1].strip(), "rare")
        else:
            names.append(l)
    t = _tables()
    cat = t["cats"].get(cls.replace(" ", ""))
    base = next((b for b in gamedata.T.get("bases_by_len", []) if names and b in names[-1]), None)
    item = {"cls": cls, "cat": cat, "rarity": rarity, "name": names[0] if names else "", "base": base or (names[-1] if names else ""),
            "ilvl": None, "quality": None, "props": {}, "stats": [], "corrupted": False}
    item["title"] = " ".join(names)
    local_first = bool(cat) and cat.split(".")[0] in ("weapon", "armour")
    for sec in secs[1:]:
        group = "explicit"
        for raw in sec:
            l = raw.strip()
            if not l:
                continue
            if l.startswith("{"):
                group = next((g for k, g in GROUP_HDR if k in l[:12]), "explicit")
                continue
            if l in ("타락", "Corrupted"):
                item["corrupted"] = True
                continue
            m = re.match(r"아이템 레벨:\s*(\d+)", l)
            if m:
                item["ilvl"] = int(m.group(1)); continue
            m = re.match(r"품질:\s*\+?(\d+)%", l)
            if m:
                item["quality"] = int(m.group(1)); continue
            m = re.match(r"([^:]+):\s*([\d.]+)", l)
            if m:
                if m.group(1).strip() in PROPS:
                    item["props"][PROPS[m.group(1).strip()]] = float(m.group(2))
                continue
            g = group
            tm = gamedata.TAG_RE.search(l)
            if tm:
                g = TAGS.get(tm.group(1), g)
                l = l[:tm.start()]
            clean = re.sub(r"\(\d+(?:\.\d+)?[-~—]\d+(?:\.\d+)?\)", "", l).strip()
            hit = _match(clean)
            if not hit:
                continue
            tmpl, nums = hit
            rows = t["exact"][tmpl]
            cand = [r for r in rows if r[0] == g] or [r for r in rows if r[0] == "explicit"] or rows
            cand.sort(key=lambda r: r[2] != local_first)
            value = round(sum(nums) / len(nums), 1) if nums else None
            item["stats"].append({"ko": clean, "group": g, "id": cand[0][1], "value": value})
    return item


VALUABLE = re.compile(r"최대 생명력|최대 마나|저항|에너지 보호막|방어도|회피|스킬 레벨|공격 속도|시전 속도|치명타|피해|이동 속도|"
                      r"정신력|^힘|^민첩|^지능|모든 능력치|희귀도|투사체|명중|막기|재사용|효과 범위|지속시간")


def default_opts(item):
    """Which filters start switched on, and their starting minimum (about 90% of the item's own number).
    Only options people pay for start on: with every small option on, nothing on the market matches."""
    uniq = item["rarity"] == "unique"
    jewel = (item["cat"] or "").startswith("accessory")      # ring/amulet/belt implicits come with the base
    stats = []
    for s in item["stats"]:
        on = (not uniq and s["group"] in ("explicit", "implicit", "fractured", "desecrated")
              and not (jewel and s["group"] == "implicit") and bool(VALUABLE.search(s["ko"])))
        v = s["value"]
        mn = None if v is None else (math.floor(v * 0.9) if abs(v) >= 5 else v)
        stats.append({"on": on, "min": mn, "max": None})
    props = {k: {"on": False, "min": math.floor(v * 0.9), "max": None} for k, v in item["props"].items()}
    return {"stats": stats, "props": props, "online": True, "base": uniq,
            "ilvl": {"on": False, "min": item["ilvl"], "max": None},
            "quality": {"on": False, "min": item["quality"], "max": None}}


def build_query(item, o):
    def rng(x):
        r = {}
        if x.get("min") not in (None, ""):
            r["min"] = float(x["min"])
        if x.get("max") not in (None, ""):
            r["max"] = float(x["max"])
        return r
    filters = []
    for s, x in zip(item["stats"], o["stats"]):
        if x.get("on"):
            f = {"id": s["id"], "disabled": False}
            if rng(x):
                f["value"] = rng(x)
            filters.append(f)
    q = {"status": {"option": "online" if o.get("online", True) else "any"},
         "stats": [{"type": "and", "filters": filters}], "filters": {}}
    tf = {}
    if item["rarity"] == "unique":
        q["name"] = item["name"]
        q["type"] = item["base"]
        tf["rarity"] = {"option": "unique"}
    else:
        if o.get("base"):
            q["type"] = item["base"]
        elif item["cat"]:
            tf["category"] = {"option": item["cat"]}
        tf["rarity"] = {"option": "nonunique"}
    for k in ("ilvl", "quality"):
        if o.get(k, {}).get("on") and rng(o[k]):
            tf[k] = rng(o[k])
    q["filters"]["type_filters"] = {"filters": tf}
    eq = {k: rng(x) for k, x in o.get("props", {}).items() if x.get("on") and rng(x)}
    if eq:
        q["filters"]["equipment_filters"] = {"filters": eq}
    return {"query": q, "sort": {"price": "asc"}}


# ----------------------------------------------------------------------------------------------
# Trade-site requests, kept under the site's limits
def _allow(kind):
    now = time.time()
    if now < BLOCK["until"]:
        return BLOCK["until"] - now
    h = HITS[kind] = [x for x in HITS[kind] if now - x < 600]
    wait = 0
    for mx, per in RULES[kind]:
        recent = [x for x in h if now - x < per]
        if len(recent) >= mx - (1 if kind == "search" else 0):    # keep one search spare
            wait = max(wait, per - (now - recent[0]))
    return wait


def _rules_from(headers, kind):
    v = headers.get("X-Rate-Limit-Ip")
    if v:
        try:
            RULES[kind] = [(int(a), int(b)) for a, b, _ in (r.split(":") for r in v.split(","))][:3]
        except Exception:
            pass


def _req(kind, url, body=None):
    wait = _allow(kind)
    if wait > 0:
        raise RuntimeError(f"거래소 검색 횟수 제한 때문에 {math.ceil(wait)}초 뒤에 다시 검색할 수 있어요.")
    HITS[kind].append(time.time())
    r = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                               headers={"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as f:
            _rules_from(f.headers, kind)
            return json.loads(f.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        if ex.code == 429:
            BLOCK["until"] = time.time() + int(ex.headers.get("Retry-After") or 60)
            raise RuntimeError(f"거래소가 잠시 검색을 막았어요. {int(ex.headers.get('Retry-After') or 60)}초 뒤에 다시 해 주세요.")
        try:
            msg = json.loads(ex.read().decode("utf-8"))["error"]["message"]
        except Exception:
            msg = str(ex)
        raise RuntimeError("거래소 오류: " + msg)


def kakao_league(name):
    try:
        ls = [x["id"] for x in gamedata._fetch(gamedata.KR + "leagues", "kr_leagues", 86400)["result"]]
    except Exception:
        return name
    return name if name in ls else (ls[0] if ls else name)


def _age(iso):
    try:
        s = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds()
    except Exception:
        return ""
    if s < 3600:
        return f"{max(1, int(s // 60))}분"
    if s < 86400:
        return f"{int(s // 3600)}시간"
    return f"{int(s // 86400)}일"


def search(item, o, league):
    lg = kakao_league(league)
    body = build_query(item, o)
    key = lg + json.dumps(body, sort_keys=True)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < 90:
        return hit[1]
    res = _req("search", API + "search/poe2/" + urllib.parse.quote(lg), body)
    ids, qid = res.get("result") or [], res.get("id")
    rows = []
    if ids:
        f = _req("fetch", API + "fetch/" + ",".join(ids[:10]) + "?query=" + qid)
        try:
            rates = gamedata.prices(league)["items"]
        except Exception:
            rates = {}
        cur = _tables()["cur"]
        for x in f.get("result") or []:
            if not x:
                continue
            l, it = x.get("listing") or {}, x.get("item") or {}
            p = l.get("price") or {}
            c = p.get("currency")
            ex = (rates.get(c) or {}).get("exalted") if c else None
            q = next((pp["values"][0][0] for pp in it.get("properties", []) if "퀄리티" in pp.get("name", "") and pp.get("values")), "")
            rows.append({"amount": p.get("amount"), "cur": c, "curKo": cur.get(c, c or ""),
                         "ex": (p.get("amount") or 0) * ex if ex else None,
                         "ilvl": it.get("ilvl"), "quality": re.sub(r"[^\d]", "", str(q)) or "",
                         "account": (l.get("account") or {}).get("name", ""), "age": _age(l.get("indexed") or ""),
                         "corrupted": bool(it.get("corrupted"))})
    exs = sorted(r["ex"] for r in rows if r["ex"])
    out = {"total": res.get("total", 0), "rows": rows, "league": lg,
           "url": SITE + urllib.parse.quote(lg) + "/" + qid if qid else SITE + urllib.parse.quote(lg),
           "median": exs[len(exs) // 2] if exs else None, "low": exs[0] if exs else None}
    _cache[key] = (time.time(), out)
    return out


# ----------------------------------------------------------------------------------------------
# State shared with the price window (price_win.py polls /api/x/price_state)
def start(text, league):
    """A newly copied item: parse it, show it, and search with the default filters (in the background)."""
    try:
        item = parse(text)
    except Exception as ex:
        with _lock:
            STATE.update(seq=STATE["seq"] + 1, item=None, opts=None, res=None, busy=False, error="아이템을 읽지 못했어요: " + str(ex),
                         t=time.time())
        return
    o = default_opts(item)
    with _lock:
        STATE.update(seq=STATE["seq"] + 1, item=item, opts=o, res=None, busy=True, error=None, t=time.time())
    threading.Thread(target=_run, args=(STATE["seq"], item, o, league), daemon=True).start()


def research(seq, o, league):
    with _lock:
        if seq != STATE["seq"] or not STATE["item"]:
            return state()
        STATE.update(opts=o, busy=True, error=None)
        item = STATE["item"]
    threading.Thread(target=_run, args=(seq, item, o, league), daemon=True).start()
    return state()


def _run(seq, item, o, league):
    try:
        res, err = search(item, o, league), None
    except Exception as ex:
        res, err = None, str(ex)
    with _lock:
        if seq == STATE["seq"]:
            STATE.update(res=res, error=err, busy=False)


def state():
    with _lock:
        s = dict(STATE)
    if s["item"]:
        s["groupKo"] = GROUP_KO
    return s
