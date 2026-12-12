"""Public game data used by the helper's own features (nothing is read from the game itself).

- Korean <-> English item/option names: the official trade sites publish the same lists in both
  languages (same ids), which lets a Korean item copied in game be handed to the PoB engine.
- Currency prices and class popularity: poe.ninja (global servers; a reference for Kakao servers).
Everything is cached under data/gamedata and refreshed in the background.
"""
import difflib, json, os, re, threading, time, urllib.parse, urllib.request

UA = "Mozilla/5.0 poe2-helper"
KR = "https://poe.kakaogames.com/api/trade2/data/"
EN = "https://www.pathofexile.com/api/trade2/data/"
NINJA = "https://poe.ninja/poe2/api/"
KR_TRADE = "https://poe.kakaogames.com/trade2/search/poe2/"

DIR = None            # set by init()
_lock = threading.Lock()
_cache = {}
T = {"ready": False, "error": None}   # translation tables, filled by _build()

EXCHANGE_TYPES = ["Currency", "Fragments", "Runes", "Essences", "Ritual", "Breach", "Delirium", "Expedition",
                  "Abyss", "UncutGems", "LineageSupportGems", "Vaal", "Verisium"]


def init(data_dir):
    global DIR
    DIR = os.path.join(data_dir, "gamedata")
    os.makedirs(DIR, exist_ok=True)
    threading.Thread(target=_safe_build, daemon=True).start()


def _fetch(url, name, max_age):
    """JSON from the cache file if fresh, else from the web (falling back to a stale file)."""
    p = os.path.join(DIR, name + ".json")
    with _lock:
        hit = _cache.get(name)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    data = None
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age:
        try:
            data = json.load(open(p, encoding="utf-8"))
        except Exception:
            data = None
    if data is None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
            data = json.loads(raw)
            with open(p, "w", encoding="utf-8") as f:
                f.write(raw)
        except Exception:
            if not os.path.exists(p):
                raise
            data = json.load(open(p, encoding="utf-8"))
    with _lock:
        _cache[name] = (time.time(), data)
    return data


WEEK, HOUR = 7 * 86400, 3600


def _strip_local(s):
    return re.sub(r"\s*\((?:Local|특정)\)\s*$", "", s)


def _tmpl_regex(t):
    """'냉기 저항 #%' -> regex capturing each number (with its sign)."""
    parts = [re.escape(x) for x in t.split("#")]
    return re.compile("^" + r"([+-]?\d+(?:\.\d+)?)".join(parts) + "$")


def _align(kr, en):
    """Pair two item lists that are in the same order except for a few entries missing on one side.
    Each entry is described by how far back its base type last appeared, which survives insertions."""
    def sig(lst):
        last, out = {}, []
        for i, x in enumerate(lst):
            t = x.get("type")
            out.append((bool((x.get("flags") or {}).get("unique")), i - last[t] if t in last else 0, bool(x.get("disc"))))
            last[t] = i
        return out
    def seq_pairs(a, b):
        if len(a) == len(b):
            return list(zip(a, b))
        out = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, sig(a), sig(b), autojunk=False).get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                out += [(a[i1 + k], b[j1 + k]) for k in range(i2 - i1)]
        return out
    is_u = lambda x: bool(x.get("flags"))
    pairs = seq_pairs([x for x in kr if is_u(x)], [x for x in en if is_u(x)])
    kb, eb = [x for x in kr if not is_u(x)], [x for x in en if not is_u(x)]
    if len(kb) == len(eb):
        return pairs + list(zip(kb, eb))
    # plain bases: one side has a few extra entries. Bases named by the uniques are anchors; the stretches
    # between two anchors are paired when they are the same length on both sides.
    known = {a["type"]: b["type"] for a, b in pairs}
    epos = {x["type"]: j for j, x in enumerate(eb)}
    anchors = [(-1, -1)]
    for i, x in enumerate(kb):
        j = epos.get(known.get(x["type"]))
        if j is not None and j > anchors[-1][1]:
            anchors.append((i, j))
    anchors.append((len(kb), len(eb)))
    for (i0, j0), (i1, j1) in zip(anchors, anchors[1:]):
        if i0 >= 0:
            pairs.append((kb[i0], eb[j0]))
        if i1 - i0 == j1 - j0:
            pairs += [(kb[i0 + k], eb[j0 + k]) for k in range(1, i1 - i0)]
    return pairs


def _safe_build():
    try:
        _build()
    except Exception as ex:
        T["error"] = str(ex)


