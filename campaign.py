"""Campaign data for the story guide: zone names in Korean, which zones connect, waypoints, and the
layout sketches ("topologies": where entrances, exits and bosses sit in each possible layout).

Source: the public pages of poe2db.tw (Korean edition). Fetched once, slowly, and cached in
data/gamedata/campaign.json; refreshed when the cache is older than a week or on request, so a new
season's zones come in by themselves once that site has them.
"""
import html, json, os, re, threading, time, urllib.request

BASE = "https://poe2db.tw/kr/"
ACT_PAGES = ["Act_1", "Act_2", "Act_3", "Act_4", "Interlude"]
WEEK = 7 * 86400
D = {"zones": {}, "ready": False, "error": None, "progress": None, "fetched": None}
_lock = threading.Lock()


def _get(page):
    req = urllib.request.Request(BASE + page, headers={"User-Agent": "Mozilla/5.0 poe2-helper"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")


def _links(seg):
    return [(html.unescape(a), html.unescape(b)) for a, b in
            re.findall(r'<a class="WorldAreas"[^>]*href="([^"]+)">([^<]+)</a>', seg)]


def parse_zone(page, t):
    m = re.search(r"Id:\s*<span[^>]*>([^<]+)</span>", t)
    if not m:
        return None
    z = {"id": m.group(1).strip(), "page": page}
    m = re.search(r"<title>([^<]*?) - PoE2DB", t)
    z["en"] = html.unescape(m.group(1)).strip() if m else page.replace("_", " ")
    m = re.search(r'<h\d[^>]*class="card-header[^"]*"[^>]*>\s*([^<]+?)\s*<', t)
    i = t.find("Connections:")
    seg = t[i:t.find("</div>", i)] if i >= 0 else ""
    z["conn"] = [a for a, _ in _links(seg)]
    m = re.search(r"Act:\s*<span[^>]*>(\d+)</span>", t)
    z["act"] = int(m.group(1)) if m else None
    m = re.search(r"지역 레벨:\s*<span[^>]*>(\d+)</span>", t)
    z["level"] = int(m.group(1)) if m else None
    i = t.find("보스전:")
    z["boss"] = [html.unescape(b) for b in re.findall(r">([^<>]+)</a>", t[i:t.find("</div>", i)])] if i >= 0 else []
    z["waypoint"] = "WorldPanelWaypointIcon" in t
    z["town"] = "WorldPanelTownPinIcon" in t or "worldpaneltownpinicon" in t.lower()
    tops = []
    for svg in re.findall(r"<svg[^>]*class=\"topology[^>]*>(.*?)</svg>", t, re.S):
        nodes = {n: (int(x), int(y)) for x, y, n in re.findall(r'<circle cx="(-?\d+)" cy="(-?\d+)"[^>]*id="n(\d+)"', svg)}
        labels = [{"x": int(x), "y": int(y), "name": html.unescape(n)} for x, y, n in
                  re.findall(r'<text x="(-?\d+)" y="(-?\d+)"[^>]*data-bs-title="([^"]*)"', svg)]
        edges = [[int(a), int(b)] for a, b in re.findall(r'id="c(\d+)-(\d+)"', svg)]
        if nodes and labels:
            tops.append({"nodes": [[k, v[0], v[1]] for k, v in sorted(nodes.items(), key=lambda kv: int(kv[0]))],
                         "labels": labels, "edges": edges})
    z["tops"] = tops
    return z


def build(path, log=lambda m: None):
    zones, pages, ko = {}, [], {}
    for ap in ACT_PAGES:
        try:
            t = _get(ap)
        except Exception as ex:
            log(f"캠페인 데이터: {ap} 받기 실패 ({ex})")
            continue
        for page, name in _links(t):
            if page not in ko and re.search(r"[가-힣]", name):
                ko[page] = name
                pages.append(page)
        time.sleep(0.6)
    if not pages:
        raise RuntimeError("지역 목록을 받지 못했습니다.")
    # towns and side areas reached only through a zone's own links
    todo, seen = list(pages), set()
    while todo:
        page = todo.pop(0)
        if page in seen:
            continue
        seen.add(page)
        D["progress"] = {"done": len(seen), "total": len(seen) + len(todo)}
        try:
            t = _get(page)
        except Exception:
            continue
        z = parse_zone(page, t)
        time.sleep(0.6)
        if not z:
            continue
        m = re.search(r'<a class="WorldAreas"[^>]*href="' + re.escape(page) + r'">([^<]+)</a>', t)
        z["ko"] = ko.get(page) or (html.unescape(m.group(1)) if m else z["en"])
        i = t.find("Connections:")
        for p2, n2 in _links(t[i:t.find("</div>", i)] if i >= 0 else ""):
            ko.setdefault(p2, n2)
            if p2 not in seen and len(seen) + len(todo) < 220:
                todo.append(p2)
        zones[z["id"]] = z
    by_page = {z["page"]: z["id"] for z in zones.values()}
    for z in zones.values():
        z["conn"] = [by_page[p] for p in z["conn"] if p in by_page]
        z["ko"] = ko.get(z["page"], z.get("ko") or z["en"])
    out = {"fetched": time.time(), "zones": zones}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def _fix(zones):
    """Interlude zones carry no act number on the site (three separate chapters: P1, P2, P3); drop unused entries."""
    for zid in list(zones):
        z = zones[zid]
        if "DNT" in z.get("ko", "") or "UNUSED" in z.get("ko", "") or "DNT" in z.get("en", ""):
            del zones[zid]
            continue
        m = re.match(r"P(\d)_", zid)
        if m and not z.get("act"):
            z["act"] = 6 + int(m.group(1)) / 10
    for z in zones.values():
        z["conn"] = [c for c in z["conn"] if c in zones]
    return zones


def _load(path, force, log):
    with _lock:
        try:
            data = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                D.update(zones=_fix(data["zones"]), fetched=data["fetched"], ready=True)
            if force or data is None or time.time() - data["fetched"] > WEEK:
                try:
                    data = build(path, log)
                    D.update(zones=_fix(data["zones"]), fetched=data["fetched"], ready=True, error=None)
                    log(f"캠페인 데이터 갱신: 지역 {len(data['zones'])}개")
                except Exception as ex:
                    D["error"] = str(ex)      # keep using the old cache if there is one
        finally:
            D["progress"] = None


def init(data_dir, log=lambda m: None, force=False):
    path = os.path.join(data_dir, "gamedata", "campaign.json")
    threading.Thread(target=_load, args=(path, force, log), daemon=True).start()


if __name__ == "__main__":
    import sys
    _load(sys.argv[1], True, print)
    print(len(D["zones"]), D["error"])
