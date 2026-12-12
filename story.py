"""Story (campaign) guide: where to go next, which way things lie in this zone's layout, and what
to look for at vendors when you are in a town.

Everything here comes from the game log (which zones this character entered), the public zone data
in campaign.py and the build engine. Nothing reads the game's memory or screen.
"""
import json, math, os, re, threading, time

import campaign, gamedata

CTX = {}
VISITS = {"chars": {}, "rot": 0}
_pending = []          # zones seen in the log before the character's name was known
SHOP = {"key": None, "busy": False, "lines": []}
ARROWS = ["→", "↗", "↑", "↖", "←", "↙", "↓", "↘"]
SLOT_SHARED = {"Ring 1", "Ring 2", "Amulet", "Belt"}


def init(**ctx):
    CTX.update(ctx)
    try:
        with open(_file(), encoding="utf-8") as f:
            VISITS.update(json.load(f))
    except Exception:
        pass
    if VISITS.get("cal") != 1:      # measured against a real in-game map: mirrored, turned 225 degrees, squashed 2:1
        VISITS.update({"cal": 1, "rot": 5, "flip": True})
    campaign.init(CTX["data_dir"], CTX.get("log") or (lambda m: None))


def _file():
    return os.path.join(CTX["data_dir"], "story.json")


def _save():
    with open(_file(), "w", encoding="utf-8") as f:
        json.dump(VISITS, f, ensure_ascii=False)


def on_zone(area_id):
    _pending.append(area_id)
    name = CTX["char"].get("name")
    if not name:
        return
    seen = VISITS["chars"].setdefault(name, [])
    changed = False
    for a in _pending:
        if a not in seen:
            seen.append(a)
            changed = True
    _pending.clear()
    if changed:
        _save()


def _visited():
    return set(VISITS["chars"].get(CTX["char"].get("name") or "", [])) | set(_pending)


def _main(z):
    """Zones that are part of walking through an act (not trials, expedition caves and the like)."""
    return bool(re.match(r"^(G\d+_|P\d+_)", z["id"])) and not z["town"]


def _path(zones, src, dst):
    prev, todo = {src: None}, [src]
    while todo:
        a = todo.pop(0)
        if a == dst:
            out = []
            while a is not None:
                out.append(a)
                a = prev[a]
            return out[::-1]
        for b in zones.get(a, {}).get("conn", []):
            if b not in prev and b in zones:
                prev[b] = a
                todo.append(b)
    return None