def _build():
    ks, es = _fetch(KR + "stats", "kr_stats", WEEK)["result"], _fetch(EN + "stats", "en_stats", WEEK)["result"]
    en_by_id = {x["id"]: x["text"] for g in es for x in g["entries"]}
    stat_exact, stat_rx, stat_ids, kr_stat_text = {}, [], {}, {}
    for g in ks:
        for x in g["entries"]:
            e = en_by_id.get(x["id"])
            if not e or "\n" in x["text"]:
                continue
            k, e2 = _strip_local(x["text"]), _strip_local(e)
            kr_stat_text.setdefault(e2.lower(), k)
            if g["id"] == "explicit":
                stat_ids.setdefault(e2.lower(), x["id"])
            if k in stat_exact:
                continue
            stat_exact[k] = e2
            if "#" in k:
                stat_rx.append((k.split("#")[0], _tmpl_regex(k), e2))
    ki, ei = _fetch(KR + "items", "kr_items", WEEK)["result"], _fetch(EN + "items", "en_items", WEEK)["result"]
    eg = {g["id"]: g["entries"] for g in ei}
    base, uniq, names = {}, {}, []      # kr base -> en base, kr unique name -> en name, search rows
    for g in ki:
        fwd, back = {}, {}
        for a, b in _align(g["entries"], eg.get(g["id"], [])):
            # keep only pairs consistent with a one-to-one base-name mapping
            if fwd.setdefault(a["type"], b["type"]) != b["type"] or back.setdefault(b["type"], a["type"]) != a["type"]:
                continue
            if a.get("name") and b.get("name"):
                uniq[a["name"]] = b["name"]
            names.append({"ko": a.get("text") or a["type"], "en": b.get("text") or b["type"], "kind": g["id"],
                          "unique": bool((a.get("flags") or {}).get("unique"))})
        base.update(fwd)
    # variants such as "룬벼림 X": learn the prefix translation from pairs already known, apply to the rest
    prefix = {}
    for k, e in base.items():
        p, _, rest = k.partition(" ")
        if rest in base and e.endswith(" " + base[rest]):
            prefix.setdefault(p, e[:-len(base[rest]) - 1])
    for g in ki:
        for x in g["entries"]:
            k = x["type"]
            p, _, rest = k.partition(" ")
            if k not in base and p in prefix and rest in base:
                base[k] = prefix[p] + " " + base[rest]
    kst, est = _fetch(KR + "static", "kr_static", WEEK)["result"], _fetch(EN + "static", "en_static", WEEK)["result"]
    en_cur = {x["id"]: x["text"] for g in est for x in g["entries"]}
    cur = {}                            # kr currency name -> (id, en name)
    for g in kst:
        for x in g["entries"]:
            if x["id"] in en_cur:
                cur[x["text"]] = (x["id"], en_cur[x["id"]])
                names.append({"ko": x["text"], "en": en_cur[x["id"]], "kind": "currency", "id": x["id"], "unique": False})
    T.update(stat_exact=stat_exact, stat_rx=stat_rx, stat_ids=stat_ids, kr_stat_text=kr_stat_text, base=base, uniq=uniq,
             bases_by_len=sorted(base, key=len, reverse=True), cur=cur, names=names, ready=True, error=None)


# ----------------------------------------------------------------------------------------------
# Korean item text (Ctrl+C in game) -> English text the PoB engine can read
RARITY = {"일반": "NORMAL", "마법": "MAGIC", "희귀": "RARE", "고유": "UNIQUE",
          "normal": "NORMAL", "magic": "MAGIC", "rare": "RARE", "unique": "UNIQUE"}
TAG_RE = re.compile(r"\s*\((implicit|rune|enchant|fractured|desecrated|crafted|고정|룬|인챈트|분열|훼손|제작)\)\s*$")
TAG_EN = {"고정": "implicit", "룬": "rune", "인챈트": "enchant", "분열": "fractured", "훼손": "desecrated", "제작": "crafted"}


def looks_like_item(text):
    head = text.lstrip()[:60]
    return head.startswith(("아이템 종류:", "Item Class:", "아이템 희귀도:", "Rarity:"))


