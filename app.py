"""PoE2 빌드 도우미 — Path of Building 2 계산 엔진을 이용한 장비/스킬/패시브 최적화 도구.

실행: python app.py  (Windows에서는 start.bat 더블클릭)
"""
import io, json, os, re, shutil, struct, subprocess, sys, threading, time, traceback, urllib.request, webbrowser, zipfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

if sys.stdout is None or sys.stderr is None:     # started without a console (pythonw): messages go to a file
    _logdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(_logdir, exist_ok=True)
    _logfile = open(os.path.join(_logdir, "app.log"), "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _logfile
    sys.stderr = sys.stderr or _logfile

for _stream in (sys.stdout, sys.stderr):
    try:  # Korean log text must never crash on a non-UTF-8/CP949 console or redirected output
        _stream.reconfigure(errors="replace")
    except Exception:
        pass

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
from engine.engine import Engine, locate_pob  # noqa: E402
import zonewatch  # noqa: E402
import ko  # noqa: E402
import features, gamedata, updates, story, tray  # noqa: E402

CONFIG_PATH = os.path.join(APP_DIR, "config.json")
DATA_DIR = os.path.join(APP_DIR, "data")
WEB_DIR = os.path.join(APP_DIR, "web")
LOCAL_POB = os.path.join(APP_DIR, "pob2")
POB_ZIP_URLS = ["https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/archive/refs/heads/master.zip",
                "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/archive/refs/heads/dev.zip"]
PORT = int(os.environ.get("POE2HELPER_PORT", "8765"))

os.makedirs(DATA_DIR, exist_ok=True)

STATE = {"status": "starting", "message": "준비 중...", "log": [], "progress": None, "pob": None, "version": None}
ENGINE = {"e": None}


def log(msg):
    print(msg, flush=True)
    STATE["log"] = (STATE["log"] + [msg])[-50:]
    STATE["message"] = msg


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def candidate_pob_dirs():
    cfg = load_config()
    c = []
    if cfg.get("pob_path"):
        c.append(cfg["pob_path"])
    c.append(LOCAL_POB)
    if sys.platform == "win32":
        for env in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(env)
            if not base:
                continue
            for name in ("Path of Building Community (PoE2)", "Path of Building (PoE2)", "PathOfBuilding-PoE2",
                         os.path.join("Programs", "Path of Building Community (PoE2)")):
                c.append(os.path.join(base, name))
    return c


def find_pob():
    for d in candidate_pob_dirs():
        if d and os.path.isdir(d) and locate_pob(d)[0]:
            return d
    return None


def pob_version(root):
    for p in (os.path.join(root, "manifest.xml"), os.path.join(root, "src", "..", "manifest.xml")):
        try:
            m = re.search(r'<Version number="([^"]+)"', open(p, encoding="utf-8").read())
            if m:
                return m.group(1)
        except Exception:
            pass
    return None


def download_pob(branch=None):
    """Download latest PoB2 (master = current release, dev = development) and keep only what the engine needs."""
    STATE["status"] = "downloading"
    log("Path of Building 2 최신 버전 다운로드 중... (처음 한 번, 약 300MB · 몇 분 걸릴 수 있어요)")
    buf = io.BytesIO()
    last = None
    got_branch = None
    for url in ([u for u in POB_ZIP_URLS if u.endswith(f"/{branch}.zip")] if branch in updates.BRANCHES else POB_ZIP_URLS):
        try:
            got_branch = url.rsplit("/", 1)[1][:-4]
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "poe2-helper"}), timeout=60)
            break
        except Exception as ex:
            last = ex
    else:
        raise RuntimeError(f"PoB2 다운로드 실패: {last}")
    with r:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            buf.write(chunk)
            got += len(chunk)
            STATE["progress"] = {"done": got, "total": total}
    STATE["progress"] = None
    log("압축 해제 중...")
    tmp = LOCAL_POB + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    skip_ext = (".png", ".jpg", ".jpeg", ".zst", ".dds", ".webp", ".ogg", ".wav")
    with zipfile.ZipFile(buf) as z:
        for info in z.infolist():
            parts = info.filename.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            rel = parts[1]
            if not (rel.startswith("src/") or rel.startswith("runtime/") or rel == "manifest.xml"):
                continue
            if rel.startswith("src/Export/") or rel.lower().endswith(skip_ext) or info.is_dir():
                continue
            dest = os.path.join(tmp, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as srcf, open(dest, "wb") as out:
                shutil.copyfileobj(srcf, out)
    updates.mark(tmp, got_branch)
    if ENGINE["e"] is not None:
        # the running engine keeps the old copy's files open (Windows won't let them go): swap at the next start
        open(os.path.join(tmp, "ready"), "w").close()
        log("다운로드 완료")
        return tmp
    shutil.rmtree(LOCAL_POB, ignore_errors=True)
    os.replace(tmp, LOCAL_POB)
    log("다운로드 완료")
    return LOCAL_POB


def swap_downloaded_pob():
    """A copy downloaded while the engine was running takes the old one's place at start."""
    tmp = LOCAL_POB + ".new"
    if os.path.exists(os.path.join(tmp, "ready")):
        shutil.rmtree(LOCAL_POB, ignore_errors=True)
        os.replace(tmp, LOCAL_POB)
        os.remove(os.path.join(LOCAL_POB, "ready"))
        log("새로 받은 PoB2로 바꿨습니다")


def boot_engine(force_download=False, branch=None):
    try:
        if struct.calcsize("P") != 8:
            raise RuntimeError("64비트 Python이 필요합니다. python.org에서 64-bit 버전을 설치해 주세요.")
        if ENGINE["e"] is None:
            swap_downloaded_pob()
        root = None if force_download else find_pob()
        if not root:
            root = download_pob(branch)
        STATE["status"] = "booting"
        STATE["pob"] = root
        STATE["version"] = pob_version(root)
        log(f"PoB2 위치: {root} (버전 {STATE['version'] or '?'})")
        updates.check_async(root)
        if ENGINE["e"] is not None:
            # A Lua state can't be torn down safely mid-process; restart the app to use a new PoB copy.
            STATE["status"] = "restart"
            log("새 PoB2가 준비되었습니다. 프로그램을 다시 시작해 주세요.")
            return
        ENGINE["e"] = Engine(root, log=log, user_dir=os.path.join(DATA_DIR, "pob_user"))
        updates.apply_overrides(ENGINE["e"], root, DATA_DIR, log)
        restore = os.path.join(DATA_DIR, "last_build.txt")
        if os.path.exists(restore):
            try:
                ENGINE["e"].call("load", code=open(restore, encoding="utf-8").read(), name="Last")
                log("마지막으로 불러온 빌드를 복원했습니다")
            except Exception as ex:
                log(f"이전 빌드 복원 실패: {ex}")
        STATE["status"] = "ready"
        log("준비 완료")
    except Exception as ex:
        STATE["status"] = "error"
        log(f"오류: {ex}")
        traceback.print_exc()


def fetch_build_code(text):
    """Accept a PoB code, or a pobb.in / pastebin / poe.ninja-style link that serves a code."""
    t = text.strip()
    if not t.lower().startswith("http"):
        return t
    url = t
    m = re.match(r"https?://pobb\.in/([\w-]+)", t)
    if m:
        url = f"https://pobb.in/{m.group(1)}/raw"
    m = re.match(r"https?://pastebin\.com/(?:raw/)?(\w+)", t)
    if m:
        url = f"https://pastebin.com/raw/{m.group(1)}"
    req = urllib.request.Request(url, headers={"User-Agent": "poe2-helper"})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode("utf-8", "replace").strip()
    if body.startswith("<") and "PathOfBuilding" not in body[:500]:
        raise RuntimeError("링크에서 빌드 코드를 찾지 못했습니다. PoB2의 '공유 코드'를 직접 붙여넣어 주세요.")
    return body


def remember_build():
    try:
        code = ENGINE["e"].call("export")["code"]
        with open(os.path.join(DATA_DIR, "last_build.txt"), "w", encoding="utf-8") as f:
            f.write(code)
    except Exception:
        pass


# ---------------- zone overlay ----------------
ZONE_DIR = os.path.join(DATA_DIR, "zones")
ZONE_NOTES = os.path.join(DATA_DIR, "zone_notes.json")
QUEST_DONE = os.path.join(DATA_DIR, "quest_done.json")  # rewards the player ticked as received
ZONE = {"current": None, "history": []}
AREA_CACHE = {}
OVERLAY_TITLE = "PoE2 맵 안내"


def area_info(area_id):
    if area_id in AREA_CACHE:
        return AREA_CACHE[area_id]
    if STATE["status"] != "ready" or ENGINE["e"] is None:
        return {"id": area_id, "known": False}
    try:
        info = ENGINE["e"].call("area_info", id=area_id)
        if info.get("known"):
            for r in ko.rewards(info.get("rewards")):
                r["id"] = f'{info.get("baseName")}|{r.get("info")}'
    except Exception:
        info = {"id": area_id, "known": False}
    AREA_CACHE[area_id] = info
    return info


def on_zone(area_id, level, when):
    entry = {"id": area_id, "level": level, "when": when or time.time()}
    features.on_zone(area_id, when is not None)
    if ZONE["current"] and ZONE["current"]["id"] != area_id:
        ZONE["prev"] = ZONE["current"]["id"]
    story.on_zone(area_id)
    ZONE["current"] = entry
    hist = [h for h in ZONE["history"] if h["id"] != area_id]
    ZONE["history"] = ([entry] + hist)[:12]


CHAR = {"name": None, "cls": None, "level": None}
PENDING_REWARDS = []  # "획득했습니다" lines waiting for the engine (zone info) to be ready
SEEN = {}             # name -> {"cls", "level"}: every character whose level line was read
OTHERS = set()        # party members (the log names them when they enter/leave the area)


def on_event(kind, d, live):
    if kind == "other":
        OTHERS.add(d["name"])
        SEEN.pop(d["name"], None)
        if CHAR["name"] == d["name"]:      # it was a party member's line: go back to the player's own character
            own = next(iter(reversed(SEEN.items())), None)
            CHAR.update({"name": own[0], "cls": own[1]["cls"], "level": own[1]["level"]} if own
                        else {"name": None, "cls": None, "level": None})
        return
    if d.get("name") in OTHERS:
        return
    if kind == "level" and d.get("name"):
        prev = SEEN.pop(d["name"], None) or {}
        SEEN[d["name"]] = {"cls": d.get("cls") or prev.get("cls"), "level": d["level"]}
    if kind == "passive":
        features.on_passive(d)
        return
    if kind == "points":
        features.on_points(d)
        # the quest that gave them is ticked off like an item reward (that line names no reward)
        who = d.get("who") or CHAR.get("name")
        if who and d.get("zone"):
            zones = [d["zone"]] + [h["id"] for h in ZONE["history"][:6] if h["id"] != d["zone"]]
            PENDING_REWARDS.append({"name": who, "text": f"패시브 스킬 포인트 {d['n']}포인트", "zones": zones})
        return
    if d.get("name"):
        CHAR["name"] = d["name"]
    if kind == "level":
        CHAR["level"] = d["level"]
        if d.get("cls"):
            CHAR["cls"] = d["cls"]
    elif kind == "got":
        zones = [ZONE["current"]["id"]] if ZONE["current"] else []
        zones += [h["id"] for h in ZONE["history"][:6] if h["id"] not in zones]
        PENDING_REWARDS.append({"name": d["name"], "text": d["text"], "zones": zones})


def _norm(s):
    s = re.sub(r"\[[^\]|]*\|([^\]]*)\]", r"\1", s)   # [Resistances|냉기] -> 냉기
    s = re.sub(r"[\[\]\s()]", "", s)
    return s


def _match_reward(text, zones, done):
    g = _norm(text)
    for zid in zones:
        info = area_info(zid)
        for r in info.get("rewards") or []:
            if r.get("id") in done:
                continue
            lines = [(r.get("statKo") or "", None)]
            for o_ko, o_en in zip(r.get("optionsKo") or [], r.get("options") or []):
                lines += [(t, o_en) for t in o_ko.split("\n")]
            for t, opt in lines:
                n = _norm(t)
                if n and (n == g or (len(g) >= 4 and (g in n or n in g))):
                    return r["id"], opt
            if r.get("points") and "포인트" in g:
                return r["id"], None
    return None, None


def resolve_pending():
    if not PENDING_REWARDS or STATE["status"] != "ready":
        return
    allm = load_done_all()
    changed = False
    while PENDING_REWARDS:
        p = PENDING_REWARDS.pop(0)
        mine = allm.setdefault(p["name"], {})
        rid, opt = _match_reward(p["text"], p["zones"], mine)
        if rid:
            mine[rid] = {"t": int(time.time()), "text": p["text"], "auto": True}
            if opt:
                mine[rid]["option"] = opt.replace("\n", "\n\t")  # PoB's own option text
            changed = True
        else:
            seen = allm.setdefault("_unmatched", {})
            seen[p["text"]] = p["zones"][:2]
            changed = True
    if changed:
        save_done_all(allm)


STATS_CACHE = {"key": None, "t": 0, "data": None}
CHAR_PROGRESS = os.path.join(DATA_DIR, "char_progress.json")  # furthest act reached, per character


def char_act():
    """Furthest campaign act this character reached (7 = maps/endgame), from the zones in the log."""
    best = 0
    for e in ([ZONE["current"]] if ZONE["current"] else []) + ZONE["history"]:
        info = area_info(e["id"])
        if not info.get("known") or info.get("isHideout"):
            continue
        if info.get("isMap"):
            best = max(best, 7)
        elif info.get("act"):
            best = max(best, int(info["act"]))
    name = CHAR["name"] or ""
    try:
        with open(CHAR_PROGRESS, encoding="utf-8") as f:
            prog = json.load(f)
    except Exception:
        prog = {}
    if best > prog.get(name, 0):
        prog[name] = best
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CHAR_PROGRESS, "w", encoding="utf-8") as f:
            json.dump(prog, f, ensure_ascii=False)
    return max(best, prog.get(name, 0)) or None


