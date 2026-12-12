"""Zone overlay support: follows Path of Exile 2's Client.txt to know which area you just entered.

Only the game's own log file is read (the same file trade/overlay tools use). Nothing in the game's
memory or files is touched or changed.
"""
import os, re, sys, threading, time

# "Generating level 12 area "G1_4" with seed 123" is written in every client language.
AREA_RE = re.compile(rb'Generating level (\d+) area "([^"]+)"')
# The area's display name in the client's language comes right after: "[SCENE] Set Source [강둑]"
# Character lines the Korean client writes (system messages start with "] : "):
#   ": 캐릭터이름(레인저) 님이 3레벨이 되었습니다."
#   ": 캐릭터이름 님이 [Resistances|냉기] 저항 +10%을(를) 획득했습니다."   <- a quest reward was received
LEVEL_PAT = r'\] : ([^\s(]+)(?:\(([^)\r\n]*)\))? 님이 (\d+)레벨이 되었습니다'
GOT_PAT = r'\] : ([^\s(]+) 님이 ([^\r\n]+?)을\(를\) 획득했습니다'
# Party members' level-ups are written too ("동료(듀얼리스트) 님이 15레벨이 되었습니다."). Only other players get
# "님이 지역에 들어왔습니다 / 지역에서 나갔습니다" lines, so a name seen there is not the player's own character.
OTHER_RE = re.compile(r'\] : ([^\s(]+) 님이 지역에(?:서 나갔| 들어왔)습니다'.encode('utf-8'))
EVENT_RE = re.compile(('Generating level (\\d+) area "([^"]+)"|\\[SCENE\\] Set Source \\[([^\\]\\r\\n]*)\\]|'
                       + LEVEL_PAT + '|' + GOT_PAT).encode('utf-8'))
# Main log first: the Kakao Games (Korea) client writes KakaoClient.txt; LatestClient.txt only holds
# the start-up of the current session.
LOG_NAMES = ("KakaoClient.txt", "Client.txt", "LatestClient.txt")
GAME_DIRS = ("Path of Exile 2", "Path of Exile2")
PUBLISHER_DIRS = ("Kakaogames", "Daum Games", "Games", "Grinding Gear Games")


def _steam_libraries():
    roots = []
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        if os.environ.get(env):
            roots.append(os.path.join(os.environ[env], "Steam"))
    libs = []
    for root in roots:
        root = os.path.normpath(root)
        if root not in libs:
            libs.append(root)
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                    if p not in libs:
                        libs.append(p)
        except OSError:
            pass
    return libs


def candidate_log_dirs():
    c = []
    for lib in _steam_libraries():
        for g in GAME_DIRS:
            c.append(os.path.join(lib, "steamapps", "common", g, "logs"))
    roots = [os.environ[e] for e in ("PROGRAMFILES(X86)", "PROGRAMFILES") if os.environ.get(e)]
    roots += [f"{d}:\\" for d in "CDEFG"]
    for root in roots:
        for pub in PUBLISHER_DIRS:
            for g in GAME_DIRS:
                c.append(os.path.join(root, pub, g, "logs"))
        for g in GAME_DIRS:
            c.append(os.path.join(root, g, "logs"))
    return c


def _main_log_in(d):
    for n in LOG_NAMES:
        q = os.path.join(d, n)
        if os.path.isfile(q):
            return q
    return None


def find_client_log(configured=None):
    if configured:
        p = configured.strip().strip('"')
        if os.path.isfile(p):
            return p
        if os.path.isdir(p):
            for sub in ("logs", ""):
                q = _main_log_in(os.path.join(p, sub))
                if q:
                    return q
        return None
    found = [q for q in (_main_log_in(d) for d in candidate_log_dirs()) if q]
    if not found:
        return None
    return max(found, key=os.path.getmtime)  # the install the game wrote to most recently


# taken and refunded passives, in the order they happened
PASSIVE_RE = re.compile(rb"Successfully (un)?allocated passive skill id: (\S+), name: ([^\r\n]+)")
# passive skill points handed out by quests (not the weapon-set points, which come in their own line)
POINTS_RE = re.compile(r"^\S+ \S+ (\d+) [^\r\n]*?(?:패시브 스킬 포인트 (\d+)포인트를 획득|"
                       r"(?:gained|received) (\d+) Passive Skill Points?)".encode("utf-8"), re.M)