def stat_to_en(line):
    """One Korean option line -> English, or None if it is not a known option."""
    line = line.strip()
    m = TAG_RE.search(line)
    tag = ""
    if m:
        tag = " (" + TAG_EN.get(m.group(1), m.group(1)) + ")"
        line = line[:m.start()]
    line = re.sub(r"\(\d+(?:\.\d+)?[-~—]\d+(?:\.\d+)?\)", "", line)   # advanced copy shows (min-max) ranges
    en = T["stat_exact"].get(line)
    if en and "#" not in en:
        return en + tag
    for prefix, rx, en in T["stat_rx"]:
        if not line.startswith(prefix):
            continue
        mm = rx.match(line)
        if mm:
            vals = list(mm.groups())
            out = en
            for v in vals:
                out = out.replace("#", v, 1)
            return out + tag
    return None


def item_to_en(text):
    """Returns {"text": english item text, "name", "base", "rarity", "ko", "unknown": [lines not understood]}."""
    if not T["ready"]:
        raise RuntimeError("게임 데이터(한글↔영문)를 아직 내려받는 중입니다. 잠시 뒤 다시 해 주세요."
                           + (" (" + T["error"] + ")" if T["error"] else ""))
    text = text.replace("\r\n", "\n").strip()
    if text.startswith(("Item Class:", "Rarity:")):
        head = [l for l in text.split("\n")[:6]]
        return {"text": text, "ko": head[2] if len(head) > 2 else "", "english": True, "unknown": []}
    sections = [s.strip().split("\n") for s in re.split(r"\n-{4,}\n", text)]
    head = sections[0]
    rarity, name_lines = "RARE", []
    for l in head:
        if l.startswith("아이템 종류:"):
            continue
        if "희귀도:" in l:
            rarity = RARITY.get(l.split(":", 1)[1].strip(), "RARE")
            continue
        name_lines.append(l.strip())
    ko_name = " ".join(name_lines)
    base_ko = next((b for b in T["bases_by_len"] if b in name_lines[-1]), None) if name_lines else None
    if not base_ko and name_lines and name_lines[-1] in T["cur"]:
        cid, en = T["cur"][name_lines[-1]]
        return {"currency": cid, "name": en, "ko": ko_name, "unknown": []}
    if not base_ko:
        raise RuntimeError("아이템 종류를 알아보지 못했습니다: " + ko_name)
    base_en = T["base"][base_ko]
    title = "New Item"
    if rarity == "UNIQUE" and len(name_lines) > 1:
        title = T["uniq"].get(name_lines[0], name_lines[0])
    out = ["Rarity: " + rarity]
    if rarity in ("RARE", "UNIQUE"):
        out += [title, base_en]
    else:
        out += [base_en]
    mods, unknown, ilvl = [], [], None
    for sec in sections[1:]:
        for l in sec:
            l = l.strip()
            m = re.match(r"아이템 레벨:\s*(\d+)", l)
            if m:
                ilvl = m.group(1)
                continue
            m = re.match(r"품질:\s*\+?(\d+)%", l)
            if m:
                out.append("Quality: +" + m.group(1) + "%")
                continue
            en = stat_to_en(l)
            if en:
                mods.append(en)
            elif re.search(r"\d", l) and ":" not in l and not l.startswith(("{", "(")):
                unknown.append(l)
    if ilvl:
        out.append("Item Level: " + ilvl)
    return {"text": "\n".join(out + mods), "name": title if title != "New Item" else base_en, "base": base_en,
            "rarity": rarity, "ko": ko_name, "unknown": unknown, "mods": mods}


# ----------------------------------------------------------------------------------------------
# Prices (poe.ninja currency exchange) and class popularity
def leagues():
    idx = _fetch(NINJA + "data/index-state", "ninja_index", HOUR)
    return [{"name": l["name"], "indexed": l.get("indexed"), "hardcore": l.get("hardcore")} for l in idx["economyLeagues"]]


def default_league():
    ls = leagues()
    return next((l["name"] for l in ls if l["indexed"] and not l["hardcore"]), ls[0]["name"] if ls else "Standard")


def prices(league=None):
    """{currency id: {"name", "divine", "exalted", "change"}} over every exchange category."""
    league = league or default_league()
    out, rates = {}, {}
    for typ in EXCHANGE_TYPES:
        try:
            d = _fetch(NINJA + "economy/exchange/current/overview?league=%s&type=%s" % (urllib.parse.quote(league), typ),
                       "ninja_%s_%s" % (re.sub(r"\W", "", league), typ), HOUR)
        except Exception:
            continue
        rates = d["core"].get("rates") or rates
        names = {i["id"]: i["name"] for i in d.get("items", [])}
        for l in d.get("lines", []):
            v = l.get("primaryValue") or 0
            out[l["id"]] = {"name": names.get(l["id"], l["id"]), "divine": v, "kind": typ,
                            "exalted": v * (rates.get("exalted") or 0), "change": (l.get("sparkline") or {}).get("totalChange")}
    if "divine" not in out:
        out["divine"] = {"name": "Divine Orb", "divine": 1, "exalted": rates.get("exalted") or 0, "kind": "Currency", "change": None}
    return {"league": league, "rates": rates, "items": out}