def char_stats():
    """Loaded build at the in-game level with the quest rewards this character received."""
    resolve_pending()
    done = {rid: (v.get("option") if isinstance(v, dict) and v.get("option") else True)
            for rid, v in load_done().items()}
    act = char_act() if STATE["status"] == "ready" else None
    # PoB2's list: Act 1 0%, Act 2 -10% ... Act 6 -50%, Endgame -60%
    penalty = None if act is None else (-60 if act >= 7 else -10 * (min(act, 6) - 1))
    key = (CHAR["level"], json.dumps(done, sort_keys=True), STATE.get("build_version"), penalty)
    now = time.time()
    if STATS_CACHE["key"] == key and now - STATS_CACHE["t"] < 15:
        return STATS_CACHE["data"]
    if STATE["status"] != "ready" or ENGINE["e"] is None:
        return None
    s = ENGINE["e"].call("char_stats", level=CHAR["level"], done=done, penalty=penalty)
    data = {"char": CHAR, "stats": s, "fromLog": bool(CHAR["level"]), "act": act, "penalty": penalty}
    STATS_CACHE.update(key=key, t=now, data=data)
    return data


def on_scene(name):
    # localised display name (e.g. "강둑") that the client logs right after generating the area
    if ZONE["current"] is not None:
        ZONE["current"]["local"] = name