def next_zone(cur_id):
    zones = campaign.D["zones"]
    cur = zones.get(cur_id)
    if not cur or cur.get("act") is None:
        return None
    seen = _visited() | {cur_id}
    act = cur["act"]
    cand = sorted((z for z in zones.values() if z.get("act") == act and _main(z) and z["id"] not in seen
                   and z.get("level") is not None), key=lambda z: (z["level"], z["id"]))
    # the same place can have several ids (story variants): one visit counts for all of them
    seen_names = {zones[i]["ko"] for i in seen if i in zones}
    cand = [z for z in cand if z["ko"] not in seen_names]
    # zones below the furthest point reached were skipped on purpose (side areas): don't send the player back,
    # only mention the ones that hold a permanent reward
    far = max([zones[i]["level"] for i in seen if i in zones and zones[i].get("act") == act and _main(zones[i])
               and zones[i].get("level")] or [0])
    # ...but only a zone the player went past (a visited area leads to it) or a dead end off town counts as
    # skipped. A branch of its own off town (act 2: Keth, Mastodon Badlands and Valley of the Titans all start
    # at the caravan) still has to be done, even when its level is below the branch finished first.
    def passed(z):
        near = [c for c in z.get("conn", []) if c in zones and not zones[c].get("town")]
        return not near or any(c in seen for c in near)

    skipped = [z for z in cand if z["level"] < far and passed(z)]
    cand = [z for z in cand if z["level"] >= far or not passed(z)]
    missed = []
    for z in skipped:
        try:
            done = CTX["done"]()
            rw = [r for r in (CTX["area_info"](z["id"]).get("rewards") or []) if r.get("id") not in done]
            if rw:
                missed.append(f"{z['ko']} ({rw[0].get('statKo') or rw[0].get('stat') or '보상'})")
        except Exception:
            pass
    if not cand:
        nxt = sorted((z for z in zones.values() if (z.get("act") or 0) > act and _main(z) and z.get("level")),
                     key=lambda z: (z["act"], z["level"]))
        if not nxt:
            return {"done": True, "text": "이 막의 지역을 모두 지났습니다."}
        return {"text": f"이 막의 지역을 모두 지났습니다 → 다음: {nxt[0]['ko']} (Lv{nxt[0]['level']})", "sub": "막 보스를 잡고 마을에서 다음 막으로 이동"}
    tgt = cand[0]
    # finish a branch before hopping to another one of the same level (act 4's islands and their caves)
    direct = [z for z in cand if cur_id in z.get("conn", []) and z["level"] <= tgt["level"] + 1]
    if direct and not cur["town"]:
        tgt = direct[0]
    p = _path(zones, cur_id, tgt["id"])
    res = {"id": tgt["id"], "ko": tgt["ko"], "level": tgt["level"], "boss": tgt.get("boss") or []}
    sub = []
    if p and len(p) == 2:
        res["text"] = f"다음 지역: {tgt['ko']} (Lv{tgt['level']}) · 여기서 바로 연결"
    elif p:
        # a waypoint already visited that is closer to the target than walking from here
        best = None
        for z in zones.values():
            if z["id"] in seen and z["id"] != cur_id and (z["waypoint"] or z["town"]) and z.get("act") == act:
                q = _path(zones, z["id"], tgt["id"])
                if q and len(q) < len(p) and (best is None or len(q) < len(best)):
                    best = q
        res["text"] = f"다음 지역: {tgt['ko']} (Lv{tgt['level']})"
        route = best or p
        sub.append(("웨이포인트 " if best else "") + " → ".join(zones[i]["ko"] for i in route))
    else:
        res["text"] = f"다음 지역: {tgt['ko']} (Lv{tgt['level']})"
    if tgt.get("boss"):
        sub.append("보스: " + ", ".join(tgt["boss"][:2]))
    lv = CTX["char"].get("level")
    if lv and tgt["level"] - lv >= 3:
        sub.append(f"내 레벨({lv})이 지역보다 {tgt['level'] - lv} 낮음: 지금 지역을 더 돌고 가는 편이 안전")
    more = [z["ko"] for z in cand[1:] if z["level"] <= tgt["level"] + 1 and cur_id in z.get("conn", [])]
    if more:
        sub.append("여기서 갈 수 있는 다른 곳: " + ", ".join(more[:3]))
    if missed:
        sub.append("지나친 영구 보상: " + ", ".join(missed[:3]))
    res["sub"] = "\n".join(sub)
    return res


# ----------------------------------------------------------------------------------------------
def _sq(s):
    return re.sub(r"[^a-z]", "", re.sub(r"^the\s+", "", (s or "").lower()))


def _kind(label, cur, zones):
    """What a layout label means: ('exit', zone name) / ('boss', None) / ('entry', None) / None."""
    l = label.lower()
    sq = _sq(l)
    for c in cur.get("conn", []):
        z = zones.get(c)
        if not z:
            continue
        n = _sq(z["en"])
        words = [w for w in re.findall(r"[a-z]+", z["en"].lower()) if w not in ("the", "of", "and") and len(w) >= 3]
        if (n and (n in sq or sq in n and len(sq) > 4)) or any(w in l for w in words) or (z["town"] and "town" in l):
            return ("zone", c)
    if re.search(r"boss|arena(?!_gate)", l):
        return ("boss", None)
    if re.match(r"exit", l) or l.startswith("to_"):
        return ("exit", None)
    if re.match(r"entrance\d*$|start|caravan_start", l):
        return ("entry", None)
    if "checkpoint" in l or "waypoint" in l:
        return ("checkpoint", None)
    return None


def _screen(dx, dy):
    """A step in the layout data (y grows downward) as it looks on the in-game map (x right, y up).
    The game shows the world mirrored, turned by 45 degrees and squashed to half height (isometric view)."""
    x, y = dx, -dy
    if VISITS.get("flip"):
        x = -x
    r = math.radians(45 * int(VISITS.get("rot") or 0))
    x, y = x * math.cos(r) - y * math.sin(r), x * math.sin(r) + y * math.cos(r)
    return x, y / 2


