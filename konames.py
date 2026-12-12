"""Korean names of gems and passive skills, from poe2db's Korean pages (public data).

The trade site's data (gamedata.py) knows gems that can be traded, but not passive skill names and not
always the newest gems. poe2db does:
  - gems: its list pages (스킬 젬 / 보조 젬 / 젬) link every gem as <a href="English_Name">한글 이름</a>;
    these are read once a week into one table.
  - passive skills: every notable/keystone has its own page whose <title> is the Korean name. Those are
    looked up one by one, only for names something asked for, in the background, and kept.
Everything is cached in data/gamedata/ko_names.json. Without internet the English name is used.
"""
import json, os, re, threading, time, urllib.parse, urllib.request

UA = "Mozilla/5.0 poe2-helper"
DB = "https://poe2db.tw/kr/"
LISTS = ("Skill_Gems", "Support_Gems", "Gem")
WEEK, DAY = 7 * 86400, 86400
DIR = None
S = {"names": {}, "miss": {}, "lists_at": 0}   # key -> Korean name, key -> time of the failed lookup
_lock = threading.Lock()
_queue = []
_worker = {"on": False}
A = re.compile(r'<a[^>]*href="(?:/kr/)?([A-Za-z0-9_%\'\-]+)"[^>]*>([^<]{1,40})</a>')
TITLE = re.compile(r"<title>\s*(.*?)\s*-\s*PoE2DB", re.S)
HANGUL = re.compile(r"[가-힣]")


def key(en):
    """'Ruzhan's Trap', 'Ruzhans_Trap' and 'ruzhans trap' all give the same key."""
    return re.sub(r"[^a-z0-9]", "", urllib.parse.unquote(str(en or "")).lower())


def _file():
    return os.path.join(DIR, "ko_names.json")


def _save():
    try:
        with _lock:
            data = json.dumps(S, ensure_ascii=False)
        tmp = _file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, _file())
    except OSError:
        pass


def _get(url, limit=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return (r.read(limit) if limit else r.read()).decode("utf-8", "replace")


def _load_lists():
    """Gem names from poe2db's gem list pages (once a week)."""
    if time.time() - S.get("lists_at", 0) < WEEK:
        return
    found = {}
    for page in LISTS:
        try:
            raw = _get(DB + page)
        except Exception:
            continue
        for href, text in A.findall(raw):
            text = text.strip()
            if HANGUL.search(text):
                found.setdefault(key(href), text)
        time.sleep(0.5)
    if found:
        with _lock:
            S["names"].update(found)
            S["lists_at"] = time.time()
        _save()


def _lookup_one(en):
    """One name from its own poe2db page (the page title is the Korean name)."""
    slug = re.sub(r"['’]", "", en.strip()).replace(" ", "_")
    try:
        head = _get(DB + urllib.parse.quote(slug), limit=4096)   # the title is in the first few hundred bytes
        m = TITLE.search(head)
        ko = m.group(1).strip() if m else ""
    except Exception:
        ko = ""
    with _lock:
        if ko and HANGUL.search(ko):
            S["names"][key(en)] = ko
            S["miss"].pop(key(en), None)
        else:
            S["miss"][key(en)] = time.time()


def _work():
    try:
        _load_lists()
        n = 0
        while True:
            with _lock:
                if not _queue:
                    _worker["on"] = False
                    break
                en = _queue.pop(0)
            if key(en) in S["names"]:
                continue
            _lookup_one(en)
            n += 1
            if n % 10 == 0:
                _save()
            time.sleep(0.25)            # one page at a time, gently
        _save()
    except Exception:
        _worker["on"] = False


def _start():
    with _lock:
        if _worker["on"]:
            return
        _worker["on"] = True
    threading.Thread(target=_work, daemon=True).start()


def init(data_dir):
    global DIR
    DIR = os.path.join(data_dir, "gamedata")
    os.makedirs(DIR, exist_ok=True)
    try:
        with open(_file(), encoding="utf-8") as f:
            d = json.load(f)
        S.update(names=d.get("names") or {}, miss=d.get("miss") or {}, lists_at=d.get("lists_at") or 0)
    except (OSError, ValueError):
        pass
    _start()


def get(en):
    """Korean name if known, else None (no waiting)."""
    if not en:
        return None
    return S["names"].get(key(en))


def want(names):
    """Ask for names that are not known yet; they are looked up in the background."""
    if DIR is None:
        return
    now, add = time.time(), []
    with _lock:
        for n in names:
            k = key(n)
            if not k or k in S["names"] or now - S["miss"].get(k, 0) < DAY or n in _queue:
                continue
            add.append(n)
        _queue.extend(add)
    if add:
        _start()


def pending():
    return len(_queue) + (1 if _worker["on"] else 0)