def zone_key(info, area_id):
    return (info.get("baseName") if info.get("known") else None) or area_id


def safe_name(key):
    return re.sub(r"[^\w\- ]", "_", key).strip() or "_"


def load_done_all():
    # {character name: {reward id: {...}}}; "" = no character known yet
    try:
        with open(QUEST_DONE, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    if any(not isinstance(v, dict) for v in d.values()):  # old flat format
        d = {"": {k: v for k, v in d.items() if not isinstance(v, dict)},
             **{k: v for k, v in d.items() if isinstance(v, dict)}}
    return d


def save_done_all(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(QUEST_DONE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def load_done():
    return load_done_all().get(CHAR["name"] or "", {})


def load_notes():
    try:
        with open(ZONE_NOTES, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def zone_image_path(key):
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        p = os.path.join(ZONE_DIR, safe_name(key) + ext)
        if os.path.exists(p):
            return p
    return None


WATCHER = zonewatch.ZoneWatcher(on_zone, lambda: load_config().get("client_log"), on_scene, on_event)
OVERLAY_ALPHA = 225  # ~88% opaque so the game shows through a little


def zone_payload():
    resolve_pending()
    notes = load_notes()

    def describe(e):
        info = area_info(e["id"])
        key = zone_key(info, e["id"])
        return {**e, "info": info, "key": key, "note": notes.get(key, ""),
                "image": bool(zone_image_path(key))}

    cur = ZONE["current"]
    return {
        "watch": {"status": WATCHER.status, "path": WATCHER.path, "error": WATCHER.error},
        "current": describe(cur) if cur else None,
        "history": [describe(h) for h in ZONE["history"]],
        "done": load_done(),
        "char": CHAR,
        "extra": features.live(),
    }


def find_edge():
    if sys.platform == "win32":
        for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
            if os.path.exists(exe):
                return exe
    return None


OVERLAY_PROC = None
STATBAR_PROC = None


def _pythonw():
    exe = sys.executable
    if sys.platform == "win32":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            exe = w
    return exe


def open_statbar():
    """One-line stat bar above the experience bar (statbar_win.py)."""
    global STATBAR_PROC
    if STATBAR_PROC and STATBAR_PROC.poll() is None:
        STATBAR_PROC.terminate()
        try:
            STATBAR_PROC.wait(timeout=3)  # let it release the F9 hotkey first
        except Exception:
            pass
    STATBAR_PROC = subprocess.Popen([_pythonw(), os.path.join(APP_DIR, "statbar_win.py"), str(PORT)], cwd=APP_DIR)


PRICE_PROC = None


def open_pricewin():
    """Price window (price_win.py): hidden until an item is copied in game, then shows its trade-site prices."""
    global PRICE_PROC
    if PRICE_PROC and PRICE_PROC.poll() is None:
        PRICE_PROC.terminate()
    try:
        PRICE_PROC = subprocess.Popen([_pythonw(), os.path.join(APP_DIR, "price_win.py"), str(PORT)], cwd=APP_DIR)
    except OSError as ex:
        log("price window: " + str(ex))


def _elevated(pid=None):
    """Whether a process (default: this one) runs with administrator rights. None when it cannot be told."""
    import ctypes
    from ctypes import wintypes
    k, a = ctypes.windll.kernel32, ctypes.windll.advapi32
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetCurrentProcess.restype = wintypes.HANDLE
    a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    a.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid) if pid else k.GetCurrentProcess()
    if not h:
        return None
    t = wintypes.HANDLE()
    if not a.OpenProcessToken(h, 0x8, ctypes.byref(t)):
        return True if pid else None        # another process whose token we may not read: it has more rights
    e, n = wintypes.DWORD(), wintypes.DWORD()
    a.GetTokenInformation(t, 20, ctypes.byref(e), 4, ctypes.byref(n))    # TokenElevation
    k.CloseHandle(t)
    return bool(e.value)


def rights_watch():
    """The game (Kakao client) runs as administrator. A helper with normal rights then cannot see the keys
    pressed in the game (Ctrl+Alt on the overlay, F9/F10 on the stat bar). Say so once, with what to do."""
    if sys.platform != "win32" or _elevated():
        return
    while True:
        try:
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="mbcs",
                                 creationflags=0x08000000).stdout
            pids = [int(l.split('","')[1]) for l in out.splitlines() if l.lower().startswith('"pathofexile')]
            if any(_elevated(p) for p in pids):
                msg = ("게임이 관리자 권한으로 실행 중이라 단축키(Ctrl+Alt, F9/F10)가 안 먹힙니다. "
                       "도우미를 종료하고 바로가기를 우클릭 → '관리자 권한으로 실행' 해 주세요.")
                log(msg)
                tray.notify(msg)
                return
        except Exception:
            pass
        time.sleep(30)


def quit_app():
    """End the helper together with the map overlay and the stat bar."""
    for proc in (OVERLAY_PROC, STATBAR_PROC, PRICE_PROC):
        if proc and proc.poll() is None:
            proc.terminate()
    tray.remove()
    os._exit(0)


def restart_app():
    """Start a fresh copy of the helper (same console, same rights) and end this one. The map overlay and the
    stat bar are closed here and opened again by the new copy if they were open."""
    args = [a for a in sys.argv[1:] if a not in ("--overlay", "--statbar", "--no-browser")] + ["--no-browser"]
    for flag, proc in (("--overlay", OVERLAY_PROC), ("--statbar", STATBAR_PROC)):
        if proc and proc.poll() is None:
            args.append(flag)
            proc.terminate()
    if PRICE_PROC and PRICE_PROC.poll() is None:
        PRICE_PROC.terminate()
    # The new copy runs on its own, without a console (pythonw) and detached, so it does not depend on the
    # start.bat window: closing that window, or that window having already gone, cannot stop it.
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([_pythonw(), os.path.join(APP_DIR, "app.py")] + args, cwd=APP_DIR, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    tray.remove()
    os._exit(0)


def open_overlay():
    """Native always-on-top window (overlay_win.py). Browser windows lose 'always on top' over the game."""
    global OVERLAY_PROC
    if OVERLAY_PROC and OVERLAY_PROC.poll() is None:
        OVERLAY_PROC.terminate()  # reopen = bring it back in front at its saved spot
    exe = sys.executable
    if sys.platform == "win32":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            exe = w
    try:
        OVERLAY_PROC = subprocess.Popen([exe, os.path.join(APP_DIR, "overlay_win.py"), str(PORT)], cwd=APP_DIR)
    except OSError:
        webbrowser.open(f"http://127.0.0.1:{PORT}/overlay")


MUTATING = {"load", "new_build", "set_main", "set_level", "equip_item", "apply_supports", "use_skill", "alloc_node", "add_skill"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    lan = False   # True on the phone-view server: read-only pages for other devices on the home network
    LAN_GET = ("/m", "/api/zone", "/api/char/stats", "/zoneimg")

    def do_GET(self):
        path = self.path.split("?")[0]
        if self.lan and path not in self.LAN_GET:
            return self._send(403, {"ok": False, "error": "phone view is read-only"})
        if path == "/m":
            with open(os.path.join(WEB_DIR, "m.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/status":
            return self._send(200, dict({k: STATE[k] for k in ("status", "message", "log", "progress", "pob", "version")},
                                        newer=updates.CHECK["newer"]))
        if path == "/overlay":
            with open(os.path.join(WEB_DIR, "overlay.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/guide":
            with open(os.path.join(WEB_DIR, "guide.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/char/stats":
            try:
                return self._send(200, {"ok": True, "data": char_stats()})
            except Exception as ex:
                return self._send(200, {"ok": False, "error": str(ex)})
        if path == "/api/zone":
            return self._send(200, {"ok": True, "data": zone_payload()})
        if path == "/zoneimg":
            from urllib.parse import parse_qs
            key = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("key", [""])[0]
            p = zone_image_path(key)
            if not p:
                return self._send(404, {"ok": False})
            ctype = {".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}.get(os.path.splitext(p)[1], "image/jpeg")
            with open(p, "rb") as f:
                return self._send(200, f.read(), ctype)
        if path == "/api/checklist":
            p = os.path.join(DATA_DIR, "checklist.json")
            data = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
            return self._send(200, {"ok": True, "data": data})
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if self.lan:
            return self._send(403, {"ok": False, "error": "phone view is read-only"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            req = {}
        try:
            if path == "/api/checklist":
                with open(os.path.join(DATA_DIR, "checklist.json"), "w", encoding="utf-8") as f:
                    json.dump(req.get("data"), f, ensure_ascii=False)
                return self._send(200, {"ok": True})
            if path == "/api/quest/done":
                allm = load_done_all()
                done = allm.setdefault(CHAR["name"] or "", {})
                if req.get("reset"):
                    done.clear()
                elif req.get("id"):
                    if req.get("done"):
                        done[req["id"]] = {"t": int(time.time()), "auto": False}
                    else:
                        done.pop(req["id"], None)
                save_done_all(allm)
                return self._send(200, {"ok": True, "data": done})
            if path == "/api/zone/note":
                notes = load_notes()
                key = req.get("key") or ""
                text = (req.get("text") or "").strip()
                if text:
                    notes[key] = text
                else:
                    notes.pop(key, None)
                with open(ZONE_NOTES, "w", encoding="utf-8") as f:
                    json.dump(notes, f, ensure_ascii=False, indent=1)
                return self._send(200, {"ok": True})
            if path == "/api/zone/image":
                key = req.get("key") or ""
                old = zone_image_path(key)
                if old:
                    os.remove(old)
                url = req.get("dataUrl")
                if url:
                    import base64
                    m = re.match(r"data:image/(png|jpeg|jpg|webp|gif);base64,(.*)$", url, re.S)
                    if not m:
                        return self._send(200, {"ok": False, "error": "이미지 파일만 넣을 수 있습니다."})
                    os.makedirs(ZONE_DIR, exist_ok=True)
                    ext = {"jpeg": ".jpg"}.get(m.group(1), "." + m.group(1))
                    with open(os.path.join(ZONE_DIR, safe_name(key) + ext), "wb") as f:
                        f.write(base64.b64decode(m.group(2)))
                return self._send(200, {"ok": True})
            if path.startswith("/api/x/"):
                name = path[len("/api/x/"):]
                if name == "lan":
                    if "on" in req:
                        cfg = load_config(); cfg["lan"] = bool(req["on"]); save_config(cfg)
                        set_lan(cfg["lan"])
                    ip = features.lan_ip()
                    return self._send(200, {"ok": True, "data": {"on": LAN["server"] is not None, "error": LAN["error"],
                                                               "url": f"http://{ip}:{PORT + 1}/m" if ip else None}})
                if name == "layout":
                    if req.get("rotate"):
                        story.rotate()
                    if req.get("flip"):
                        story.flip()
                    cur = ZONE["current"]
                    return self._send(200, {"ok": True, "data": story.layout_data(cur["id"] if cur else None, ZONE.get("prev"))})
                if name == "campaign_refresh":
                    import campaign
                    campaign.init(DATA_DIR, log, force=True)
                    return self._send(200, {"ok": True})
                if name == "updates":
                    if req.get("check") and STATE["pob"]:
                        updates.check(STATE["pob"])
                    if req.get("reapply") and ENGINE["e"] is not None:
                        updates.apply_overrides(ENGINE["e"], STATE["pob"], DATA_DIR, log)
                        build_changed()
                    return self._send(200, {"ok": True, "data": updates.status()})
                if name == "chat":
                    import chat
                    return self._send(200, {"ok": True, "data": chat.handle(req, ENGINE["e"], load_config, save_config, features)})
                try:
                    return self._send(200, {"ok": True, "data": features.handle(name, req)})
                except KeyError:
                    return self._send(404, {"ok": False, "error": "not found"})
            if path == "/api/quit":
                threading.Timer(0.4, quit_app).start()
                return self._send(200, {"ok": True})
            if path == "/api/restart":
                threading.Timer(0.4, restart_app).start()       # answer first, then restart
                return self._send(200, {"ok": True})
            if path == "/api/statbar/open":
                WATCHER.start()
                open_statbar()
                return self._send(200, {"ok": True})
            if path == "/api/overlay/open":
                WATCHER.start()
                open_overlay()
                return self._send(200, {"ok": True})
            if path == "/api/overlay/topmost":
                on = req.get("on")
                alpha = req.get("alpha")
                threading.Thread(target=zonewatch.set_topmost, args=(OVERLAY_TITLE, None if on is None else bool(on)),
                                 kwargs={"alpha": alpha, "timeout": 2}, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/overlay/config":
                p = (req.get("path") or "").strip().strip('"')
                cfg = load_config()
                if p:
                    found = zonewatch.find_client_log(p)
                    if not found:
                        return self._send(200, {"ok": False, "error": "그 위치에서 Client.txt를 찾지 못했습니다. PoE2 설치 폴더(또는 그 안의 logs 폴더)를 지정해 주세요."})
                    cfg["client_log"] = p
                else:
                    cfg.pop("client_log", None)
                save_config(cfg)
                WATCHER.restart()
                return self._send(200, {"ok": True, "data": {"path": zonewatch.find_client_log(p or None)}})
            if path == "/api/setup":
                if req.get("download"):
                    threading.Thread(target=boot_engine, kwargs={"force_download": True, "branch": req.get("branch")}, daemon=True).start()
                    return self._send(200, {"ok": True})
                p = (req.get("path") or "").strip().strip('"')
                if not locate_pob(p)[0]:
                    return self._send(200, {"ok": False, "error": "이 폴더에서 Path of Building 2를 찾지 못했습니다."})
                cfg = load_config(); cfg["pob_path"] = p; save_config(cfg)
                threading.Thread(target=boot_engine, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/call":
                if STATE["status"] != "ready":
                    return self._send(200, {"ok": False, "error": "엔진이 아직 준비되지 않았습니다."})
                cmd = req.pop("cmd")
                if cmd in ("compare_item", "equip_item") and not req.get("text", "").lstrip().startswith(("Item Class:", "Rarity:")):
                    req["text"] = gamedata.item_to_en(req.get("text", ""))["text"]   # Korean item text
                if cmd in ("load", "new_build"):   # a real build was chosen: stop following the log level
                    cfg = load_config()
                    if cfg.pop("follow_level", None):
                        save_config(cfg)
                if cmd == "load":
                    req["code"] = fetch_build_code(req.get("code", ""))
                t = time.time()
                data = ENGINE["e"].call(cmd, **req)
                if cmd in MUTATING or cmd in ("optimize_tree", "tree_undo"):
                    STATE["build_version"] = STATE.get("build_version", 0) + 1  # stat bar recomputes
                if cmd in MUTATING:
                    remember_build()
                if cmd in MUTATING or cmd in ("optimize_tree", "tree_undo"):
                    features.save_char_build()
                return self._send(200, {"ok": True, "data": data, "ms": int((time.time() - t) * 1000)})
            self._send(404, {"ok": False, "error": "not found"})
        except Exception as ex:
            tr = getattr(ex, "trace", None) or traceback.format_exc()
            print(tr, flush=True)
            self._send(200, {"ok": False, "error": str(ex)})


def build_changed():
    STATE["build_version"] = STATE.get("build_version", 0) + 1
    remember_build()
    features.save_char_build()


LAN = {"server": None, "error": None}


class LanHandler(Handler):
    lan = True


def set_lan(on):
    """Phone view: a second, read-only server other devices on the same Wi-Fi can open."""
    if on and LAN["server"] is None:
        try:
            LAN["server"] = ThreadingHTTPServer(("0.0.0.0", PORT + 1), LanHandler)
            threading.Thread(target=LAN["server"].serve_forever, daemon=True).start()
            LAN["error"] = None
        except Exception as ex:
            LAN["server"], LAN["error"] = None, str(ex)
    elif not on and LAN["server"] is not None:
        srv, LAN["server"] = LAN["server"], None
        threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()


def open_window(url):
    if sys.platform == "win32":
        for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
            if os.path.exists(exe):
                try:
                    subprocess.Popen([exe, f"--app={url}", "--window-size=1400,900"])
                    return
                except Exception:
                    pass
    webbrowser.open(url)


def main():
    restarting = os.path.exists(os.path.join(DATA_DIR, "restart_flags.json")) or "--no-browser" in sys.argv
    if not restarting:      # already running (started twice): just show its window
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/status", timeout=2) as r:
                if r.status == 200:
                    open_window(f"http://127.0.0.1:{PORT}/")
                    return
        except Exception:
            pass
    try:        # options left by a restart (see restart_app)
        p = os.path.join(DATA_DIR, "restart_flags.json")
        with open(p, encoding="utf-8") as f:
            sys.argv += [x for x in json.load(f) if x in ("--overlay", "--statbar", "--no-browser")]
        os.remove(p)
    except Exception:
        pass
    for attempt in range(40):       # after a restart the previous copy may still hold the port for a moment
        try:
            server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            break
        except OSError:
            if attempt == 39:
                raise
            time.sleep(0.5)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"PoE2 빌드 도우미: {url}  (끄기: 도우미 화면 오른쪽 위 '종료')", flush=True)
    features.init(engine=lambda: ENGINE["e"] if STATE["status"] == "ready" else None, char=CHAR, zone=ZONE,
                  area_info=area_info, char_stats=char_stats, data_dir=DATA_DIR,
                  load_config=load_config, save_config=save_config, fetch_code=fetch_build_code,
                  build_changed=build_changed, done=load_done, build_version=lambda: STATE.get("build_version", 0))
    story.init(char=CHAR, data_dir=DATA_DIR, log=log, area_info=area_info, done=load_done, build_version=lambda: STATE.get("build_version", 0),
               engine=lambda: ENGINE["e"] if STATE["status"] == "ready" else None)
    if load_config().get("lan"):
        set_lan(True)
    threading.Thread(target=boot_engine, daemon=True).start()
    WATCHER.start()
    def _open_log():
        p = os.path.join(DATA_DIR, "app.log")
        if os.path.exists(p):
            os.startfile(p)

    def _with_watch(fn):
        def go():
            WATCHER.start()
            fn()
        return go

    tray.start("PoE2 빌드 도우미", [
        ("도우미 화면 열기", lambda: open_window(url)),
        ("맵 안내 창 열기 / 다시 열기", _with_watch(open_overlay)),
        ("상태바 열기 / 다시 열기", _with_watch(open_statbar)),
        None,
        ("로그 보기", _open_log),
        ("재시작", restart_app),
        ("종료", quit_app),
    ], default=lambda: open_window(url),
        notice=None if "--no-browser" in sys.argv else "작업 표시줄 오른쪽 아래 아이콘을 우클릭하면 메뉴(창 열기·재시작·종료)가 나옵니다.")
    threading.Thread(target=rights_watch, daemon=True).start()
    if "--overlay" in sys.argv:
        threading.Timer(1.5, open_overlay).start()
    if "--statbar" in sys.argv:
        threading.Timer(1.5, open_statbar).start()
    if sys.platform == "win32":
        threading.Timer(2.0, open_pricewin).start()     # stays hidden until an item is copied
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, open_window, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