def price_table(league=None, q=""):
    p = prices(league)
    ko = {v[0]: k for k, v in T.get("cur", {}).items()}
    rows = [dict(v, id=k, ko=ko.get(k, v["name"])) for k, v in p["items"].items()]
    q = q.strip().lower()
    if q:
        rows = [r for r in rows if q in r["ko"].lower() or q in r["name"].lower()]
    rows.sort(key=lambda r: -r["divine"])
    return {"league": p["league"], "rates": p["rates"], "rows": rows}


def price_of(currency_id, league=None):
    return prices(league)["items"].get(currency_id)


def meta():
    """Class popularity per league from poe.ninja's build index."""
    d = _fetch(NINJA + "data/build-index-state", "ninja_builds", HOUR)
    out = []
    for l in d.get("leagueBuilds", []):
        out.append({"league": l["leagueName"], "total": l.get("total"), "hardcore": l.get("hardcore"),
                    "url": "https://poe.ninja/poe2/builds/" + l["leagueUrl"],
                    "classes": [{"name": s["class"], "pct": s["percentage"], "trend": s.get("trend")} for s in l.get("statistics", [])]})
    return out


# ----------------------------------------------------------------------------------------------
# Search (Korean or English) and trade-site links
def search(q, limit=40):
    if not T["ready"]:
        return []
    q = q.strip().lower()
    if not q:
        return []
    hits = [n for n in T["names"] if q in n["ko"].lower() or q in n["en"].lower()]
    hits.sort(key=lambda n: (not n["ko"].lower().startswith(q), len(n["ko"])))
    out = []
    for n in hits[:limit]:
        r = dict(n)
        r["db"] = "https://poe2db.tw/kr/" + urllib.parse.quote(n["en"].replace(" ", "_"))
        out.append(r)
    stats = [{"ko": k, "en": e, "kind": "stat"} for k, e in T["stat_exact"].items() if q in k.lower() or q in e.lower()]
    stats.sort(key=lambda s: len(s["ko"]))
    return out + stats[:max(0, limit - len(out)) or 8]


NUM = r"[+-]?(?:\(\d[\d.]*-\d[\d.]*\)|\d+(?:\.\d+)?)"   # 25, +25, (10-20), +(10-20)


def stat_ko(en_line):
    """English option line (from PoB) -> Korean, numbers kept. Falls back to the English text."""
    if not T["ready"]:
        return en_line
    nums = re.findall(NUM, en_line)
    key = re.sub(NUM, "#", en_line).lower()
    ko = T["kr_stat_text"].get(key)
    if not ko:
        return en_line
    for n in nums:
        ko = ko.replace("#", n, 1)
    return ko


def trade_url(league, type_en=None, stat_lines=(), name_en=None, online=True):
    """Kakao trade-site search link. stat_lines: English option lines; their numbers become minimums."""
    filters = []
    for line in stat_lines:
        nums = re.findall(r"\d+(?:\.\d+)?", line)
        key = re.sub(NUM, "#", line).lower()
        sid = T.get("stat_ids", {}).get(key)
        if sid:
            f = {"id": sid}
            if nums:
                f["value"] = {"min": float(nums[0])}
            filters.append(f)
    q = {"query": {"status": {"option": "online" if online else "any"},
                   "stats": [{"type": "and", "filters": filters}]},
         "sort": {"price": "asc"}}
    if type_en:
        q["query"]["type"] = type_en
    if name_en:
        q["query"]["name"] = name_en
    return KR_TRADE + urllib.parse.quote(league) + "?q=" + urllib.parse.quote(json.dumps(q, separators=(",", ":")))


_KO_BY_EN = {}


def name_ko(en):
    """Korean name of a gem/item/currency by its English name, or None."""
    if not T.get("ready"):
        return None
    if not _KO_BY_EN:
        for n in T["names"]:
            _KO_BY_EN.setdefault(n["en"].lower(), n["ko"])
    return _KO_BY_EN.get((en or "").lower())
