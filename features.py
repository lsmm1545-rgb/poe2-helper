"""The helper's own extra features: item check on Ctrl+C, prices, trade-search links, build score,
danger warnings, play timer, crafting odds, loot filter. All of them work from copied text, public
data and the PoB engine; nothing is read from or sent to the game.
"""
import ctypes, json, os, re, sys, threading, time

import gamedata
import konames
import pricecheck

CTX = {}       # engine(), char, zone, area_info(), char_stats(), data_dir, load_config(), save_config()
ITEMS = []     # newest first: results of the last copied items
RUN = {"buf": []}
GEAR = {"until": 0, "log": []}   # gear registration mode: Ctrl+C on a worn item puts it into the build
CLASS_EN = {"레인저": "Ranger", "워리어": "Warrior", "소서리스": "Sorceress", "머서너리": "Mercenary", "몽크": "Monk",
            "위치": "Witch", "헌트리스": "Huntress", "드루이드": "Druid", "듀얼리스트": "Duelist", "섀도우": "Shadow"}
CLASS_KO = {v: k for k, v in CLASS_EN.items()}
CLASS_EN["쉐도우"] = "Shadow"   # the game's Korean text is not confirmed yet: both spellings are taken


def init(**ctx):
    CTX.update(ctx)
    gamedata.init(ctx["data_dir"])
    konames.init(ctx["data_dir"])
    if sys.platform == "win32":
        threading.Thread(target=_clip_loop, daemon=True).start()


def _engine():
    e = CTX["engine"]()
    if e is None:
        raise RuntimeError("계산 엔진이 아직 준비되지 않았습니다.")
    return e


def _path(name):
    return os.path.join(CTX["data_dir"], name)