class ZoneWatcher:
    def __init__(self, on_zone, get_path, on_scene=None, on_event=None):
        self.on_zone = on_zone          # callback(area_id, area_level, when)
        self.on_event = on_event        # callback(kind, dict, live): "level" / "got" character lines
        self.on_scene = on_scene        # callback(localised area name), first one after each area
        self.get_path = get_path        # () -> configured path or None
        self.path = None
        self.status = "stopped"
        self.error = None
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def restart(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.path = None
        self.start()

    def _emit(self, data, live):
        others = self.__dict__.setdefault("others", set())   # other players' names (party members)
        for m in OTHER_RE.finditer(data):
            n = m.group(1).decode("utf-8", "replace")
            if n not in others:
                others.add(n)
                if self.on_event:
                    self.on_event("other", {"name": n}, live)
        mine = lambda b: b.decode("utf-8", "replace") not in others
        if self.on_event:   # passive points allocated in game (the log names the node)
            for m in PASSIVE_RE.finditer(data):
                self.on_event("passive", {"id": m.group(2).decode("utf-8", "replace"),
                                          "node": m.group(3).decode("utf-8", "replace").strip(),
                                          "remove": bool(m.group(1))}, live)
            # quest passive points: the line names no character, so it goes to the last one that levelled
            levels = [(m.start(), m.group(4)) for m in EVENT_RE.finditer(data) if m.group(6) is not None and mine(m.group(4))]
            areas = [(m.start(), m.group(2)) for m in EVENT_RE.finditer(data) if m.group(2) is not None]
            for m in POINTS_RE.finditer(data):
                who = getattr(self, "_last_char", None)
                for at, name in levels:
                    if at < m.start():
                        who = name.decode("utf-8", "replace")
                zone = getattr(self, "_last_area", None)       # the area the quest was handed in at
                for at, a in areas:
                    if at < m.start():
                        zone = a.decode("utf-8", "replace")
                self.on_event("points", {"key": m.group(1).decode(), "n": int(m.group(2) or m.group(3)),
                                         "who": who, "zone": zone}, live)
            if levels:
                self._last_char = levels[-1][1].decode("utf-8", "replace")
            if areas:
                self._last_area = areas[-1][1].decode("utf-8", "replace")
        for m in EVENT_RE.finditer(data):
            if m.group(2) is not None:
                self._named = False
                self.on_zone(m.group(2).decode("utf-8", "replace"), int(m.group(1)), time.time() if live else None)
            elif m.group(6) is not None:
                if self.on_event and mine(m.group(4)):
                    self.on_event("level", {"name": m.group(4).decode("utf-8", "replace"),
                                            "cls": (m.group(5) or b"").decode("utf-8", "replace"),
                                            "level": int(m.group(6))}, live)
            elif m.group(8) is not None:
                if self.on_event and mine(m.group(7)):
                    self.on_event("got", {"name": m.group(7).decode("utf-8", "replace"),
                                          "text": m.group(8).decode("utf-8", "replace").strip()}, live)
            elif m.group(3) is not None and self.on_scene and not getattr(self, "_named", True):
                name = m.group(3).decode("utf-8", "replace").strip()
                if name and not name.startswith("("):
                    self._named = True
                    self.on_scene(name)

    def _run(self):
        pos = None
        while not self._stop.is_set():
            try:
                if not self.path or not os.path.isfile(self.path):
                    self.path = find_client_log(self.get_path())
                    pos = None
                    if not self.path:
                        self.status, self.error = "no_log", None
                        self._stop.wait(5)
                        continue
                size = os.path.getsize(self.path)
                if pos is None:
                    # show the zone the player is in right now: last area line near the end of the log
                    start = max(0, size - 512 * 1024)
                    with open(self.path, "rb") as f:
                        f.seek(start)
                        tail = f.read()
                    # replay from the first area in the tail: recent zones, character level and any
                    # quest rewards received while the helper was closed
                    first = AREA_RE.search(tail)
                    if first:
                        self._emit(tail[first.start():], live=False)
                    pos = size
                elif size < pos:
                    pos = 0  # log was cleared/rotated
                elif size > pos:
                    with open(self.path, "rb") as f:
                        f.seek(pos)
                        chunk = f.read(size - pos)
                    nl = chunk.rfind(b"\n")
                    if nl >= 0:
                        self._emit(chunk[:nl + 1], live=True)
                        pos += nl + 1
                self.status, self.error = "watching", None
            except Exception as ex:  # file locked, removed, etc.: keep trying
                self.status, self.error = "error", str(ex)
                self.path = None
            self._stop.wait(0.5)


def set_topmost(title_part, on=True, timeout=8.0, alpha=None):
    """Keep the overlay window above the game (works when the game runs in windowed/borderless mode).
    alpha (0-255) makes the window see-through."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    # Without argtypes ctypes passes -1 as a 32-bit int, which on 64-bit Windows is not HWND_TOPMOST
    # and SetWindowPos silently does nothing.
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
    HWND_TOPMOST, HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    deadline = time.time() + timeout
    while time.time() < deadline:
        hits = []

        def cb(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if title_part in buf.value:
                        hits.append(hwnd)
            return True

        user32.EnumWindows(EnumProc(cb), 0)
        for h in hits:
            if on is not None:
                user32.SetWindowPos(h, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0,
                                    SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            if alpha is not None:
                GWL_EXSTYLE, WS_EX_LAYERED, LWA_ALPHA = -20, 0x80000, 0x2
                user32.GetWindowLongW.restype = ctypes.c_long
                style = user32.GetWindowLongW(h, GWL_EXSTYLE)
                user32.SetWindowLongW(h, GWL_EXSTYLE, style | WS_EX_LAYERED)
                user32.SetLayeredWindowAttributes(h, 0, max(40, min(255, int(alpha))), LWA_ALPHA)
        if hits:
            return True
        time.sleep(0.3)
    return False


def screen_width():
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.user32.GetSystemMetrics(0)
    return 1920