def _dir(dx, dy):
    x, y = _screen(dx, dy)
    return int(((math.degrees(math.atan2(y, x)) % 360) + 22.5) // 45) % 8


def layout(cur_id, prev_id):
    """Summary of where things are across this zone's possible layouts, relative to where you came in."""
    zones = campaign.D["zones"]
    cur = zones.get(cur_id)
    if not cur or not cur.get("tops"):
        return None
    tally, n_entry = {}, 0
    for t in cur["tops"]:
        pts = [(lb, _kind(lb["name"], cur, zones)) for lb in t["labels"]]
        entry = [lb for lb, k in pts if k and k[0] == "zone" and k[1] == prev_id]
        if not entry and prev_id and zones.get(prev_id, {}).get("town"):
            entry = [lb for lb, k in pts if "town" in lb["name"].lower()]
        if not entry:
            entry = [lb for lb, k in pts if k and k[0] == "entry"]
        if not entry:
            continue
        n_entry += 1
        e = entry[0]
        done = set()
        for lb, k in pts:
            if not k or lb is e or k[0] in ("entry", "checkpoint"):
                continue
            if k[0] == "zone":
                if k[1] == prev_id:
                    continue
                key = "→ " + zones[k[1]]["ko"]
            else:
                key = {"boss": "보스", "exit": "출구"}[k[0]]
            if key in done:        # several of the same kind in one layout: count the nearest only once
                continue
            done.add(key)
            d = tally.setdefault(key, [0] * 8)
            d[_dir(lb["x"] - e["x"], lb["y"] - e["y"])] += 1
    if not tally:
        return None
    lines = []
    for key, d in sorted(tally.items(), key=lambda kv: (not kv[0].startswith("→"), kv[0])):
        tot = sum(d)
        # an arrow and its two neighbours count as "the same general way"
        best = max(range(8), key=lambda i: d[i] + d[(i + 1) % 8] + d[(i - 1) % 8])
        near = d[best] + d[(best + 1) % 8] + d[(best - 1) % 8]
        if near / tot >= 0.6:
            lines.append(f"{key} {ARROWS[best]} ({tot}개 배치 중 {near}개가 이쪽)")
        else:
            top = sorted(range(8), key=lambda i: -d[i])[:3]
            lines.append(f"{key} 배치마다 다름 (" + " ".join(f"{ARROWS[i]}{d[i]}" for i in top if d[i]) + ")")
    return {"text": "입구 기준 방향 (배치도 추정)", "sub": "\n".join(lines), "variants": len(cur["tops"]), "matched": n_entry}


DIR_KO = ["동", "북동", "북", "북서", "서", "남서", "남", "남동"]
LANDMARK_KO = {"campsite": "야영지", "checkpoint": "체크포인트", "waypoint": "웨이포인트", "quest": "퀘스트",
               "miniboss": "중간 보스", "mini_boss": "중간 보스", "secret": "비밀 장소", "chapel": "예배당",
               "blacksmith": "대장간", "hamlet": "작은 마을", "witch_hut": "마녀의 오두막", "unique": "특수 지점"}


def _entry_of(t, cur, zones, prev_id):
    pts = [(lb, _kind(lb["name"], cur, zones)) for lb in t["labels"]]
    # one plain "exit" and one neighbouring zone no label names: that exit leads there
    named = {k[1] for lb, k in pts if k and k[0] == "zone"}
    left = [c for c in cur.get("conn", []) if c in zones and c not in named]
    plain = [i for i, (lb, k) in enumerate(pts) if k and k[0] == "exit"]
    if len(left) == 1 and len(plain) == 1:
        pts[plain[0]] = (pts[plain[0]][0], ("zone", left[0]))
    entry = [lb for lb, k in pts if k and k[0] == "zone" and k[1] == prev_id]
    if not entry and prev_id and zones.get(prev_id, {}).get("town"):
        entry = [lb for lb, k in pts if "town" in lb["name"].lower()]
    if not entry:
        entry = [lb for lb, k in pts if k and k[0] == "entry"]
    if not entry:      # came in some other way (waypoint, login): use the way in from the lowest-level neighbour
        low = sorted((zones[c] for c in cur.get("conn", []) if c in zones and zones[c].get("level") is not None),
                     key=lambda z: z["level"])
        for z in low[:1]:
            entry = [lb for lb, k in pts if (k and k[0] == "zone" and k[1] == z["id"]) or (z["town"] and "town" in lb["name"].lower())]
    return (entry[0] if entry else None), pts


SIDE_KO = ["오른쪽", "오른쪽 위", "위쪽", "왼쪽 위", "왼쪽", "왼쪽 아래", "아래쪽", "오른쪽 아래"]


def _family(t, e):
    """Which side of the map the way in sits on (the layouts of one zone come in a few such families)."""
    xs = [p[1] for p in t["nodes"]]
    ys = [p[2] for p in t["nodes"]]
    w, h = max(max(xs) - min(xs), 1), max(max(ys) - min(ys), 1)
    fx, fy = (e["x"] - min(xs)) / w, (e["y"] - min(ys)) / h
    d = {"W": fx, "E": 1 - fx, "N": fy, "S": 1 - fy}
    return min(d, key=d.get)


def _conf(agree):
    return "확정" if agree >= 0.9 else "높음" if agree >= 0.75 else "보통" if agree >= 0.5 else "랜덤"


def _picture(group, cur, zones):
    """One simple picture from a group of layouts: each point is the average over the group, with how much they agree."""
    acc, sx, sy = {}, 0, 0
    for t, e, pts in group:
        xs = [p[1] for p in t["nodes"]]
        ys = [p[2] for p in t["nodes"]]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 1)
        mx, my = _screen(e["x"] - sum(xs) / len(xs), e["y"] - sum(ys) / len(ys))      # where the way in sits on the map
        sx += mx
        sy += my
        best = {}
        for lb, k in pts:
            if lb is e or lb["name"] == e["name"]:
                continue
            if k and k[0] == "zone":
                key, kind = zones[k[1]]["ko"], "exit"
            elif k and k[0] == "boss":
                key, kind = "보스", "boss"
            elif k and k[0] == "exit":
                key, kind = "출구", "exit"
            else:
                base = re.sub(r"[\d_]+$", "", lb["name"].lower())
                if base not in LANDMARK_KO:
                    continue
                key, kind = LANDMARK_KO[base], "mark"
            dx, dy = _screen((lb["x"] - e["x"]) / span, (lb["y"] - e["y"]) / span)
            d = math.hypot(dx, dy)
            if key not in best or d > best[key][2]:      # several of a kind: the one deepest into the map
                best[key] = (dx, dy, d, kind)
        for key, (dx, dy, d, kind) in best.items():
            d = math.hypot(dx, 2 * dy) or 1e-9      # agreement is judged before the 2:1 squash, which would flatter it
            c = acc.setdefault(key, {"kind": kind, "x": 0, "y": 0, "ux": 0, "uy": 0, "n": 0})
            c["x"] += dx
            c["y"] += dy
            c["ux"] += dx / d
            c["uy"] += 2 * dy / d
            c["n"] += 1
    n, items = len(group), []
    for key, c in acc.items():
        if c["n"] < n * 0.5:        # only in a few layouts: leave it out of the picture
            continue
        agree = math.hypot(c["ux"], c["uy"]) / c["n"]
        x, y = c["x"] / c["n"], c["y"] / c["n"]
        sector = int(((math.degrees(math.atan2(y, x)) % 360) + 22.5) // 45) % 8
        name = cur["boss"][0] if c["kind"] == "boss" and cur.get("boss") else key
        items.append({"name": name, "kind": c["kind"], "x": x, "y": y, "dir": DIR_KO[sector], "arrow": ARROWS[sector],
                      "conf": _conf(agree), "agree": round(agree, 2)})
    if not items:
        return None
    order = {"boss": 0, "mark": 1, "exit": 2}
    items.sort(key=lambda i: (order[i["kind"]], i["name"]))
    main = [i["agree"] for i in items if i["kind"] != "mark"]
    steps = [f"{i['arrow']} {i['name']}" for i in items if i["kind"] in ("boss", "exit")]
    side = int(((math.degrees(math.atan2(sy, sx)) % 360) + 22.5) // 45) % 8
    return {"edgeKo": SIDE_KO[side], "count": n, "items": items, "conf": _conf(min(main) if main else 0),
            "text": "  ".join(steps)}


def _graph(t, e):
    """The paths of one layout, in the picture's own coordinates (from the way in, the way the game shows it)."""
    xs = [p[1] for p in t["nodes"]]
    ys = [p[2] for p in t["nodes"]]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1)
    pos = {str(n[0]): _screen((n[1] - e["x"]) / span, (n[2] - e["y"]) / span) for n in t["nodes"]}
    return {"nodes": pos, "edges": [[str(p), str(q)] for p, q in t["edges"] if str(p) in pos and str(q) in pos]}


def summary(cur_id, prev_id):
    """Simple pictures of the zone as the in-game map shows it. Layouts that agree with each other are drawn as
    one picture; where they differ too much to average, each possible layout gets its own picture."""
    zones = campaign.D["zones"]
    cur = zones.get(cur_id)
    if not cur or not cur.get("tops"):
        return None
    found = [(t,) + _entry_of(t, cur, zones, prev_id) for t in cur["tops"]]
    found = [f for f in found if f[1]]
    if not found:
        return None
    by_name = len({e["name"] for t, e, pts in found}) > 1      # the data itself names the families (town_S, town_E...)
    groups = {}
    for f in found:
        groups.setdefault(f[1]["name"] if by_name else _family(f[0], f[1]), []).append(f)
    e0 = found[0][1]
    k_e = _kind(e0["name"], cur, zones)
    entry_name = zones[k_e[1]]["ko"] if k_e and k_e[0] == "zone" else ("마을" if "town" in e0["name"].lower() else None)
    out, texts = [], []
    for key, group in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        whole = _picture(group, cur, zones)
        if not whole:
            continue
        if whole["conf"] == "확정" and len(group) > 1:
            whole["label"] = f"입구 {whole['edgeKo']} · {len(group)}개 배치 공통 · 신뢰도 {whole['conf']}"
            out.append(whole)
            texts.append(f"입구 {whole['edgeKo']}: {whole['text']}")
            continue
        singles = []
        for t, e, pts in group:
            one = _picture([(t, e, pts)], cur, zones)
            if one:
                one["graph"] = _graph(t, e)
                singles.append(one)
        for i, one in enumerate(singles):
            one["conf"] = "후보"
            one["label"] = f"입구 {one['edgeKo']} · 후보 {i + 1}/{len(singles)}" if len(singles) > 1 else f"입구 {one['edgeKo']}"
            out.append(one)
        if len(singles) > 1:
            texts.append(f"입구 {whole['edgeKo']}: 배치마다 다름 (후보 {len(singles)}개)")
        elif singles:
            texts.append(f"입구 {singles[0]['edgeKo']}: {singles[0]['text']}")
    if not out:
        return None
    return {"entry": (entry_name + " 입구") if entry_name else "입구", "families": out, "variants": len(cur["tops"]),
            "texts": texts, "split": any(f["conf"] == "후보" for f in out)}


def layout_data(cur_id, prev_id=None):
    """Raw sketches of the current zone for the layout page."""
    zones = campaign.D["zones"]
    cur = zones.get(cur_id)
    if not cur:
        return {"zone": None, "tops": []}
    tops = []
    for t in cur.get("tops") or []:
        labels = []
        for lb in t["labels"]:
            k = _kind(lb["name"], cur, zones)
            ko = None
            if k:
                ko = {"zone": lambda: zones[k[1]]["ko"], "boss": lambda: "보스", "exit": lambda: "출구",
                      "entry": lambda: "입구", "checkpoint": lambda: "체크포인트"}[k[0]]()
            sx, sy = _screen(lb["x"], lb["y"])
            labels.append({"x": sx, "y": -sy, "name": lb["name"], "ko": ko, "kind": k[0] if k else None})
        nodes = []
        for n in t["nodes"]:
            sx, sy = _screen(n[1], n[2])
            nodes.append([n[0], sx, -sy])
        tops.append({"nodes": nodes, "edges": t["edges"], "labels": labels})
    try:
        sm = summary(cur_id, prev_id)
    except Exception:
        sm = None
    return {"zone": {"id": cur_id, "ko": cur["ko"], "level": cur.get("level")}, "tops": tops, "rot": VISITS.get("rot") or 0,
            "summary": sm}


def flip():
    VISITS["flip"] = not VISITS.get("flip")
    _save()
    return {"flip": VISITS["flip"]}


def rotate():
    VISITS["rot"] = (int(VISITS.get("rot") or 0) + 2) % 8      # quarter turns
    _save()
    return {"rot": VISITS["rot"]}


# ----------------------------------------------------------------------------------------------
def _shop_work(key, weapon):
    try:
        e = CTX["engine"]()
        h = e.call("shop_hints", weapon=weapon or "none")
        lv = h["level"]
        out = []
        ko = lambda en: gamedata.name_ko(en) or en
        slots = {s["slot"]: s for s in h["slots"]}
        w = slots.get("Weapon 1") or {}
        want = h.get("want")
        if want and want["level"] > 0 and (w.get("empty") or (w.get("baseLevel") or 0) < want["level"]) and w.get("base") != want["base"]:
            have = f"지금 {ko(w['base'])}(Lv{w.get('baseLevel') or 1})" if w.get("base") else "등록된 무기 없음"
            out.append(("무기 상인", f"무기: {ko(want['base'])} (요구 Lv{want['level']}) 가 있으면 구매 · {have}"))
        elif w.get("better"):
            out.append(("무기 상인", f"무기: {ko(w['better'])} (요구 Lv{w['betterLevel']}) 로 교체 가능"))
        arm = [s for s in h["slots"] if s.get("better") and s["slot"] != "Weapon 1"]
        if arm:
            out.append(("방어구 상인", "더 높은 기본 방어구: " + ", ".join(f"{s['slotKo']}→{ko(s['better'])}" for s in arm[:4])))
        empty = [s["slotKo"] for s in h["slots"] if s.get("empty") and s["slot"] != "Weapon 2"]
        registered = any(not s.get("empty") for s in h["slots"])
        if registered and empty:
            out.append(("상인 전체", "빈 부위 먼저 채우기: " + ", ".join(empty)))
        st = h["stats"]
        res = [(k, n) for k, n in (("FireResist", "화염"), ("ColdResist", "냉기"), ("LightningResist", "번개")) if st.get(k, 0) < min(75, max(0, (lv - 8) * 3))]
        if res and registered:
            out.append(("장신구 상인", "저항 부족: " + ", ".join(f"{n} {st[k]:.0f}%" for k, n in res)
                        + " → 반지·부적·벨트의 저항 옵션 (공용: 다른 캐릭터도 그대로 씀)"))
        if registered and st.get("MovementSpeedMod", 1) <= 1.0 and lv >= 6:
            out.append(("방어구 상인", "이동 속도 붙은 장화 (공용: 어떤 빌드든 가장 체감 큼)"))
        if not registered:
            out.append(("안내", "장비가 등록돼 있지 않아 일반 안내만 표시합니다. 낀 장비에 Ctrl+C를 눌러 등록하면 부위별로 알려 줍니다."))
            out.append(("방어구 상인", "이동 속도 붙은 장화 · 저항 붙은 반지/부적 (공용)"))
        out.append(("참고", "상인 물품은 레벨이 오를 때마다 바뀝니다. 살 만한 아이템은 Ctrl+C로 평가해 보세요."))
        SHOP["lines"] = out
    except Exception:
        SHOP["lines"] = []
    finally:
        SHOP["busy"] = False


def shop(weapon):
    """Lines for a town; engine work runs in the background when level or build changed."""
    if CTX["engine"]() is None:
        return []
    key = (CTX["build_version"](), CTX["char"].get("level"), weapon)
    if key != SHOP["key"] and not SHOP["busy"]:
        SHOP["key"], SHOP["busy"] = key, True
        threading.Thread(target=_shop_work, args=(key, weapon), daemon=True).start()
    return SHOP["lines"]


def guide(cur_id, prev_id, weapon=None):
    """Overlay lines for the zone the player is in."""
    if not campaign.D["ready"]:
        return []
    zones = campaign.D["zones"]
    cur = zones.get(cur_id)
    if not cur:
        return []
    out = []
    try:
        n = next_zone(cur_id)
        if n:
            out.append({"kind": "route", "text": n["text"], "sub": n.get("sub") or ""})
    except Exception:
        pass
    if cur["town"]:
        lines = shop(weapon)
        if lines:
            out.append({"kind": "shop", "text": "마을에서 살 것", "sub": "\n".join(f"· [{who}] {what}" for who, what in lines)})
    else:
        try:
            sm = summary(cur_id, prev_id)
            l = layout(cur_id, prev_id) if not sm else {
                "text": "지역 약도 (게임 지도 화면 기준)" + (" · ◀ ▶ 로 넘겨 보기" if len(sm["families"]) > 1 else ""),
                "sub": chr(10).join(sm["texts"]) + (chr(10) + "길 모양이 실제와 같은 후보를 고르면 그 배치입니다." if sm.get("split") else "")}
            if l:
                out.append({"kind": "layout", "text": l["text"], "sub": l["sub"], "zone": cur_id, "prevKo": zones.get(prev_id or "", {}).get("ko")})
        except Exception:
            pass
    return out