def _load(name, default):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(name, data):
    with open(_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def league():
    return CTX["load_config"]().get("league") or gamedata.default_league()


# ----------------------------------------------------------------------------------------------
# 1. Item check: Ctrl+C on an item in game -> is it an upgrade for the loaded build?
def _clip_text():
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = ctypes.c_void_p
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not u.OpenClipboard(None):
        return None
    try:
        h = u.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return None
        p = k.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def _clip_loop():
    u = ctypes.windll.user32
    last = u.GetClipboardSequenceNumber()
    while True:
        time.sleep(0.3)
        try:
            n = u.GetClipboardSequenceNumber()
            if n == last:
                continue
            last = n
            if CTX["load_config"]().get("item_watch") is False:
                continue
            text = _clip_text()
            if text and len(text) < 6000 and gamedata.looks_like_item(text):
                r = evaluate(text, auto=True)
                # price window: every copied item except currency and gear being registered
                if r.get("kind") not in ("currency", "equip") and CTX["load_config"]().get("price_popup") is not False:
                    pricecheck.start(text, league())
        except Exception:
            pass


RES = [("FireResist", "화"), ("ColdResist", "냉"), ("LightningResist", "번"), ("ChaosResist", "카")]


def evaluate(text, auto=False):
    res = {"t": time.time(), "auto": auto, "kind": "gear", "verdict": "none"}
    try:
        with open(_path("item_last.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        tr = gamedata.item_to_en(text)
        res.update(ko=" ".join(str(tr.get("ko") or tr.get("name") or "").split()), unknown=tr.get("unknown") or [])
        if tr.get("currency"):
            p = gamedata.price_of(tr["currency"], league())
            res.update(kind="currency", price=p, name=tr["name"])
        else:
            r = _engine().call("compare_item", text=tr["text"])
            if auto and time.time() < GEAR["until"]:
                # registering worn gear: an empty slot first, otherwise the first slot it fits
                slots = r["results"]
                slot = next((x for x in slots if not x.get("current")), slots[0])
                _engine().call("equip_item", text=tr["text"], slot=slot["slot"])
                CTX["build_changed"]()
                GEAR["until"] = time.time() + 180
                res.update(kind="equip", slotKo=slot["slotKo"], name=r["item"], replaced=slot.get("current"))
                ITEMS.insert(0, res)
                del ITEMS[12:]
                return res
            base = r["base"]
            rows = []
            for x in r["results"]:
                d, new = x["delta"], x["new"]
                dps = d["dps"] / base["dps"] * 100 if base.get("dps") else 0
                ehp = d["TotalEHP"] / base["TotalEHP"] * 100 if base.get("TotalEHP") else 0
                # losing resistance only hurts while you end up under the 75% cap
                res_loss = sum(min(0, d[k]) for k, _ in RES[:3] if new[k] < 75)
                rows.append({"slot": x["slot"], "slotKo": x["slotKo"], "current": x.get("current"), "dpsPct": dps, "ehpPct": ehp,
                             "life": d["Life"], "es": d["EnergyShield"], "res": {s: d[k] for k, s in RES},
                             "score": dps + ehp * 0.7 + res_loss * 0.3})
            rows.sort(key=lambda x: -x["score"])
            best = rows[0]
            res.update(name=r["item"], rows=rows, best=best,
                       verdict="up" if best["score"] > 1.5 else ("down" if best["score"] < -1.5 else "side"))
    except Exception as ex:
        res.update(kind="error", error=str(ex), ko=res.get("ko") or text.strip().split("\n")[0][:40])
    ITEMS.insert(0, res)
    del ITEMS[12:]
    return res


def item_line(r):
    """One short Korean line for the overlay."""
    if not r:
        return None
    if r["kind"] == "error":
        return {"sev": "mut", "text": "아이템 확인 실패: " + r["error"]}
    if r["kind"] == "equip":
        return {"sev": "up", "text": f"✔ 내 장비로 등록 · {r['slotKo']}", "name": r.get("ko"),
                "sub": "장비 등록 모드 켜짐 (낀 장비에 Ctrl+C)"}
    if r["kind"] == "currency":
        p = r.get("price")
        if not p:
            return {"sev": "mut", "text": f"{r['ko']}: 시세 정보 없음"}
        return {"sev": "side", "text": f"{r['ko']}: 약 {p['exalted']:.2f} 엑잘 ({p['divine']:.3f} 디바인)"}
    rows = r.get("rows") or [r["best"]]
    worn = [x for x in rows if x.get("current")]
    if not worn:
        # nothing registered in that slot: any item "wins" against an empty slot, which says nothing
        return {"sev": "mut", "text": f"비교할 내 장비 없음 · {r['best']['slotKo']}", "name": r.get("ko"),
                "sub": "낀 장비가 도우미에 등록되지 않았습니다. 도우미 화면에서 '장비 등록 모드'를 켜고 "
                       "낀 장비마다 Ctrl+C 하면 그 장비와 비교합니다."}

    def verdict(x):
        return "up" if x["score"] > 1.5 else ("down" if x["score"] < -1.5 else "side")

    mark = {"up": "▲", "down": "▼", "side": "="}
    b = max(worn, key=lambda x: x["score"])
    v = verdict(b)
    head = {"up": "▲ 업그레이드", "down": "▼ 지금 장비가 더 좋음", "side": "= 비슷함"}[v]
    lines = []
    # every slot it fits (both rings, both weapon sets...), each against what is worn there
    for x in rows:
        if not x.get("current"):
            if len(rows) > 1:
                lines.append(f"{x['slotKo']}: 등록된 장비 없음")
            continue
        bits = [f"DPS {x['dpsPct']:+.1f}%", f"생존 {x['ehpPct']:+.1f}%"]
        if x["life"]:
            bits.append(f"생명력 {x['life']:+.0f}")
        bits += [f"{s} {n:+.0f}" for s, n in x["res"].items() if n]
        pre = f"{x['slotKo']} {mark[verdict(x)]} " if len(rows) > 1 else ""
        lines.append(pre + " · ".join(bits) + f"  (지금: {x['current']})")
    return {"sev": v, "text": f"{head} · {b['slotKo']}" + (" 자리에 끼면" if len(rows) > 1 else ""),
            "name": r.get("ko"), "sub": "\n".join(lines)}


# ----------------------------------------------------------------------------------------------
# 3. Trade search for the options that help a slot most
CATEGORY = {"Helmet": "armour.helmet", "Body Armour": "armour.chest", "Gloves": "armour.gloves", "Boots": "armour.boots",
            "Amulet": "accessory.amulet", "Ring 1": "accessory.ring", "Ring 2": "accessory.ring", "Belt": "accessory.belt"}


def trade_search(slot, n_dps=2, n_def=1):
    r = _engine().call("upgrade_lines", slot=slot, roll=0.5, nDps=n_dps, nDef=n_def)
    lines = [l for x in r["lines"] for l in x["lines"]]
    lg = league()
    url = gamedata.trade_url(lg, stat_lines=lines)
    cat = CATEGORY.get(slot)
    if cat:  # limit to the same kind of item
        import urllib.parse
        base, q = url.split("?q=")
        q = json.loads(urllib.parse.unquote(q))
        q["query"]["filters"] = {"type_filters": {"filters": {"category": {"option": cat}}}}
        url = base + "?q=" + urllib.parse.quote(json.dumps(q, separators=(",", ":")))
    return {"url": url, "league": lg, "slotKo": r["slotKo"], "item": r["item"],
            "lines": [{"ko": gamedata.stat_ko(l), "en": l, "why": x["why"], "gain": x["gain"]}
                      for x in r["lines"] for l in x["lines"]]}


# ----------------------------------------------------------------------------------------------
# 4. Crafting odds
def craft(slot, ilvl=None):
    r = _engine().call("craft_pool", slot=slot, ilvl=ilvl)
    for g in r["groups"]:
        g["ko"] = [gamedata.stat_ko(l) for l in g.get("lines") or []]
        tot = r["totals"][g["type"]]
        both = r["totals"]["Prefix"] + r["totals"]["Suffix"]
        g["pSide"] = g["weight"] / tot if tot and not g["have"] else 0     # only that side has room
        g["pAny"] = g["weight"] / both if both and not g["have"] else 0    # both sides have room
        g["pTop"] = (g.get("topWeight") or 0) / g["weight"] if g["weight"] else 0
    try:
        ex = gamedata.price_of("exalted", league())
        r["exaltDivine"] = ex["divine"] if ex else None
    except Exception:
        r["exaltDivine"] = None
    return r


# ----------------------------------------------------------------------------------------------
# 6. Build score (0-10) from the engine's health check
def diagnose():
    issues = _engine().call("health_check")
    cost = {"high": 2.5, "mid": 1.2, "low": 0.5}
    score = max(0.0, 10 - sum(cost.get(i["sev"], 0) for i in issues))
    return {"score": round(score, 1), "issues": issues}


# ----------------------------------------------------------------------------------------------
# 11. Danger warnings for the zone you are in
def warnings():
    z = CTX["zone"].get("current")
    if not z:
        return []
    try:
        d = CTX["char_stats"]()
    except Exception:
        d = None
    s = dict((d or {}).get("stats") or {})
    name = CTX["char"].get("name") or ""
    actual = _load("char_actual.json", {}).get(name) or {}
    lvl = CTX["char"].get("level")
    if not lvl or actual.get("logLevel") == lvl:   # panel values read at an older level are stale
        s.update({k: v for k, v in actual.items() if isinstance(v, (int, float))})
    if not s:
        return []
    info = CTX["area_info"](z["id"])
    if info.get("isTown") or info.get("isHideout"):
        return []
    zl = z.get("level") or 1
    out = []
    low = [(ko, s[k]) for k, ko in RES[:3] if k in s and ((zl >= 10 and s[k] < 0) or (zl >= 20 and s[k] < 30) or (zl >= 45 and s[k] < 60))]
    for ko, v in low:
        out.append({"sev": "high" if v < 0 or (zl >= 45 and v < 30) else "mid", "msg": f"{ko} 저항 {v:.0f}%"})
    pool = (s.get("Life") or 0) + (s.get("EnergyShield") or 0)
    target = 2500 if zl >= 65 else zl * 22
    if pool and pool < target and not (lvl and zl - lvl > 8):   # level from the log is clearly out of date
        out.append({"sev": "high" if pool < target * 0.7 else "mid",
                    "msg": f"생명력+보호막 {pool:.0f} (지역 레벨 {zl} 권장 {target:.0f}+)"})
    if zl >= 60 and s.get("ChaosResist", 0) < -20:
        out.append({"sev": "low", "msg": f"카 저항 {s['ChaosResist']:.0f}%"})
    if out and info.get("bosses"):
        out.insert(0, {"sev": "high", "msg": "보스 지역: " + ", ".join(info["bosses"][:2])})
    return out


# ----------------------------------------------------------------------------------------------
# 8. Play timer with per-act splits (counts only while the helper is running; breaks over 30 min are skipped)
GAP = 1800


def on_zone(area_id, live):
    if not live:
        return
    RUN["buf"].append((time.time(), area_id))


def _flush_run():
    name = CTX["char"].get("name")
    if not name or not RUN["buf"]:
        return
    runs = _load("runs.json", {})
    r = runs.setdefault(name, {"play": 0, "last": None, "acts": {}})
    for t, area in RUN["buf"]:
        if r["last"] and 0 < t - r["last"] <= GAP:
            r["play"] += t - r["last"]
        r["last"] = t
        info = CTX["area_info"](area)
        if not info.get("known"):
            continue
        act = "맵" if info.get("isMap") else (str(info["act"]) if info.get("act") else None)
        if act and act not in r["acts"] and not info.get("isHideout"):
            r["acts"][act] = r["play"]
    RUN["buf"] = []
    _save("runs.json", runs)


def timer():
    _flush_run()
    name = CTX["char"].get("name")
    runs = _load("runs.json", {})
    r = runs.get(name)
    if not r:
        return None
    now = time.time()
    play = r["play"] + (now - r["last"] if r["last"] and now - r["last"] <= GAP else 0)
    order = sorted(r["acts"].items(), key=lambda kv: kv[1])
    splits = []
    for i, (act, at) in enumerate(order):
        end = order[i + 1][1] if i + 1 < len(order) else None
        dur = (end if end is not None else play) - at
        best = None
        for other, o in runs.items():
            oo = sorted(o.get("acts", {}).items(), key=lambda kv: kv[1])
            for j, (a2, at2) in enumerate(oo[:-1]):
                if a2 == act:
                    v = oo[j + 1][1] - at2
                    best = v if best is None else min(best, v)
        splits.append({"act": act, "dur": dur, "done": end is not None, "best": best})
    return {"char": name, "play": play, "splits": splits, "running": bool(r["last"] and now - r["last"] <= GAP)}


def timer_reset():
    name = CTX["char"].get("name")
    runs = _load("runs.json", {})
    if name in runs:
        del runs[name]
        _save("runs.json", runs)


def hms(sec):
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def starter(req):
    """Start without a PoB build: an empty build of your class; level follows the game log."""
    cls = req.get("className") or CLASS_EN.get(CTX["char"].get("cls") or "") or "Ranger"
    s = _engine().call("start_fresh", className=cls, level=CTX["char"].get("level") or req.get("level") or 1)
    cfg = CTX["load_config"]()
    cfg["follow_level"] = True
    CTX["save_config"](cfg)
    CTX["build_changed"]()
    GEAR["until"] = time.time() + 180
    return s


def starter_state():
    cfg = CTX["load_config"]()
    e = CTX["engine"]()
    classes = []
    if e is not None:
        try:
            classes = [{"en": c, "ko": CLASS_KO.get(c, c)} for c in e.call("class_list")]
        except Exception:
            pass
    name = CTX["char"].get("name") or ""
    logged = _load("passives_log.json", {}).get(name, [])
    used = None
    if e is not None:
        try:
            used = e.call("summary").get("pointsUsed")
        except Exception:
            pass
    return {"gear": max(0, int(GEAR["until"] - time.time())), "follow": bool(cfg.get("follow_level")),
            "passives": {"logged": len(logged), "last": [p["node"] for p in logged[-5:]], "inBuild": used},
            "char": CTX["char"], "classGuess": CLASS_EN.get(CTX["char"].get("cls") or ""), "classes": classes,
            "version": CTX["build_version"]()}


PASSIVES = []   # allocations seen in the log before the character name is known
PASS_SEQ = [0]  # goes up whenever the log shows a newly taken passive (makes the guide recompute)


def on_passive(d):
    PASSIVES.append(d)


def on_points(d):
    """Quest passive points from the log, kept per character (keyed by the log line's tick, so no doubles)."""
    who = d.get("who") or CTX["char"].get("name")
    if not who:
        return
    allq = _load("quest_points.json", {})
    mine = allq.setdefault(who, {})
    if d["key"] not in mine:
        mine[d["key"]] = d["n"]
        _save("quest_points.json", allq)
        PASS_SEQ[0] += 1


def quest_points():
    """Quest passive points the log shows for this character, or None when it shows none."""
    mine = _load("quest_points.json", {}).get(CTX["char"].get("name") or "")
    return sum(mine.values()) if mine else None


def _flush_passives():
    name = CTX["char"].get("name")
    if not name or not PASSIVES:
        return
    allp = _load("passives_log.json", {})
    mine = allp.setdefault(name, [])
    allr = _load("passives_removed.json", {})
    gone = allr.setdefault(name, [])        # refunded in game: taken out of the helper's tree as well
    seen = {p["id"] for p in mine}
    for p in PASSIVES:                      # in log order: a node can be taken, refunded and taken again
        if p.get("remove"):
            if p["id"] in seen:
                seen.discard(p["id"])
                mine[:] = [x for x in mine if x["id"] != p["id"]]
                PASS_SEQ[0] += 1
            if p["id"] not in gone:
                gone.append(p["id"])
        elif p["id"] not in seen:
            seen.add(p["id"])
            mine.append({"id": p["id"], "node": p["node"], "t": int(time.time())})
            if p["id"] in gone:
                gone.remove(p["id"])
            PASS_SEQ[0] += 1
    del PASSIVES[:]
    _save("passives_log.json", allp)
    _save("passives_removed.json", allr)


def _build_file(name):
    d = _path("builds")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, re.sub(r"[^\w가-힣-]", "_", name) + ".txt")


def save_char_build():
    """Auto-record mode: every change is stored under the character's name."""
    name = CTX["char"].get("name")
    e = CTX["engine"]()
    if name and e is not None and CTX["load_config"]().get("follow_level"):
        try:
            with open(_build_file(name), "w", encoding="utf-8") as f:
                f.write(e.call("export")["code"])
        except Exception:
            pass


def _follow_level():
    """Auto-record mode: the build follows what the game log shows (character, class, level)."""
    _flush_passives()
    cfg = CTX["load_config"]()
    if not cfg.get("follow_level"):
        return
    e = CTX["engine"]()
    ch = CTX["char"]
    if e is None or not ch.get("name"):
        return
    name, lvl, cls = ch["name"], ch.get("level"), CLASS_EN.get(ch.get("cls") or "")
    if cfg.get("starter_char") != name:           # first time this character shows up in the log
        f = _build_file(name)
        if os.path.exists(f):                     # a character recorded before: bring its build back
            e.call("load", code=open(f, encoding="utf-8").read())
        elif cfg.get("starter_char") and (lvl or 99) <= 2:   # a newly made character: start empty
            e.call("start_fresh", className=cls or "Ranger", level=lvl or 1)
        if (lvl or 99) <= 5 and cls:
            try:
                _starter_for_new_char(e, name, cls)
            except Exception:
                pass
        cfg["starter_char"] = name
        CTX["save_config"](cfg)
        RUN["lvl"] = None
        CTX["build_changed"]()
    if RUN.get("lvl") == (lvl, cls):
        return
    RUN["lvl"] = (lvl, cls)
    s = e.call("summary")
    changed = False
    if cls and s.get("className") != cls and not s.get("pointsUsed"):
        e.call("set_class", className=cls)
        changed = True
    if lvl and s.get("level") != lvl:
        e.call("set_level", level=lvl)
        changed = True
    if changed:
        CTX["build_changed"]()


# ----------------------------------------------------------------------------------------------
# Free guide (engine only, no AI): next passive after a level-up, best quest reward option
GUIDE = {"key": None, "busy": False, "passive": None, "rewards": {}}


def _ko_stats(lines):
    return [gamedata.stat_ko(l) for l in lines or []]


# ----------------------------------------------------------------------------------------------
# Build maker: the helper designs the build itself (skill, supports, passive tree and its order).
PLAN = {"busy": False, "error": None, "since": 0, "cache": {}}
CLASS_WEAPON = {"Ranger": ("attack", "Bow"), "Huntress": ("attack", "Spear"), "Mercenary": ("attack", "Crossbow"),
                "Monk": ("attack", "Quarterstaff"), "Warrior": ("attack", "Two Hand Mace"), "Druid": ("attack", "Talisman"),
                "Sorceress": ("spell", "none"), "Witch": ("spell", "none")}
STYLES = [("attack", "Bow", "활"), ("attack", "Crossbow", "쇠뇌"), ("attack", "Spear", "창"), ("attack", "Quarterstaff", "육척봉"),
          ("attack", "Two Hand Mace", "양손 철퇴"), ("attack", "One Hand Mace", "한손 철퇴"), ("attack", "Talisman", "부적(변신)"),
          ("spell", "none", "주문"), ("minion", "none", "소환수")]


def _plan_name():
    return CTX["char"].get("name") or "_"


def _plan_file(name):
    d = _path("plans")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, re.sub(r"[^\w가-힣-]", "_", name) + ".json")


def plan_get():
    name = _plan_name()
    if name not in PLAN["cache"]:
        try:
            with open(_plan_file(name), encoding="utf-8") as f:
                PLAN["cache"][name] = json.load(f)
        except Exception:
            PLAN["cache"][name] = None
    return PLAN["cache"][name]


def _skill_ko(en):
    """Korean gem name: the trade site's table, else poe2db's (newest 1.0 gems), else the English name."""
    return gamedata.name_ko(en) or konames.get(en) or en


def _node_ko(name, ntype, ko_lines):
    """Korean name of a passive: notables and keystones by name (poe2db); small nodes by what they give."""
    if ntype in ("Notable", "Keystone"):
        return konames.get(name) or name
    if name in ATTR_NAMES or name == "Attribute" or not ko_lines:
        return (ko_lines or [name])[0]
    return ko_lines[0] if len(ko_lines) == 1 else " · ".join(ko_lines[:2])


def _plan_work(req, name):
    try:
        e = _engine()
        cls = e.call("summary").get("className")
        want = req.get("className") or CLASS_EN.get(CTX["char"].get("cls") or "")
        if want and want != cls:
            e.call("set_class", className=want)
        kind, weapon = req.get("kind"), req.get("weapon")
        if not kind:
            kind, weapon = CLASS_WEAPON.get(want or cls, ("attack", "Bow"))
        r = e.call("make_build", kind=kind, weapon=weapon or "none", skill=req.get("skill") or None,
                   goal=req.get("goal") or "balanced", level=int(req.get("level") or 90), respec=bool(req.get("respec")))
        r.pop("summary", None)
        r["made"] = time.time()
        r["skillKo"] = _skill_ko(r["skill"])
        for x in r["supports"] + r["candidates"] + r["leveling"]:
            x["ko"] = _skill_ko(x["name"])
        for st in r["steps"]:
            for n in st["nodes"]:
                n["ko"] = _ko_stats(n.pop("stats", None))
        with open(_plan_file(name), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False)
        PLAN["cache"][name] = r
        PLAN["error"] = None
        CTX["build_changed"]()
    except Exception as ex:
        PLAN["error"] = str(ex)
    finally:
        PLAN["busy"] = False


def plan_make(req):
    if PLAN["busy"]:
        return plan_status()
    _engine()
    PLAN.update(busy=True, error=None, since=time.time())
    threading.Thread(target=_plan_work, args=(req, _plan_name()), daemon=True).start()
    return plan_status()


def plan_clear():
    name = _plan_name()
    PLAN["cache"][name] = None
    try:
        os.remove(_plan_file(name))
    except OSError:
        pass
    GUIDE["key"] = None
    cfg = CTX["load_config"]()
    if cfg.pop("starter_pick", None):
        CTX["save_config"](cfg)


def plan_status():
    out = {"busy": PLAN["busy"], "error": PLAN["error"], "seconds": int(time.time() - PLAN["since"]) if PLAN["busy"] else 0,
           "styles": [{"kind": k, "weapon": w, "ko": ko} for k, w, ko in STYLES],
           "classGuess": CLASS_EN.get(CTX["char"].get("cls") or ""), "char": CTX["char"].get("name"), "plan": None}
    cg = CLASS_WEAPON.get(out["classGuess"] or "")
    out["styleGuess"] = {"kind": cg[0], "weapon": cg[1]} if cg else None
    p = None if PLAN["busy"] else plan_get()
    if p:
        alloc, st = set(), {}
        e = CTX["engine"]()
        if e is not None:
            try:
                st = e.call("plan_state", ids=p["final"])
                alloc = set(st["alloc"])
            except Exception:
                pass
        steps = []
        for s_ in p["steps"]:
            done = all(n["id"] in alloc for n in s_["nodes"])
            steps.append({"n": s_["n"], "name": s_["name"], "type": s_["type"], "level": s_["level"], "points": s_["points"],
                          "cost": len(s_["nodes"]), "done": done, "ko": (s_["nodes"][0]["ko"] if s_["nodes"] else [])})
        out["plan"] = {k: p.get(k) for k in ("className", "level", "goal", "kind", "weapon", "weaponBase", "skill", "skillKo",
                                             "skillTags", "skillUnlock", "supports", "candidates", "leveling", "stats",
                                             "deficits", "points", "detourNote", "made",
                                             "starter", "ascendancy", "groups", "ascNodes", "calc")}
        out["plan"]["steps"] = steps
        out["plan"]["taken"] = len(alloc)
        out["plan"]["total"] = len(p["final"])
        out["plan"]["charLevel"] = st.get("level")
    return out


# ----------------------------------------------------------------------------------------------
# Recommended starter builds per class (starter_builds.json + starters/<id>.txt PoB codes).
# Picking one turns its skill, supports and passive tree into the plan the guide follows.
APP_DIR = os.path.dirname(os.path.abspath(__file__))
STARTER_JSON = os.path.join(APP_DIR, "starter_builds.json")
STARTER_DIR = os.path.join(APP_DIR, "starters")
STARTERS = {"mtime": None, "data": None}


def _starters():
    try:
        m = os.path.getmtime(STARTER_JSON)
    except OSError:
        return {"builds": [], "classes": []}
    if STARTERS["mtime"] != m:
        with open(STARTER_JSON, encoding="utf-8") as f:
            STARTERS["data"], STARTERS["mtime"] = json.load(f), m
    return STARTERS["data"]


def _starter(bid):
    for b in _starters().get("builds", []):
        if b["id"] == bid:
            return b
    raise RuntimeError("추천 빌드를 찾지 못했습니다: " + str(bid))


def _starter_code(b):
    """The build's PoB code: the copy shipped with the helper, else from its link (kept for next time)."""
    p = os.path.join(STARTER_DIR, b["id"] + ".txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    if not b.get("pob"):
        raise RuntimeError("이 빌드는 PoB 코드가 없어 불러올 수 없습니다. 가이드 링크를 참고해 주세요.")
    code = CTX["fetch_code"](b["pob"])
    os.makedirs(STARTER_DIR, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(code)
    return code


_STAGE_KO = [(r"(?i)\bacts?\s*(\d)\s*(?:-|to|&|\+|/|and)\s*(?:act\s*)?(\d)", r"\1~\2막"), (r"(?i)\bacts?\s*(\d)\+?", r"\1막"),
             (r"(?i)\b(?:lvl|level|lv)\.?\s*", "레벨 "), (r"(?i)early (?:endgame|maps|mapping|waystones)", "초반 엔드게임"),
             (r"(?i)campaign end", "캠페인 끝"), (r"(?i)\bendgame\b", "엔드게임"), (r"(?i)\bmaps\b", "지도"),
             (r"(?i)\binterludes?\b", "막간"), (r"(?i)\bbeyond\b", "이후"), (r"(?i)\bleveling\b", "레벨업"), (r"(?i)\bdefault\b", "기본")]


def _stage_ko(s):
    for pat, rep in _STAGE_KO:
        s = re.sub(pat, rep, s)
    return re.sub(r"\s+", " ", s).strip()


def starter_builds():
    d = _starters()
    e = CTX["engine"]()
    have = set()
    if e is not None:
        try:
            have = set(e.call("class_list"))
        except Exception:
            pass
    cfg = CTX["load_config"]()
    plan = plan_get() or {}
    builds = []
    for b in d.get("builds", []):
        x = {k: v for k, v in b.items()}
        x["loadable"] = os.path.exists(os.path.join(STARTER_DIR, b["id"] + ".txt")) or bool(b.get("pob"))
        x["classOk"] = not have or b["cls"] in have
        x["clsKo"] = CLASS_KO.get(b["cls"], b["cls"])
        x["skillKo"] = _skill_ko(b.get("skill") or "")
        x["leveling"] = [{"lv": l.get("lv"), "text": l.get("text") or "%s: %s" % (
            _stage_ko(l.get("stage") or ""), " + ".join(_skill_ko(s) for s in l.get("skills") or []))} for l in b.get("leveling") or []]
        builds.append(x)
    classes = [{"en": c, "ko": CLASS_KO.get(c, c), "count": sum(1 for b in builds if b["cls"] == c)} for c in d.get("classes", [])]
    return {"updated": d.get("updated"), "patch": d.get("patch"), "note": d.get("note"), "classes": classes, "builds": builds,
            "classGuess": CLASS_EN.get(CTX["char"].get("cls") or ""), "picked": (plan.get("starter") or {}).get("id") or cfg.get("starter_pick"),
            "busy": PLAN["busy"], "error": PLAN["error"]}


def _starter_plan(e, b):
    """Plan for a starter build: the saved one (made when the list was put together), else worked out now."""
    p = os.path.join(STARTER_DIR, b["id"] + ".plan.json")
    r = None
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                r = json.load(f)
        except Exception:
            r = None
    if r is None:
        r = e.call("plan_from_build", code=_starter_code(b))
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False)
        except OSError:
            pass
    r = json.loads(json.dumps(r))
    r["made"] = time.time()
    r["kind"] = b.get("kind") or "attack"
    r["skillKo"] = _skill_ko(r.get("skill") or "")
    known = {g["name"]: g for g in _skill_gems()}
    r["leveling"] = [{"name": l["name"], "unlock": l.get("lv") or (known.get(l["name"]) or {}).get("unlock") or 1}
                     for l in b.get("levelingSkills") or [] if l.get("name") in known]
    for x in r["supports"] + r["leveling"]:
        x["ko"] = _skill_ko(x["name"])
    for g in r.get("groups") or []:
        g["skillsKo"] = [_skill_ko(n) for n in g.get("skills") or []]
        for s_ in g.get("supports") or []:
            s_["ko"] = _skill_ko(s_["name"])
    for st in r["steps"]:
        for n in st["nodes"]:
            if "stats" in n:
                n["ko"] = _ko_stats(n.pop("stats", None))
    for n in r.get("ascNodes") or []:
        if "stats" in n:
            n["ko"] = _ko_stats(n.pop("stats", None))
    r["starter"] = {"id": b["id"], "name": b["name"], "url": (b.get("sources") or [{}])[0].get("url"), "by": b.get("by")}
    return r


def _starter_work(b, name, fresh):
    try:
        e = _engine()
        r = _starter_plan(e, b)
        if fresh:
            s = e.call("summary")
            if s.get("pointsUsed"):      # keep what was there, in case the pick was a mistake
                bk = os.path.join(_path("builds"), "_backup_%s_%s.txt" % (re.sub(r"[^\w가-힣-]", "_", name), time.strftime("%Y%m%d_%H%M%S")))
                os.makedirs(os.path.dirname(bk), exist_ok=True)
                with open(bk, "w", encoding="utf-8") as f:
                    f.write(e.call("export")["code"])
            lvl = CTX["char"].get("level") if CLASS_EN.get(CTX["char"].get("cls") or "") == b["cls"] else 1
            e.call("start_fresh", className=b["cls"], level=lvl or 1)
        cfg = CTX["load_config"]()
        cfg["follow_level"] = True
        cfg["starter_pick"] = b["id"]
        CTX["save_config"](cfg)
        with open(_plan_file(name), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False)
        PLAN["cache"][name] = r
        PLAN["error"] = None
        GUIDE["key"] = None
        CTX["build_changed"]()
    except Exception as ex:
        PLAN["error"] = str(ex)
    finally:
        PLAN["busy"] = False


def starter_pick(req):
    """'Start with this build': its plan becomes the guide; the helper's character starts empty in that class."""
    if PLAN["busy"]:
        return {"busy": True}
    b = _starter(req.get("id"))
    e = _engine()
    s = e.call("summary")
    # the character being recorded from the game stays; anything else (another class, a build that was
    # loaded to look at) makes way for an empty character of the build's class
    same = s.get("className") == b["cls"] and bool(CTX["load_config"]().get("follow_level"))
    if not same and (s.get("pointsUsed") or 0) > 0 and not req.get("confirm"):
        return {"needConfirm": True, "current": CLASS_KO.get(s.get("className"), s.get("className")),
                "points": s.get("pointsUsed"), "target": CLASS_KO.get(b["cls"], b["cls"])}
    PLAN.update(busy=True, error=None, since=time.time())
    threading.Thread(target=_starter_work, args=(b, _plan_name(), not same), daemon=True).start()
    return {"busy": True}


def starter_view(req):
    """PoB code of a starter build, to look at the finished build itself."""
    return {"code": _starter_code(_starter(req.get("id")))}


def _starter_for_new_char(e, name, cls):
    """A character made after picking a starter build of its class: the plan moves over to it."""
    bid = CTX["load_config"]().get("starter_pick")
    if not bid or os.path.exists(_plan_file(name)):
        return
    try:
        b = _starter(bid)
    except Exception:
        return
    if b["cls"] != cls:
        return
    r = _starter_plan(e, b)
    with open(_plan_file(name), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False)
    PLAN["cache"][name] = r
    GUIDE["key"] = None


ARROWS = "→↘↓↙←↖↑↗"      # tree y grows downwards, like the screen
ATTR_NAMES = {"Strength", "Dexterity", "Intelligence"}


def _where(e, node_id):
    """Which taken node the next one hangs off, and in which direction: '투사체 피해에서 ↘'.
    Same-named nodes (attributes, Projectile Damage...) sit all over the tree, so the name alone is not enough."""
    try:
        w = e.call("node_where", id=node_id)
    except Exception:
        return ""
    fr = w.get("from") or []
    if not fr:
        return ""
    import math
    f = fr[0]
    taken = _load("passives_log.json", {}).get(CTX["char"].get("name") or "", [])
    # prefer the node taken last: "방금 찍은 …" points at one spot even when the name repeats on the tree
    fr.sort(key=lambda x: -next((i for i, t in enumerate(taken) if t["id"] == x.get("sid")), -1))
    f = fr[0]
    ko_names = {x["id"]: x["node"] for x in taken}
    name = "시작 지점" if f.get("start") else (ko_names.get(f.get("sid")) or f.get("name") or "")
    order = next((i + 1 for i, t in enumerate(taken) if t["id"] == f.get("sid")), None)
    if taken and order == len(taken):
        name = "방금 찍은 " + name
    elif order:
        # a branch off an earlier pick: name it by when it was taken (the same count as "N번째")
        name = f"{order}번째에 찍은 {name}"
    ang = math.degrees(math.atan2(f["dy"], f["dx"])) % 360
    return f"{name}에서 {ARROWS[int((ang + 22.5) // 45) % 8]}"


def _plan_guide(e, p):
    """Next passive of the plan, in the same shape guide_passive returns."""
    try:
        done = {k: True for k in (CTX["done"]() or {})}
    except Exception:
        done = {}
    st = e.call("plan_state", ids=p["final"], done=done or {"-": True}, questPoints=quest_points())
    alloc = set(st["alloc"])
    lv, quest = st["level"] or 1, st.get("quest") or 0
    by_level = st["used"] - quest          # points spent that came from levels (quest points are spent first here)
    # which passive point this is, counted over the whole character (levels and quests together)
    label = f"{st['used'] + 1}번째"
    res = {"unspent": st["unspent"], "used": st["used"], "level": st["level"], "plan": True, "label": label,
           "progress": f"{len(alloc)}/{len(p['final'])}"}
    for s_ in p["steps"]:
        left = [n for n in s_["nodes"] if n["id"] not in alloc]
        if left:
            tgt, nxt = s_["nodes"][0], left[-1]        # path runs from the target back towards the tree
            res["target"] = {"id": tgt["id"], "name": tgt["name"], "ko": tgt["ko"], "cost": len(left), "dps": 0, "ehp": 0}
            res["next"] = {"id": nxt["id"], "name": nxt["name"], "ko": nxt["ko"], "where": _where(e, nxt["id"])}
            # names the player sees in Korean; attribute nodes say exactly which attribute (or that any will do)
            for k, n in (("target", tgt), ("next", nxt)):
                if n["name"] == "Attribute" or n["name"] in ATTR_NAMES:
                    short, why = _attr_advice(p, n["id"], s_["level"], s_["name"])
                    res[k]["name"], res[k]["ko"] = short, [why]
                else:
                    res[k]["name"] = _node_ko(n["name"], n.get("type"), n.get("ko"))
            konames.want([n["name"] for n in s_["nodes"] if n.get("type") in ("Notable", "Keystone")])
            break
    lv = st["level"] or 1
    now = [l for l in p.get("leveling") or [] if l["unlock"] <= lv]
    if p.get("skillUnlock", 0) <= lv:
        res["skill"], res["skillEn"] = _skill_ko(p["skill"]), p["skill"]
    elif now:
        res["skill"], res["skillEn"] = now[-1]["ko"], now[-1]["name"]
        res["skillNext"] = f"Lv{p['skillUnlock']}부터 {p['skillKo']}"
    return res


def _guide_work(key, reward_ids):
    try:
        e = _engine()
        # passives taken in the game (from its log) go into the helper's tree, so the points left are right
        try:
            ids = [x["id"] for x in _load("passives_log.json", {}).get(CTX["char"].get("name") or "", [])]
            drop = _load("passives_removed.json", {}).get(CTX["char"].get("name") or "", [])
            r = e.call("sync_passives", ids=ids, drop=drop) if (ids or drop) else {}
            if r.get("added") or r.get("removed"):
                CTX["build_changed"]()
        except Exception:
            pass
        plan = plan_get()
        if plan:
            p = _plan_guide(e, plan)
        else:
            p = e.call("guide_passive")
            for k in ("target", "next"):
                if p.get(k):
                    p[k]["ko"] = _ko_stats(p[k].get("stats"))
        GUIDE["passive"] = p
        # support gems for the skill to use now, from the tiers the character can have at this level
        if p and p.get("skillEn"):
            lv = p.get("level") or CTX["char"].get("level") or 1
            gk = (p["skillEn"], lv)
            if GUIDE.get("gems_key") != gk:
                try:
                    g = e.call("skill_supports", name=p["skillEn"], level=lv, slots=4,
                               weapon=(plan or {}).get("weapon") or "none")
                    for x in g["supports"]:
                        x["ko"] = _skill_ko(x["name"])
                    GUIDE["gems"], GUIDE["gems_key"] = g, gk
                except Exception as ex:
                    GUIDE["gems"], GUIDE["gems_key"] = {"error": str(ex)}, gk
        try:
            _extra_work(e, plan, (p or {}).get("level") or CTX["char"].get("level") or 1)
        except Exception:
            pass
        rw = {}
        for rid in reward_ids:
            opts = e.call("reward_options", id=rid).get("options") or []
            if opts:
                best = max(opts, key=lambda o: o["dps"] + o["ehp"] * 0.6)
                if best["dps"] + best["ehp"] * 0.6 > 0.05:
                    rw[rid] = {"option": best["option"], "ko": __import__("ko").stat(best["option"]),
                               "dps": best["dps"], "ehp": best["ehp"]}
        GUIDE["rewards"] = rw
    except Exception:
        pass
    finally:
        GUIDE["busy"] = False


def guide():
    """Lines for the overlay's guide box; heavy engine work runs in the background when something changed."""
    if CTX["engine"]() is None or PLAN["busy"]:
        return []
    z = CTX["zone"].get("current")
    info = CTX["area_info"](z["id"]) if z else {}
    try:
        done = CTX["done"]()
    except Exception:
        done = {}
    pending = [r["id"] for r in info.get("rewards") or [] if r.get("options") and r.get("id") not in done]
    plan = plan_get()
    key = (CTX["build_version"](), CTX["char"].get("level"), tuple(pending), plan and plan.get("made"), _plan_name(),
           PASS_SEQ[0], len(done), tuple(extra_list()))
    if key != GUIDE["key"] and not GUIDE["busy"]:
        GUIDE["key"], GUIDE["busy"] = key, True
        threading.Thread(target=_guide_work, args=(key, pending), daemon=True).start()
    out = []
    p = GUIDE["passive"]
    if p and p.get("next") and (p.get("unspent", 0) > 0 or p.get("plan")):
        t, n = p["target"], p["next"]
        gain = " · ".join(x for x in (f"DPS {t['dps']:+.1f}%" if abs(t["dps"]) >= 0.05 else "",
                                      f"생존 {t['ehp']:+.1f}%" if abs(t["ehp"]) >= 0.05 else "") if x)
        line = f"패시브 {p['unspent']}점 남음 → {n['name']}" + (f"  (추천 빌드 {p['progress']})" if p.get("plan") else "")
        sub = " / ".join(n["ko"]) if n.get("ko") and n["ko"] != [n["name"]] else ""
        if t["id"] != n["id"]:
            sub += f"\n목표: {t['name']} ({t['cost']}점) " + " / ".join(t.get("ko") or [])
        if gain:
            sub += "\n" + gain
        out.append({"kind": "passive", "id": n["id"], "text": line, "sub": sub.strip(), "unspent": p["unspent"],
                    "label": p.get("label"), "ready": p.get("unspent", 0) > 0,
                    # attribute nodes: the stat the plan picks (민첩 +5) says more than "Strength"
                    "name": (n.get("ko") or [n["name"]])[0] if n["name"] in ATTR_NAMES else n["name"],
                    "ko": (n.get("ko") or [""])[0], "where": n.get("where") or ""})
    if p and p.get("skill"):
        sub = p.get("skillNext") or ""
        g = GUIDE.get("gems") or {}
        sup = g.get("supports") or []
        if sup and g.get("skill") == p.get("skillEn"):
            names = ", ".join(x["ko"] for x in sup)
            lines = [f"보조 젬: {names}"]
            if g.get("maxTier"):
                lines.append(f"(Lv{g['level']}에 쓸 수 있는 {g['maxTier']}단계까지, 효과 큰 순 · 단계 기준은 대략)")
            if sub:
                lines.append(sub)
            sub = "\n".join(lines)
        out.append({"kind": "skill", "text": "지금 쓸 스킬: " + p["skill"], "sub": sub})
    lv = (p or {}).get("level") or CTX["char"].get("level") or 1
    for n in extra_list():
        g = (GUIDE.get("extra") or {}).get((n, lv))
        if g is None:
            continue            # still being worked out
        sup = g.get("supports") or []
        if sup:
            sub = "보조 젬: " + ", ".join(x["ko"] for x in sup)
        elif g.get("error"):
            sub = "계산 실패: " + g["error"]
        else:
            sub = "피해를 늘리는 보조 젬을 찾지 못함 (피해 없는 스킬이거나 이 레벨에 쓸 젬 없음)"
        out.append({"kind": "skill2", "text": "같이 쓰는 스킬: " + _skill_ko(n), "sub": sub})
    for rid in pending:
        r = GUIDE["rewards"].get(rid)
        if r:
            gain = " · ".join(x for x in (f"DPS {r['dps']:+.1f}%" if abs(r["dps"]) >= 0.05 else "",
                                          f"생존 {r['ehp']:+.1f}%" if abs(r["ehp"]) >= 0.05 else "") if x)
            out.append({"kind": "reward", "text": "보상 선택 추천: " + r["ko"], "sub": gain})
    return out


# ----------------------------------------------------------------------------------------------
# Skills used next to the main one (picked by the player): support gems for each in the guide
SKILL_GEMS = {"list": None}


def _skill_gems():
    if SKILL_GEMS["list"] is None:
        gems = _engine().call("skill_gems")["gems"]
        for g in gems:
            g["ko"] = _skill_ko(g["name"])
        SKILL_GEMS["list"] = gems
    return SKILL_GEMS["list"]


def skill_find(q):
    q = q.strip().lower().replace(" ", "")
    if not q:
        return []
    hits = [g for g in _skill_gems() if q in g["ko"].lower().replace(" ", "") or q in g["name"].lower().replace(" ", "")]
    hits.sort(key=lambda g: (not g["ko"].replace(" ", "").startswith(q), g["unlock"], g["ko"]))
    return hits[:15]


def extra_list():
    return _load("extra_skills.json", {}).get(_plan_name(), [])


def extra_set(name, on):
    allx = _load("extra_skills.json", {})
    mine = allx.setdefault(_plan_name(), [])
    if on and name and name not in mine and any(g["name"] == name for g in _skill_gems()):
        mine.append(name)
    elif not on and name in mine:
        mine.remove(name)
    _save("extra_skills.json", allx)
    GUIDE["key"] = None          # the guide works the support gems out again
    return extra_state()


def extra_state():
    names = extra_list()
    info = {g["name"]: g for g in _skill_gems()}
    return {"char": _plan_name(), "skills": [{"name": n, "ko": _skill_ko(n), "unlock": (info.get(n) or {}).get("unlock")}
                                             for n in names]}


def _extra_work(e, plan, lv):
    """Support gems for each picked skill at this level (cached: same skill and level, same answer)."""
    cache = GUIDE.setdefault("extra", {})
    for n in extra_list():
        k = (n, lv)
        if k in cache:
            continue
        try:
            g = e.call("skill_supports", name=n, level=lv, slots=4, weapon=(plan or {}).get("weapon") or "none")
            for x in g["supports"]:
                x["ko"] = _skill_ko(x["name"])
            cache[k] = g
        except Exception as ex:
            cache[k] = {"error": str(ex)}


def guide_done(node_id):
    """The player took the suggested passive in game: put it into the helper's tree as well."""
    _engine().call("alloc_node", id=node_id)
    CTX["build_changed"]()
    GUIDE["passive"] = None


def live():
    """Extra lines for the overlay and the phone page."""
    out = {"warn": [], "item": None, "timer": None, "guide": [],
           "gear": int(max(0, GEAR["until"] - time.time()))}      # seconds left in gear registration mode
    try:
        out["guide"] = guide()
    except Exception:
        pass
    if PLAN["busy"]:
        out["guide"] = [{"kind": "info", "text": "빌드를 만드는 중입니다...", "sub": ""}]
        return out
    try:
        _follow_level()
    except Exception:
        pass
    try:
        import story
        z = CTX["zone"].get("current")
        if z:
            plan = plan_get()
            out["guide"] = story.guide(z["id"], CTX["zone"].get("prev"), plan.get("weapon") if plan else None) + out["guide"]
    except Exception:
        pass
    try:
        out["warn"] = warnings()
    except Exception:
        pass
    if ITEMS and time.time() - ITEMS[0]["t"] < 90:
        out["item"] = item_line(ITEMS[0])
        out["itemT"] = ITEMS[0]["t"]
    try:
        t = timer()
        if t:
            cur = t["splits"][-1] if t["splits"] else None
            out["timer"] = {"play": hms(t["play"]), "running": t["running"],
                            "act": (cur["act"] + ("" if cur["act"] == "맵" else "막") + " " + hms(cur["dur"])) if cur else None}
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------------------------------
# 9. Loot filter for the level you are at
WEAPON_CLASS = {"Bow": ["Bows", "Quivers"], "Crossbow": ["Crossbows"], "Quarterstaff": ["Quarterstaves"], "Wand": ["Wands", "Foci"],
                "Staff": ["Staves"], "Sceptre": ["Sceptres"], "One Handed Mace": ["One Hand Maces", "Shields"],
                "Two Handed Mace": ["Two Hand Maces"], "Spear": ["Spears", "Shields", "Bucklers"], "Focus": ["Foci"],
                "Shield": ["Shields"], "Quiver": ["Quivers"], "Buckler": ["Bucklers"]}
GEAR_CLASSES = ["Body Armours", "Helmets", "Gloves", "Boots", "Shields", "Bucklers", "Foci", "Quivers", "Bows", "Crossbows",
                "Quarterstaves", "Wands", "Staves", "Sceptres", "One Hand Maces", "Two Hand Maces", "Spears"]


def documents_dir():
    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
            return buf.value
    return os.path.expanduser("~/Documents")


def make_filter(level=None, strict=1, write=True):
    g = _engine().call("build_gear_types")
    level = int(level or CTX["char"].get("level") or g.get("level") or 1)
    mine = []
    for w in g.get("weapons") or []:
        for c in WEAPON_CLASS.get(w, []):
            if c not in mine:
                mine.append(c)
    q = lambda names: " ".join('"%s"' % n for n in names)
    L = [f"# PoE2 빌드 도우미가 만든 루트 필터 · 레벨 {level} 기준 · 강도 {strict}",
         "# 레벨이 오르면 도우미에서 다시 만들고, 게임 옵션 > 게임 > 아이템 필터에서 새로 고침 하세요.", ""]

    def block(show, comment, *conds, style=()):
        L.append("# " + comment)
        L.append("Show" if show else "Hide")
        L.extend("    " + c for c in conds + tuple(style))
        L.append("")
    block(True, "화폐", 'Class "Currency"', style=("SetFontSize 40", "SetBorderColor 255 215 0", "SetTextColor 255 230 150"))
    block(True, "고유 아이템", "Rarity Unique", style=("SetFontSize 45", "SetBorderColor 175 96 37", "PlayEffect Brown", "MinimapIcon 1 Brown Star"))
    block(True, "미가공 젬", 'BaseType "Uncut"', style=("SetFontSize 42", "SetBorderColor 30 200 200", "PlayEffect Cyan"))
    block(True, "룬 · 주얼 · 호신부 · 경로석", 'Class "Socketable" "Jewels" "Charms" "Waystones"', style=("SetFontSize 38", "SetBorderColor 120 200 120"))
    if mine:
        block(True, "내 빌드가 쓰는 무기류 (레벨에 맞는 것)", "Class " + q(mine), f"ItemLevel >= {max(1, level - 6)}",
              style=("SetFontSize 38", "SetBorderColor 0 200 255"))
    block(True, "희귀 장신구", 'Class "Rings" "Amulets" "Belts"', "Rarity Rare", style=("SetFontSize 40", "SetBorderColor 255 255 119"))
    block(True, "희귀 아이템", "Rarity Rare", style=("SetFontSize 36",))
    if level >= 8:
        block(True, "장신구 (일반·마법)" if level < 45 else "마법 장신구", 'Class "Rings" "Amulets" "Belts"',
              "Rarity Normal Magic" if level < 45 else "Rarity Magic", style=("SetFontSize 32",))
        if strict >= 1:
            block(False, "낮은 레벨의 일반·마법 장비", "Class " + q(GEAR_CLASSES), "Rarity Normal Magic", f"ItemLevel < {max(1, level - 4)}")
        if strict >= 2 or level >= 50:
            block(False, "일반·마법 장비 전부", "Class " + q(GEAR_CLASSES), "Rarity Normal Magic")
        if level >= 30:
            block(False, "낮은 등급 플라스크", 'Class "Flasks"', "Rarity Normal Magic", f"ItemLevel < {max(1, level - 10)}")
    text = "\n".join(L)
    res = {"level": level, "weapons": mine, "text": text, "path": None}
    if write:
        d = os.path.join(documents_dir(), "My Games", "Path of Exile 2")
        if not os.path.isdir(d):
            d = CTX["data_dir"]
            res["note"] = "PoE2 설정 폴더(문서\\My Games\\Path of Exile 2)를 찾지 못해 data 폴더에 저장했습니다. 이 파일을 게임 설정 폴더로 옮겨 주세요."
        res["path"] = os.path.join(d, "poe2helper.filter")
        with open(res["path"], "w", encoding="utf-8") as f:
            f.write(text)
    return res


# ----------------------------------------------------------------------------------------------
# HTTP glue: /api/x/<name>
def lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # no packet is sent; just picks the outgoing interface
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


# ----------------------------------------------------------------------------------------------
# Game-style guide page (/guide): the skill window and the passive tree as they should look at a level.
TREE = {}
GEMINFO = {}


def tree_layout(version=None):
    """Points and lines of the passive tree (cached: it never changes for a tree version)."""
    key = version or "latest"
    if key not in TREE:
        TREE[key] = _engine().call("tree_layout", version=version)
    return TREE[key]


def _gem_info(names):
    want = [n for n in names if n not in GEMINFO]
    if want:
        try:
            GEMINFO.update(_engine().call("gem_info", names=want)["gems"])
        except Exception:
            pass
    return {n: GEMINFO.get(n) or {"found": False} for n in names}


def _stages_file(plan):
    sid = (plan.get("starter") or {}).get("id")
    if not sid:
        return {}
    try:
        with open(os.path.join(STARTER_DIR, sid + ".stages.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


ATTR_KO = {"str": "힘", "dex": "민첩", "int": "지능"}
ATTR_EN = {"Strength": "str", "Dexterity": "dex", "Intelligence": "int"}


# The attributes each class lives on: the corner of the passive tree it starts in (the tree's start nodes are
# shared in these pairs). Its gems and gear ask for these.
CLASS_ATTR = {"Warrior": ("str",), "Marauder": ("str",), "Duelist": ("str", "dex"), "Mercenary": ("str", "dex"),
              "Ranger": ("dex",), "Huntress": ("dex",), "Shadow": ("dex", "int"), "Monk": ("dex", "int"),
              "Witch": ("int",), "Sorceress": ("int",), "Druid": ("str", "int"), "Templar": ("str", "int")}


def _attr_need(stages, level):
    """How much of each attribute the gems used at this level ask for: [str, dex, int] (PoB's gem weights)."""
    cur = None
    for s_ in stages or []:
        if s_["lv"] <= level:
            cur = s_
    tot = [0, 0, 0]
    if not cur:
        return tot
    names = [g["skill"] for g in cur["gems"]] + [x for g in cur["gems"] for x in g["supports"]]
    for i in _gem_info(names).values():
        for k, v in enumerate(i.get("req") or []):
            tot[k] += v or 0
    return tot


def _attr_advice(plan, node_id, level, step_name=None, sf=None):
    """Which attribute to take on an attribute node. Returns (short Korean name, one-line reason).
    The guide's own pick when it made one; else one of the class's attributes: the one the gems at this
    level ask for most (the class's first attribute when that does not decide it)."""
    sf = _stages_file(plan) if sf is None else sf
    want = (sf.get("attr") or {}).get(str(node_id))
    if want in ATTR_KO:
        return "%s +5" % ATTR_KO[want], "가이드 지정: %s +5" % ATTR_KO[want]
    cls = plan.get("className") or ""
    own = CLASS_ATTR.get(cls) or ("str", "dex", "int")
    need = _attr_need(sf.get("stages"), level)
    idx = {"str": 0, "dex": 1, "int": 2}
    pick = max(own, key=lambda a: (need[idx[a]], -own.index(a)))
    if not need[idx[pick]] and ATTR_EN.get(step_name or "") in own:
        pick = ATTR_EN[step_name]                      # the planner's own pick, when gems say nothing
    cls_ko = CLASS_KO.get(cls, cls)
    own_ko = "·".join(ATTR_KO[a] for a in own)
    if len(own) == 1:
        why = "%s는 %s을 쓰는 직업이라 %s +5" % (cls_ko, own_ko, ATTR_KO[pick])
    elif need[idx[pick]]:
        why = "%s는 %s을 쓰는데, 이 레벨 젬이 %s을 더 요구해서 %s +5" % (cls_ko, own_ko, ATTR_KO[pick], ATTR_KO[pick])
    else:
        why = "%s는 %s을 쓰는 직업이라 %s +5" % (cls_ko, own_ko, ATTR_KO[pick])
    return "%s +5" % ATTR_KO[pick], why + " (가이드는 정하지 않은 자리 · 젬·장비 요구치가 모자라면 그쪽 먼저)"


def _guide_stages(plan):
    """The guide's skill window per stage: from starters/<id>.stages.json, else the plan's own final setup."""
    st = _stages_file(plan).get("stages")
    if not st:
        st = [{"stage": "완성", "lv": 1, "final": True,
               "gems": [{"skill": (g.get("skills") or ["?"])[0], "supports": [s_["name"] for s_ in g.get("supports") or []]}
                        for g in plan.get("groups") or [] if g.get("skills")]}]
    names = sorted({g["skill"] for s_ in st for g in s_["gems"]} | {x for s_ in st for g in s_["gems"] for x in g["supports"]})
    info = _gem_info(names)
    konames.want([(info.get(n) or {}).get("name") or n for n in names
                  if not gamedata.name_ko((info.get(n) or {}).get("name") or n)])

    def gem(n):
        i = info.get(n) or {}
        proper = i.get("name") or n
        return {"name": proper, "ko": _skill_ko(proper), "color": i.get("color") or "w", "known": bool(i.get("found"))}
    items = sorted({it["name"] for s_ in st for it in (s_.get("equip") or {}).values()})
    konames.want([n for n in items if not gamedata.name_ko(n)])
    kind = plan.get("kind")
    if not kind and plan.get("starter"):
        try:
            kind = _starter(plan["starter"].get("id")).get("kind")
        except Exception:
            kind = None

    def want(slot, it):                 # by item class when there is advice for it, else by slot (set1 -> set, leftRing -> ring)
        ik = (it.get("kind") or "").replace("-", "")
        w = SLOT_WANT.get(ik) or SLOT_WANT.get(slot.rstrip("0123456789").replace("left", "").replace("right", "").lower()) or {}
        return w.get(kind or "attack") or w.get("*")
    out = []
    for s_ in st:
        main = s_.get("main")
        main = (info.get(main) or {}).get("name") or main
        eq = {slot: dict(it, ko=gamedata.name_ko(it["name"]) or konames.get(it["name"]) or it["name"], want=want(slot, it))
              for slot, it in (s_.get("equip") or {}).items()}
        out.append({"stage": _stage_ko(s_["stage"]), "stageEn": s_["stage"], "lv": s_["lv"], "final": s_.get("final", False),
                    "main": main, "equip": eq,
                    "gems": [dict(gem(g["skill"]), supports=[gem(x) for x in g["supports"]]) for g in s_["gems"]]})
    return out


# ---- the player's registered gear beside the guide's picks, with what each piece is missing
WORN_SLOT = {"Weapon 1": "set1", "Weapon 2": "offHand", "Helmet": "helmet", "Body Armour": "body", "Gloves": "gloves",
             "Boots": "boots", "Amulet": "amulet", "Ring 1": "leftRing", "Ring 2": "rightRing", "Belt": "belt",
             "Flask 1": "flask1", "Flask 2": "flask2"}
RES_KO = {"Fire": "화염", "Cold": "냉기", "Lightning": "번개", "Chaos": "카오스"}
DEF_SLOTS = ("helmet", "body", "gloves", "boots", "belt", "amulet", "leftRing", "rightRing")


def _item_stats(lines):
    """Numbers that matter for advice, read from an item's English mod lines."""
    s = {"life": 0, "mana": 0, "es": 0, "move": 0, "res": {}, "attr": 0, "skill": [], "dmg": 0, "def": 0}
    for l in lines:
        m = re.match(r"\+(\d+) to maximum (Life|Mana|Energy Shield)", l)
        if m:
            s[{"Life": "life", "Mana": "mana", "Energy Shield": "es"}[m.group(2)]] += int(m.group(1))
        m = re.search(r"(\d+)% increased Movement Speed", l)
        if m:
            s["move"] += int(m.group(1))
        m = re.match(r"\+(\d+)% to (.+?) Resistances?$", l)
        if m:
            v, what = int(m.group(1)), m.group(2)
            kinds = ["Fire", "Cold", "Lightning"] if "all Elemental" in what else [k for k in RES_KO if k in what]
            for k in kinds:
                s["res"][k] = s["res"].get(k, 0) + v
        if re.match(r"\+\d+ to (Strength|Dexterity|Intelligence|all Attributes)", l):
            s["attr"] += 1
        m = re.match(r"\+(\d+) to Level of all (.+?) Skills", l)
        if m:
            s["skill"].append(m.group(2))
        if re.search(r"increased (Physical |Spell |Elemental |Trap |Attack |Projectile )?Damage|^Adds \d+ to \d+|increased (Attack|Cast) Speed|Critical", l):
            s["dmg"] += 1
        if re.search(r"(to|increased) (Armour|Evasion Rating|Energy Shield)", l):
            s["def"] += 1
    return s


def _worn_view(kind):
    """{guide slot: the player's item there, translated, with 'good' and 'miss' comments} and overall notes."""
    e = _engine()
    try:
        items = e.call("worn_items")
    except Exception:
        return {}, []
    try:
        cs = (CTX["char_stats"]() or {}).get("stats") or {}
    except Exception:
        cs = {}
    lvl = CTX["char"].get("level") or cs.get("level") or 1
    low_res = [k for k in ("Fire", "Cold", "Lightning") if cs and cs.get(k + "Resist", 75) < 75]
    notes = []
    for k in low_res:
        notes.append("%s 저항 %d%% · 75%%까지 %d%% 부족" % (RES_KO[k], cs[k + "Resist"], 75 - cs[k + "Resist"]))
    out = {}
    for it in items:
        key = WORN_SLOT.get(it["slot"])
        if not key:
            continue
        st = _item_stats(it["lines"])
        good, miss = [], []
        if st["life"]:
            good.append("생명력 +%d" % st["life"])
        for k, v in st["res"].items():
            good.append("%s 저항 +%d%%" % (RES_KO[k], v))
        if st["move"]:
            good.append("이동 속도 %d%%" % st["move"])
        if st["skill"]:
            good.append("스킬 레벨 +")
        if it["rarity"] == "NORMAL":
            miss.append("일반(흰색) 아이템이라 옵션이 하나도 없어요")
        elif it["rarity"] == "MAGIC" and lvl >= 20:
            miss.append("마법(파란색) 아이템이라 옵션이 최대 2개예요. 희귀(노란색)로 바꾸면 좋아요")
        if key in DEF_SLOTS and not st["life"]:
            miss.append("최대 생명력이 없어요")
        if key == "boots":
            if not st["move"]:
                miss.append("이동 속도가 없어요 (장화에서 제일 중요한 옵션)")
            elif st["move"] < 20:
                miss.append("이동 속도가 낮은 편이에요 (%d%%)" % st["move"])
        if key in DEF_SLOTS and low_res and not any(k in st["res"] for k in low_res):
            miss.append("%s 저항이 부족한데 이 칸에 그 저항이 없어요" % "·".join(RES_KO[k] for k in low_res))
        if key == "set1":
            trap = (it.get("type") or "") == "TrapTool"
            if trap and not any("Trap" in x for x in st["skill"]):
                miss.append("덫 스킬 레벨 +1 옵션이 없어요 (덫 도구에서 제일 중요)")
            elif kind == "spell" and not trap and not st["skill"] and not st["dmg"]:
                miss.append("스킬 레벨·주문 피해 옵션이 없어요")
            elif kind in ("attack", None) and not trap and not st["dmg"]:
                miss.append("피해 옵션(물리 피해 %·추가 피해·공격 속도)이 없어요")
        if it.get("req") and lvl - it["req"] >= 15 and key not in ("flask1", "flask2"):
            miss.append("요구 레벨 %d 아이템이에요. 지금(Lv %d)에 비해 낮아서 바꿀 때가 됐어요" % (it["req"], lvl))
        title = it["title"] if it["title"] not in ("New Item", it["base"]) else None   # Korean copies keep no rare name
        out[key] = {"title": title, "base": it["base"], "baseKo": gamedata.name_ko(it["base"]) or it["base"],
                    "rarity": it["rarity"], "req": it.get("req"),
                    "lines": [gamedata.stat_ko(l) or l for l in it["lines"]], "good": good, "miss": miss}
    return out, notes


# What to look for on each slot when the guide names only the base item (general advice by build kind).
_RES = "원소 저항(불·냉기·번개 각각 75%가 최대)"
SLOT_WANT = {
    "set": {"attack": "물리 피해 % · 추가 물리 피해 · 공격 속도 · 치명타 확률 (무기는 피해가 제일 중요)",
            "spell": "스킬 젬 레벨 +1 · 주문 피해 % · 시전 속도 (스킬 레벨이 제일 중요)",
            "minion": "소환수 스킬 젬 레벨 +1 · 정신력(Spirit) · 소환수 피해 %",
            "*": "주력 스킬 피해를 올리는 옵션 (물리/원소 피해, 스킬 레벨)"},
    "mainhand": {"*": "주력 스킬 피해를 올리는 옵션 (무기 피해 또는 스킬 젬 레벨)"},
    "offhand": {"*": "방패: 방어도·막기 + 생명력 · 집중구/화살통: 스킬 피해 옵션"},
    "helmet": {"*": "최대 생명력 · " + _RES + " · 방어도/회피/에너지 보호막"},
    "body": {"*": "최대 생명력 · 방어도/회피/에너지 보호막 % · " + _RES},
    "gloves": {"attack": "최대 생명력 · " + _RES + " · 공격 속도 · 추가 물리 피해",
               "*": "최대 생명력 · " + _RES + " · 방어 옵션"},
    "boots": {"*": "이동 속도 (가장 중요, 30%면 좋음) · 최대 생명력 · " + _RES},
    "belt": {"*": "최대 생명력 · " + _RES + " · 플라스크 회복/충전"},
    "amulet": {"attack": "능력치(힘·민첩·지능) · 최대 생명력 · 명중 · 치명타",
               "spell": "능력치 · 최대 생명력 · 스킬 젬 레벨 +1(좋은 것) · 마나 재생",
               "*": "능력치(힘·민첩·지능) · 최대 생명력 · " + _RES},
    "ring": {"attack": "최대 생명력 · " + _RES + " · 추가 물리 피해 · 명중 · 능력치",
             "*": "최대 생명력 · " + _RES + " · 마나 · 능력치"},
    "traptool": {"*": "덫 스킬 젬 레벨 +1 · 덫 피해 % · 덫 투척 속도·재사용 대기시간 회복 (스킬 레벨이 제일 중요)"},
    "bow": {"*": "물리 피해 % · 추가 원소/물리 피해 · 공격 속도 · 치명타 · 활 스킬 젬 레벨 +1"},
    "crossbow": {"*": "물리 피해 % · 추가 피해 · 공격 속도 · 재장전 속도 · 석궁 스킬 젬 레벨 +1"},
    "quiver": {"*": "추가 피해 · 공격 속도 · 생명력 · 투사체 속도"},
    "shield": {"*": "막기 확률 · 방어도/회피 · 최대 생명력 · " + _RES},
    "buckler": {"*": "막기 확률 · 회피 · 최대 생명력 · " + _RES},
    "focus": {"*": "에너지 보호막 · 주문 피해 % · 시전 속도 · " + _RES},
    "flask": {"*": "생명력/마나 플라스크는 레벨에 맞게 더 큰 것으로 교체 · 회복 속도·충전 옵션"},
    "charm": {"*": "부적: 자주 당하는 상태 이상(동결·감전·출혈 등)을 막는 것 (액트 2 보상 이후 칸이 생김)"},
}


def guide_view(req):
    """Everything the /guide page draws: the stages of the skill window, the passive steps with their levels,
    what is already taken in the helper's tree, and the character's level now."""
    plan = plan_get()
    if not plan:
        return {"plan": None, "level": CTX["char"].get("level")}
    alloc = []
    try:
        try:
            done = {k: True for k in (CTX["done"]() or {})}
        except Exception:
            done = {}
        alloc = _engine().call("plan_state", ids=plan["final"], done=done or {"-": True}, questPoints=quest_points())["alloc"]
    except Exception:
        pass
    raw_steps = plan.get("steps") or []
    big = [n["name"] for s_ in raw_steps for n in s_["nodes"] if n.get("type") in ("Notable", "Keystone")]
    asc = plan.get("ascNodes") or []
    konames.want(big + [a["name"] for a in asc] + [plan.get("ascendancy") or ""])
    sf = _stages_file(plan)

    def node(n, s_):
        if n["name"] in ("Attribute",) or n["name"] in ATTR_NAMES:
            short, why = _attr_advice(plan, n["id"], s_["level"], s_["name"], sf)
            return {"id": n["id"], "name": n["name"], "ko": [why], "nameKo": short, "attr": True}
        return {"id": n["id"], "name": n["name"], "ko": n.get("ko") or [], "nameKo": _node_ko(n["name"], n.get("type"), n.get("ko"))}
    steps = [{"n": s_["n"], "level": s_["level"], "name": s_["name"], "type": s_["type"], "stage": _stage_ko(s_.get("stage") or ""),
              "nodes": [node(n, s_) for n in s_["nodes"]]}
             for s_ in raw_steps]
    st = plan.get("starter") or {}
    asc_name = plan.get("ascendancy")
    try:
        gear_note = _starter(st["id"]).get("gear") if st.get("id") else None
    except Exception:
        gear_note = None
    kind = plan.get("kind")
    if not kind and st.get("id"):
        try:
            kind = _starter(st["id"]).get("kind")
        except Exception:
            kind = None
    worn, worn_notes = _worn_view(kind)
    return {"plan": True, "gearNote": gear_note, "worn": worn, "wornNotes": worn_notes, "level": CTX["char"].get("level"), "char": CTX["char"].get("name"),
            "className": plan.get("className"), "classKo": CLASS_KO.get(plan.get("className"), plan.get("className")),
            "ascendancy": asc_name, "ascendancyKo": konames.get(asc_name) or asc_name, "treeVersion": plan.get("treeVersion"),
            "name": st.get("name") or _skill_ko(plan.get("skill") or ""), "by": st.get("by"), "url": st.get("url"),
            "skill": plan.get("skill"), "skillKo": _skill_ko(plan.get("skill") or ""), "calc": plan.get("calc", True),
            "stages": _guide_stages(plan), "steps": steps, "final": plan.get("final") or [], "alloc": alloc,
            "koPending": konames.pending(),
            "ascNodes": [{"name": a["name"], "nameKo": konames.get(a["name"]) or a["name"], "ko": a.get("ko") or []} for a in asc]}


def update_note():
    """What launcher.py installed at this start, shown once ('새 버전으로 업데이트했습니다')."""
    p = _path("update_note.json")
    try:
        with open(p, encoding="utf-8") as f:
            note = json.load(f)
        os.remove(p)
    except (OSError, ValueError):
        note = None
    try:
        with open(os.path.join(APP_DIR, "version.json"), encoding="utf-8") as f:
            ver = json.load(f).get("version")
    except (OSError, ValueError):
        ver = None
    return {"note": note, "version": ver}


def handle(name, req):
    """Returns the data for /api/x/<name>, or raises KeyError if there is no such feature."""
    if name == "live":
        return live()
    if name == "guide_done":
        guide_done(req["id"])
        return None
    if name == "plan_make":
        return plan_make(req)
    if name == "plan":
        return plan_status()
    if name == "plan_clear":
        plan_clear()
        return plan_status()
    if name == "starter_builds":
        return starter_builds()
    if name == "starter_pick":
        return starter_pick(req)
    if name == "starter_view":
        return starter_view(req)
    if name == "update_note":
        return update_note()
    if name == "guide_view":
        return guide_view(req)
    if name == "tree_layout":
        return tree_layout(req.get("version"))
    if name == "starter":
        return starter(req)
    if name == "starter_state":
        return starter_state()
    if name == "extra_skills":
        return extra_state()
    if name == "extra_skill_add":
        return extra_set(req.get("name"), True)
    if name == "extra_skill_del":
        return extra_set(req.get("name"), False)
    if name == "skill_find":
        return skill_find(req.get("q") or "")
    if name == "gear_mode":
        GEAR["until"] = time.time() + 180 if req.get("on") else 0
        return starter_state()
    if name == "follow_level":
        cfg = CTX["load_config"]()
        cfg["follow_level"] = bool(req.get("on"))
        CTX["save_config"](cfg)
        return starter_state()
    if name == "items":
        return {"items": ITEMS, "watch": CTX["load_config"]().get("item_watch") is not False,
                "ready": gamedata.T["ready"], "error": gamedata.T["error"]}
    if name == "item_eval":
        return evaluate(req.get("text") or "")
    if name == "item_watch":
        cfg = CTX["load_config"]()
        cfg["item_watch"] = bool(req.get("on"))
        CTX["save_config"](cfg)
        return {"watch": cfg["item_watch"]}
    if name == "prices":
        return gamedata.price_table(league(), req.get("q") or "")
    if name == "price_state":
        return pricecheck.state()
    if name == "price_search":
        return pricecheck.research(int(req.get("seq") or 0), req["opts"], league())
    if name == "price_check":          # an item text pasted on the helper's page
        pricecheck.start(req.get("text") or "", league())
        return pricecheck.state()
    if name == "price_popup":
        cfg = CTX["load_config"]()
        if "on" in req:
            cfg["price_popup"] = bool(req.get("on"))
            CTX["save_config"](cfg)
        return {"on": cfg.get("price_popup") is not False}
    if name == "leagues":
        return {"leagues": gamedata.leagues(), "current": league()}
    if name == "league":
        cfg = CTX["load_config"]()
        cfg["league"] = req.get("name") or None
        CTX["save_config"](cfg)
        return {"current": league()}
    if name == "trade":
        return trade_search(req["slot"], int(req.get("nDps", 2)), int(req.get("nDef", 1)))
    if name == "craft":
        return craft(req["slot"], req.get("ilvl"))
    if name == "meta":
        return gamedata.meta()
    if name == "diagnose":
        return diagnose()
    if name == "search":
        return gamedata.search(req.get("q") or "")
    if name == "timer":
        return timer()
    if name == "timer_reset":
        timer_reset()
        return None
    if name == "filter":
        return make_filter(req.get("level"), int(req.get("strict", 1)), write=req.get("write", True))
    raise KeyError(name)
