"""One-line stat bar (level, Str/Dex/Int, resistances, life/mana) shown above the experience bar,
plus optional debuff detection from the screen.

- Level comes from the game's log (via the helper). Attributes/resistances are the helper's loaded
  PoB2 build computed at that level with the quest rewards this character received.
- Debuff detection only takes screenshots of the top-left buff/debuff area (like any screen recorder)
  and looks for icons you registered yourself. It never touches the game's memory, files or network.

Run: pythonw statbar_win.py [port]
"""
import json, os, sys, threading, time, urllib.request
import tkinter as tk

import glass
import keyhook
from tkinter import font as tkfont

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    try:  # real pixels, so screen captures and window positions use the same coordinates
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

try:
    import numpy as np
    from PIL import Image, ImageGrab, ImageTk
    HAVE_IMG = True
except Exception:  # pillow/numpy missing: stat bar still works, debuff detection is off
    HAVE_IMG = False

if sys.stderr is None or sys.stdout is None:  # pythonw: keep errors somewhere readable
    try:
        _log = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "statbar_error.log"),
                    "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stderr or _log
        sys.stdout = sys.stdout or _log
    except OSError:
        pass

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("POE2HELPER_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
POS_FILE = os.path.join(DATA_DIR, "statbar_window.json")
DEBUFF_DIR = os.path.join(DATA_DIR, "debuffs")
DEBUFF_CFG = os.path.join(DEBUFF_DIR, "debuffs.json")
ACTUAL_FILE = os.path.join(DATA_DIR, "char_actual.json")   # values read from the character panel (F9)
VK = {f"F{i}": 0x6F + i for i in range(1, 13)}

BG, LINE, TEXT, MUTED, GOLD2 = "#0f0d0b", "#3a3125", "#e8e0d2", "#8f8574", "#e6c47e"
RED, GREEN = "#ff6b57", "#7cbf6a"
RES = [("fire", "FireResist", "화", "#ff8a5c"), ("cold", "ColdResist", "냉", "#7cc4f2"),
       ("lightning", "LightningResist", "번", "#f2dc63"), ("chaos", "ChaosResist", "카", "#cf8ae6")]
RES_KO = {"fire": "화염 저항", "cold": "냉기 저항", "lightning": "번개 저항", "chaos": "카오스 저항",
          "ele": "모든 원소 저항"}
MAX_RES = 75


def dbg(msg):
    try:
        with open(os.path.join(DATA_DIR, "statbar_debug.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + str(msg) + "\n")
    except OSError:
        pass


def api(path, timeout=10):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post(path, body, timeout=10):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def load_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(p, d):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def win_flags(hwnd):
    """Always on top, and left out of screen captures (so the debuff scan never sees our own windows)."""
    if sys.platform != "win32" or not hwnd:
        return
    u = ctypes.windll.user32
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)


def exclude_from_capture(hwnd):
    if sys.platform == "win32" and hwnd:
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), 0x11)  # WDA_EXCLUDEFROMCAPTURE
        except Exception:
            pass


def hwnd_of(widget):
    if sys.platform != "win32":
        return None
    return ctypes.windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()


# ---------------------------------------------------------------------------
# Debuff icon matching (normalised cross-correlation, FFT based)
# ---------------------------------------------------------------------------
def _box_sum(a, h, w):
    c = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return c[h:, w:] - c[:-h, w:] - c[h:, :-w] + c[:-h, :-w]


def match_score(img, tpl):
    """Best match (-1..1) of template tpl (h,w,3) inside img (H,W,3), float32 arrays."""
    H, W = img.shape[:2]
    h, w = tpl.shape[:2]
    if h > H or w > W or h < 4 or w < 4:
        return 0.0
    n = h * w
    s = (H + h - 1, W + w - 1)
    total = None
    for c in range(3):
        I = img[:, :, c]
        T = tpl[:, :, c] - tpl[:, :, c].mean()
        nt = float(np.sqrt((T * T).sum()))
        full = np.fft.irfft2(np.fft.rfft2(I, s) * np.fft.rfft2(T[::-1, ::-1], s), s)
        corr = full[h - 1:H, w - 1:W]
        si = _box_sum(I, h, w)
        sq = _box_sum(I * I, h, w)
        var = np.maximum(sq - si * si / n, 0)
        den = np.sqrt(var) * nt
        ncc = np.where(den > 1e-3, corr / np.maximum(den, 1e-3), 0)
        total = ncc if total is None else total + ncc
    return float(total.max() / 3)


class DebuffWatch:
    """Grabs the buff/debuff area a few times a second and reports which registered icons are on it."""

    def __init__(self):
        self.cfg = load_json(DEBUFF_CFG, {})
        self.cfg.setdefault("items", [])
        self.cfg.setdefault("enabled", True)
        self.frames = []          # recent captures (for registering an icon after the fact)
        self.active = {}          # name -> last time seen
        self.scores = {}
        self.tpls = {}
        self.lock = threading.Lock()
        self._load_tpls()
        threading.Thread(target=self._run, daemon=True).start()

    def region(self):
        r = self.cfg.get("region")
        if r:
            return tuple(r)
        sw, sh = ImageGrab.grab().size if not hasattr(self, "_size") else self._size
        self._size = (sw, sh)
        return (0, 0, int(sw * 0.42), int(sh * 0.17))

    def _load_tpls(self):
        t = {}
        for it in self.cfg["items"]:
            try:
                t[it["name"]] = np.asarray(Image.open(os.path.join(DEBUFF_DIR, it["file"])).convert("RGB"),
                                           dtype=np.float32)
            except Exception:
                pass
        self.tpls = t

    def save(self):
        save_json(DEBUFF_CFG, self.cfg)
        self._load_tpls()

    def _run(self):
        while True:
            t0 = time.time()
            try:
                im = ImageGrab.grab(bbox=self.region())
                with self.lock:
                    self.frames.append((t0, im))
                    self.frames = self.frames[-50:]   # ~20 seconds
                if self.cfg.get("enabled") and self.tpls:
                    arr = np.asarray(im.convert("RGB"), dtype=np.float32)
                    for it in self.cfg["items"]:
                        tp = self.tpls.get(it["name"])
                        if tp is None:
                            continue
                        sc = match_score(arr, tp)
                        self.scores[it["name"]] = sc
                        if sc >= float(it.get("thr", 0.8)):
                            self.active[it["name"]] = t0
            except Exception:
                pass
            time.sleep(max(0.05, 0.4 - (time.time() - t0)))

    def current(self):
        now = time.time()
        return [it for it in self.cfg["items"] if now - self.active.get(it["name"], 0) < 0.9]


# ---------------------------------------------------------------------------
# Stat bar window
# ---------------------------------------------------------------------------
class StatBar:
    def __init__(self):
        self.root = r = tk.Tk()
        r.title("PoE2 상태바")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=LINE)
        self.pos = load_json(POS_FILE, {})
        fam = "맑은 고딕" if "맑은 고딕" in tkfont.families() else "Malgun Gothic"
        size = int(self.pos.get("size", 11))
        self.f = (fam, size, "bold")
        self.fs = (fam, max(8, size - 3), "bold")
        self.inner = tk.Frame(r, bg=BG)
        self.inner.pack(padx=1, pady=1)
        self.row = tk.Frame(self.inner, bg=BG)
        self.row.pack(padx=8, pady=2)
        self.data = None
        self.err = "빌드 도우미에 연결 중..."
        self.watch = DebuffWatch() if HAVE_IMG else None
        self.menu = tk.Menu(r, tearoff=0)
        self._build_menu()
        for w in (r, self.inner, self.row):
            self._bind(w)
        self.notice = None
        dbg(f"start img={HAVE_IMG} exe={sys.executable} user_site={__import__('site').ENABLE_USER_SITE}")
        # only the background takes the transparency setting; the text stays solid
        self.glass = glass.Glass(r, BG, (BG,), self.pos.get("alpha", 0.85), bind=self._bind, title="PoE2 상태바")
        self.render()
        threading.Thread(target=self._hotkey_thread, daemon=True).start()
        r.after(80, self._place)
        r.after(200, self.poll)
        r.after(400, self.tick)
        r.after(1000, self.keep_on_top)
        self.hidden, self.user_hidden, self.game_seen, self.away_since, self._ck = False, False, False, None, {}
        self.auto_hide = load_json(os.path.join(DATA_DIR, "overlay_window.json"), {}).get("auto_hide", True)
        r.after(600, self.away_watch)
        keyhook.start()

    # ----- hide while another program is in front of the game (same rule and keys as the map overlay) -----
    # Ctrl+Alt+H: hide/show   Ctrl+Alt+T: auto-hide on/off. Keys are only looked at, never sent or taken.
    def away_watch(self):
        try:
            if sys.platform != "win32":
                return
            u = ctypes.windll.user32
            down = keyhook.down       # keys seen through a watch-only hook (the game hides them otherwise)
            held = down(0x11) and down(0x12)
            if held != getattr(self, "_held", False):       # Ctrl+Alt held: the bar takes clicks even when locked
                self._held = held
                self.apply_lock()
                self.root.configure(bg=GOLD2 if held and self.pos.get("locked") else LINE)
            if held:
                for vk in (0x48, 0x54):
                    d = down(vk)
                    if d and not self._ck.get(vk):
                        if vk == 0x48:
                            self.user_hidden = not self.user_hidden
                        else:
                            self.auto_hide = not self.auto_hide
                    self._ck[vk] = d
            else:
                self._ck.clear()
            u.GetForegroundWindow.restype = wintypes.HWND
            h = u.GetForegroundWindow()
            title, pid = "", wintypes.DWORD()
            if h:
                buf = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(wintypes.HWND(h), buf, 256)
                title = buf.value
                u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
            in_game = "Path of Exile" in title
            if in_game:
                self.game_seen = True
            if in_game or not h or pid.value == os.getpid() or title in ("PoE2 맵 안내", "PoE2 상태바"):
                self.away_since = None
            elif self.away_since is None:
                self.away_since = time.time()
            away = self.auto_hide and self.game_seen and self.away_since is not None and time.time() - self.away_since > 0.25
            hide = self.user_hidden or away
            if hide != self.hidden:
                self.hidden = hide
                if hide:
                    self.root.withdraw()
                else:
                    self.root.deiconify()
                    win_flags(getattr(self, "hwnd", None))
        except Exception:
            pass
        finally:
            self.root.after(100, self.away_watch)

    # ----- window plumbing -----
    def _bind(self, w):
        w.bind("<ButtonPress-1>", self._drag_start)
        w.bind("<B1-Motion>", self._drag_move)
        w.bind("<ButtonRelease-1>", lambda e: self._save_pos())
        w.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        w.bind("<Double-Button-1>", lambda e: self.read_panel())  # works even when the game blocks F9

    def _place(self):
        self.root.update_idletasks()
        if "x" in self.pos:
            x, y = self.pos["x"], self.pos["y"]
        else:  # centred just above the experience bar
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            x = (sw - self.root.winfo_reqwidth()) // 2
            y = sh - int(sh * 0.052) - self.root.winfo_reqheight()
        self.root.geometry(f"+{x}+{y}")
        self.hwnd = hwnd_of(self.root)
        win_flags(self.hwnd)
        exclude_from_capture(self.hwnd)
        self.apply_lock()

    def keep_on_top(self):
        try:
            if self.hidden:
                return
            self.root.attributes("-topmost", True)
            win_flags(getattr(self, "hwnd", None))
        finally:
            self.root.after(1000, self.keep_on_top)

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _save_pos(self):
        if self.hidden:
            return
        self.pos.update(x=self.root.winfo_x(), y=self.root.winfo_y())
        save_json(POS_FILE, self.pos)

    def _build_menu(self):
        m = self.menu
        m.delete(0, "end")
        if self.watch:
            m.add_command(label=f"게임 캐릭터 창 읽기 (C창을 연 상태에서 · {self.pos.get('hotkey', 'F9')} / 더블클릭)",
                          command=self.read_panel)
            m.add_command(label="게임 값 지우기 (빌드 계산으로)", command=self.clear_actual)
            m.add_separator()
            m.add_command(label="디버프 아이콘 등록... (최근 20초 화면에서)", command=self.open_learn)
            m.add_command(label="등록한 디버프 관리...", command=self.open_manage)
            on = self.watch.cfg.get("enabled")
            m.add_command(label=("디버프 감지 끄기" if on else "디버프 감지 켜기"), command=self.toggle_watch)
        else:
            m.add_command(label="디버프 감지: pillow/numpy 설치 필요", state="disabled")
        m.add_separator()
        lk = self.pos.get("lock_key", "F10")
        m.add_command(label=f"위치 고정 · 클릭 통과 ({lk})", command=self.toggle_lock)
        m.add_separator()
        m.add_command(label="글자 크게", command=lambda: self.resize(1))
        m.add_command(label="글자 작게", command=lambda: self.resize(-1))
        m.add_command(label="배경 투명도 바꾸기 (85→50→0→100%)", command=self.cycle_alpha)
        m.add_command(label="위치 처음으로", command=self.reset_pos)
        m.add_separator()
        m.add_command(label="장비 등록 모드 켜기/끄기 (낀 장비에 Ctrl+C)",
                      command=lambda: self.gear_mode(not getattr(self, "gear", 0)))
        m.add_separator()
        m.add_command(label="닫기", command=self.root.destroy)

    def clear_actual(self):
        name = ((self.data or {}).get("char") or {}).get("name") or ""
        allv = load_json(ACTUAL_FILE, {})
        allv.pop(name, None)
        save_json(ACTUAL_FILE, allv)
        self.render()

    def toggle_watch(self):
        self.watch.cfg["enabled"] = not self.watch.cfg.get("enabled")
        self.watch.save()
        self._build_menu()

    def resize(self, d):
        self.pos["size"] = max(8, min(20, int(self.pos.get("size", 11)) + d))
        save_json(POS_FILE, self.pos)
        size = self.pos["size"]
        self.f = (self.f[0], size, "bold")
        self.fs = (self.f[0], max(8, size - 3), "bold")
        self.render()

    def cycle_alpha(self):
        seq = [0.85, 0.5, 0.0, 1.0]       # background only; the text stays solid
        cur = self.pos.get("alpha", 0.85)
        self.pos["alpha"] = seq[(seq.index(cur) + 1) % len(seq)] if cur in seq else 0.85
        self.glass.set_alpha(self.pos["alpha"])
        self.flash(f"배경 투명도: 배경 {round(self.pos['alpha'] * 100)}%", 2)
        save_json(POS_FILE, self.pos)

    def reset_pos(self):
        self.pos.pop("x", None)
        self.pos.pop("y", None)
        save_json(POS_FILE, self.pos)
        self._place()

    # ----- F9: read the character panel -----
    def _hotkey_thread(self):
        """Low-level keyboard hook: sees F9/F10 even while the game is in front (the game swallows
        normal hotkeys). It only watches; every key still goes on to the game unchanged."""
        if sys.platform != "win32":
            return
        u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        u.SetWindowsHookExW.restype = ctypes.c_void_p
        u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        u.CallNextHookEx.restype = LRESULT
        k.GetModuleHandleW.restype = wintypes.HMODULE
        read_vk = VK.get(self.pos.get("hotkey", "F9"), 0x78)
        lock_vk = VK.get(self.pos.get("lock_key", "F10"), 0x79)

        def proc(code, wparam, lparam):
            if code == 0 and wparam in (0x100, 0x104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                self._key_events = getattr(self, "_key_events", 0) + 1
                vk = ctypes.cast(lparam, ctypes.POINTER(wintypes.DWORD))[0]
                if vk in (read_vk, lock_vk):
                    self._key(vk == lock_vk)
            return u.CallNextHookEx(None, code, wparam, lparam)

        self._hook_proc = HOOKPROC(proc)  # keep a reference: it is called from Windows
        u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        u.GetForegroundWindow.restype = wintypes.HWND

        def install(old):
            # Windows asks the newest keyboard hook first; a game that installs its own hook later and
            # does not pass keys on would hide them from us, so ours is put back on top every few seconds.
            new = u.SetWindowsHookExW(13, self._hook_proc, k.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
            if new and old:
                u.UnhookWindowsHookEx(old)
            return new or old

        hook = install(None)
        dbg(f"keyboard hook {'ok' if hook else 'failed ' + str(ctypes.get_last_error())}")
        u.SetTimer(None, 0, 3000, None)
        self._key_events = 0
        last_seen, msg = 0, wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113:  # WM_TIMER
                hook = install(hook)

    def _key(self, lock):
        now = time.time()
        if now - getattr(self, "_last_key", 0) < 0.35:  # auto-repeat / double events
            return
        self._last_key = now
        dbg("key lock" if lock else "key read")
        self.root.after(0, self.toggle_lock if lock else self.read_panel)

    # ----- lock: clicks go through the bar to the game -----
    def apply_lock(self):
        if sys.platform != "win32" or not getattr(self, "hwnd", None):
            return
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20
        st = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE) | WS_EX_LAYERED
        through = self.pos.get("locked") and not getattr(self, "_held", False)
        st = (st | WS_EX_TRANSPARENT) if through else (st & ~WS_EX_TRANSPARENT)
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, st)
        if hasattr(self, "glass"):
            self.glass.set_pass(through)

    def toggle_lock(self):
        self.pos["locked"] = not self.pos.get("locked")
        save_json(POS_FILE, self.pos)
        self.apply_lock()
        self._build_menu()
        lk = self.pos.get("lock_key", "F10")
        self.flash(f"위치 고정 · 클릭 통과 (맵 안내 창을 한 번 누른 뒤 {lk}로 해제)" if self.pos.get("locked")
                   else f"고정 해제 ({lk}로 다시 고정)", 4)

    def flash(self, text, secs=4):
        self.notice = (text, time.time() + secs)
        self.render()
        self.root.after(int(secs * 1000) + 50, self.render)

    def read_panel(self):
        if getattr(self, "_reading", False):
            return
        self._reading = True
        self.flash("캐릭터 창 읽는 중...", 10)

        def work():
            # Windows OCR runs in its own short-lived process (it can hang inside this Tk app's threads)
            import subprocess
            res_file = os.path.join(DATA_DIR, "ocr_result.json")
            try:
                os.remove(res_file)
            except OSError:
                pass
            try:
                cp = subprocess.run([sys.executable, os.path.join(APP_DIR, "charocr.py"), "--out", DATA_DIR],
                                    timeout=30, creationflags=0x08000000 if sys.platform == "win32" else 0,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
                res = load_json(res_file, None)
                if res is None:
                    dbg(f"ocr process rc={cp.returncode} out={cp.stdout[-800:]!r}")
                    res = {"error": "OCR 결과가 없습니다"}
            except subprocess.TimeoutExpired:
                res = {"error": "OCR 시간 초과"}
            except Exception as ex:
                res = {"error": str(ex)}
            vals, err = res.get("vals") or {}, res.get("error")
            dbg(f"ocr done {vals} {err}")
            self.root.after(0, lambda: self._panel_done(vals, err))
        threading.Thread(target=work, daemon=True).start()

    def _panel_done(self, vals, err):
        self._reading = False
        useful = [k for k in vals if k != "level"]
        if err or len(useful) < 3:
            return self.flash(err or "캐릭터 창(C)을 연 상태에서 더블클릭해 주세요 (수치를 못 찾음)", 5)
        name = ((self.data or {}).get("char") or {}).get("name") or ""
        allv = load_json(ACTUAL_FILE, {})
        allv[name] = {**vals, "t": time.time(), "logLevel": ((self.data or {}).get("char") or {}).get("level")}
        save_json(ACTUAL_FILE, allv)
        self.flash(f"게임 값 반영: {len(useful)}개 항목", 3)

    def actual(self):
        name = ((self.data or {}).get("char") or {}).get("name") or ""
        return load_json(ACTUAL_FILE, {}).get(name)

    # ----- data -----
    def poll(self):
        def work():
            try:
                res = api("/api/char/stats")
                try:        # the next passive to take, if a point is waiting
                    lv = post("/api/x/live", {}).get("data") or {}
                    g = lv.get("guide") or []
                    self.passive = next((x for x in g if x.get("kind") == "passive"), None)
                    self.gear = lv.get("gear") or 0
                except Exception:
                    pass
                d, err = (res.get("data"), None) if res.get("ok") else (None, res.get("error"))
                if res.get("ok") and not d:
                    err = "빌드 계산 엔진 준비 중..."
            except Exception:
                d, err = None, "빌드 도우미가 꺼져 있습니다"
            self.root.after(0, lambda: self._got(d, err))
        threading.Thread(target=work, daemon=True).start()

    def _got(self, d, err):
        if err == "빌드 도우미가 꺼져 있습니다":
            if time.time() - getattr(self, "last_ok", time.time()) > 60:
                os._exit(0)         # the helper is gone (not just restarting): do not stay behind on its own
        else:
            self.last_ok = time.time()
        if d:
            self.data, self.err = d, None
        elif not self.data:
            self.err = err
        self.render()
        self.root.after(2000, self.poll)

    def tick(self):
        # redraw when the set of detected debuffs changes
        cur = tuple(it["name"] for it in self.watch.current()) if self.watch else ()
        if cur != getattr(self, "_last_debuffs", ()):
            self._last_debuffs = cur
            self.render()
        self.root.after(300, self.tick)

    def _seg(self, text, fg=TEXT, font=None):
        l = glass.OLabel(self.row, text=text, fg=fg, bg=BG, font=font or self.f, padx=0, pady=0)
        l.pack(side="left")
        self._bind(l)
        return l

    def _sep(self):
        self._seg("  │  ", LINE)

    def render(self):
        self._render()
        if hasattr(self, "glass"):
            self.glass.recolor()
        if "x" not in self.pos and hasattr(self, "hwnd"):
            self.root.after_idle(self._recentre)

    def _recentre(self):
        # keep the bar centred above the experience bar until the user drags it somewhere
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = (sw - self.root.winfo_reqwidth()) // 2
        y = sh - int(sh * 0.052) - self.root.winfo_reqheight()
        self.root.geometry(f"+{x}+{y}")

    def _render(self):
        for w in self.row.winfo_children():
            w.destroy()
        if not self.data:
            if self.notice and time.time() < self.notice[1]:
                self._seg(self.notice[0] + "   ", GOLD2, self.fs)
            self._seg(self.err or "준비 중...", MUTED, self.fs)
            self._seg("   (우클릭: 메뉴)", MUTED, self.fs)
            return
        s = dict(self.data.get("stats") or {})
        ch = self.data.get("char") or {}
        act = self.actual()
        if act:
            s.update({k: v for k, v in act.items() if k not in ("t", "logLevel", "level")})
        debuffs = self.watch.current() if self.watch else []
        mod = {k: 0 for k, *_ in RES}
        for it in debuffs:
            v = float(it.get("value", 0))
            for k in (("fire", "cold", "lightning") if it.get("res") == "ele" else (it.get("res"),)):
                if k in mod:
                    mod[k] += v
        lv = ch.get("level") or s.get("level")
        self._seg(f"Lv{int(lv) if lv else '?'}", GOLD2)
        if act and ch.get("level") and act.get("logLevel") and ch["level"] > act["logLevel"]:
            self._seg(" ↻", "#d9a23f", self.fs)  # levelled since the last read: double-click to refresh
        self._sep()
        # resistances first: they are what debuffs lower
        for i, (k, key, short, col) in enumerate(RES):
            base = int(round(s.get(key, 0)))
            self._seg(short + " ", col)
            if mod[k]:
                now = int(round(min(MAX_RES, base + mod[k])))
                self._seg(f"{base}→", MUTED, self.fs)
                self._seg(f"{now}%", RED if now < base else GREEN)
            else:
                self._seg(f"{base}%", GREEN if base >= MAX_RES else (RED if base < 0 else TEXT))
            if i < len(RES) - 1:
                self._seg("  ")
        self._sep()
        pv = getattr(self, "passive", None)
        if pv:      # a passive point is waiting: say what to take, in place of Str/Dex/Int
            ready = pv.get("ready", True)       # False: no point to spend yet, this is what comes next
            self._seg((pv.get("label") or "패시브") + " ", GOLD2 if ready else MUTED)
            self._seg(pv.get("name") or pv.get("ko") or "", TEXT if ready else MUTED)
            if pv.get("where"):         # which taken node it hangs off, and the direction from it
                self._seg(" (" + pv["where"] + ")", MUTED, self.fs)
            if ready:
                b = tk.Label(self.row, text=" ✔ 찍었음 ", fg=BG, bg=GOLD2, font=self.fs, padx=2, pady=0, cursor="hand2")
                b.pack(side="left", padx=(8, 0))
                b.bind("<Button-1>", lambda e, i=pv.get("id"): self.passive_done(i))
        else:
            self._seg(f"힘 {int(s.get('Str', 0))}  민 {int(s.get('Dex', 0))}  지 {int(s.get('Int', 0))}", MUTED)
        if debuffs:
            self._sep()
            self._seg("⚠ " + ", ".join(it["name"] for it in debuffs), RED)
        # gear registration mode: Ctrl+C on worn items saves them as the gear items are compared with
        gear = getattr(self, "gear", 0)
        self._sep()
        b = tk.Label(self.row, text=(f" 장비 등록 중 · 낀 장비에 Ctrl+C ({gear}초) ■ 끄기 " if gear else " 장비 등록 "),
                     fg=BG, bg=GREEN if gear else MUTED, font=self.fs, padx=2, pady=0, cursor="hand2")
        b.pack(side="left")
        b.bind("<Button-1>", lambda e: self.gear_mode(not gear))
        if self.notice and time.time() < self.notice[1]:
            self._sep()
            self._seg(self.notice[0], GOLD2, self.fs)

    def gear_mode(self, on):
        """Gear registration mode on/off (same switch as on the helper page)."""
        self.gear = 180 if on else 0
        self.render()

        def work():
            try:
                post("/api/x/gear_mode", {"on": bool(on)})
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def passive_done(self, node_id):
        """The player took the suggested passive in game: tell the helper, then show the next one."""
        self.passive = None
        self.render()

        def work():
            try:
                post("/api/x/guide_done", {"id": node_id})
                time.sleep(1.2)
                g = (post("/api/x/live", {}).get("data") or {}).get("guide") or []
                self.passive = next((x for x in g if x.get("kind") == "passive"), None)
            except Exception:
                pass
            self.root.after(0, self.render)
        threading.Thread(target=work, daemon=True).start()

    # ----- debuff registration -----
    def open_learn(self):
        with self.watch.lock:
            frames = list(self.watch.frames)
        if not frames:
            return
        LearnWindow(self, frames)

    def open_manage(self):
        ManageWindow(self)


class LearnWindow:
    def __init__(self, bar, frames):
        self.bar, self.frames = bar, frames
        self.w = w = tk.Toplevel(bar.root)
        w.title("디버프 아이콘 등록")
        w.attributes("-topmost", True)
        w.after(100, lambda: exclude_from_capture(hwnd_of(w)))
        w.configure(bg=BG)
        tk.Label(w, text="1) 아래 막대를 움직여 디버프 아이콘이 보이는 장면을 고르고  2) 아이콘을 마우스로 드래그해 감싸고  3) 효과를 적은 뒤 저장",
                 fg=TEXT, bg=BG, font=bar.fs, justify="left").pack(anchor="w", padx=8, pady=(8, 4))
        self.idx = tk.IntVar(value=len(frames) - 1)
        sc = tk.Scale(w, from_=0, to=len(frames) - 1, orient="horizontal", variable=self.idx, showvalue=False,
                      command=lambda _v: self.show(), bg=BG, fg=TEXT, troughcolor="#2a2217", highlightthickness=0,
                      length=500)
        sc.pack(fill="x", padx=8)
        self.when = tk.Label(w, fg=MUTED, bg=BG, font=bar.fs)
        self.when.pack(anchor="w", padx=8)
        im = frames[-1][1]
        self.cv = tk.Canvas(w, width=im.width, height=im.height, bg="#000", highlightthickness=0, cursor="cross")
        self.cv.pack(padx=8, pady=4)
        self.cv.bind("<ButtonPress-1>", self._p)
        self.cv.bind("<B1-Motion>", self._m)
        self.rect, self.sel = None, None
        form = tk.Frame(w, bg=BG)
        form.pack(fill="x", padx=8, pady=(2, 8))
        tk.Label(form, text="이름", fg=TEXT, bg=BG, font=bar.fs).pack(side="left")
        self.name = tk.Entry(form, width=14)
        self.name.insert(0, "냉기 노출")
        self.name.pack(side="left", padx=(4, 10))
        tk.Label(form, text="효과", fg=TEXT, bg=BG, font=bar.fs).pack(side="left")
        self.res = tk.StringVar(value="냉기 저항")
        tk.OptionMenu(form, self.res, *RES_KO.values()).pack(side="left", padx=4)
        self.val = tk.Entry(form, width=5)
        self.val.insert(0, "-20")
        self.val.pack(side="left")
        tk.Label(form, text="%", fg=TEXT, bg=BG, font=bar.fs).pack(side="left", padx=(2, 10))
        tk.Button(form, text="저장", command=self.save).pack(side="left")
        self.msg = tk.Label(form, fg=RED, bg=BG, font=bar.fs)
        self.msg.pack(side="left", padx=8)
        self.show()

    def show(self):
        t, im = self.frames[self.idx.get()]
        self.photo = ImageTk.PhotoImage(im)
        self.cv.delete("img")
        self.cv.create_image(0, 0, image=self.photo, anchor="nw", tags="img")
        self.cv.tag_lower("img")
        self.when.configure(text=f"{int(time.time() - t)}초 전 화면")

    def _p(self, e):
        self.x0, self.y0 = e.x, e.y
        if self.rect:
            self.cv.delete(self.rect)
        self.rect = self.cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#ff4040", width=2)

    def _m(self, e):
        self.cv.coords(self.rect, self.x0, self.y0, e.x, e.y)
        self.sel = (min(self.x0, e.x), min(self.y0, e.y), max(self.x0, e.x), max(self.y0, e.y))

    def save(self):
        if not self.sel or self.sel[2] - self.sel[0] < 8 or self.sel[3] - self.sel[1] < 8:
            return self.msg.configure(text="아이콘을 드래그로 감싸 주세요")
        name = self.name.get().strip()
        try:
            value = float(self.val.get())
        except ValueError:
            return self.msg.configure(text="효과 값은 숫자로 (예: -20)")
        if not name:
            return self.msg.configure(text="이름을 적어 주세요")
        res = {v: k for k, v in RES_KO.items()}[self.res.get()]
        im = self.frames[self.idx.get()][1].crop(self.sel)
        os.makedirs(DEBUFF_DIR, exist_ok=True)
        fn = f"icon_{int(time.time())}.png"
        im.save(os.path.join(DEBUFF_DIR, fn))
        cfg = self.bar.watch.cfg
        cfg["items"] = [it for it in cfg["items"] if it["name"] != name]
        cfg["items"].append({"name": name, "file": fn, "res": res, "value": value, "thr": 0.8})
        cfg["enabled"] = True
        self.bar.watch.save()
        self.bar._build_menu()
        self.w.destroy()


class ManageWindow:
    def __init__(self, bar):
        self.bar = bar
        self.w = w = tk.Toplevel(bar.root)
        w.title("등록한 디버프")
        w.attributes("-topmost", True)
        w.after(100, lambda: exclude_from_capture(hwnd_of(w)))
        w.configure(bg=BG)
        self.body = tk.Frame(w, bg=BG)
        self.body.pack(padx=10, pady=10)
        self.photos = []
        self.fill()

    def fill(self):
        for c in self.body.winfo_children():
            c.destroy()
        items = self.bar.watch.cfg["items"]
        if not items:
            tk.Label(self.body, text="아직 없습니다. 상태바를 우클릭 → '디버프 아이콘 등록'", fg=MUTED, bg=BG,
                     font=self.bar.fs).pack()
            return
        for it in items:
            row = tk.Frame(self.body, bg=BG)
            row.pack(fill="x", pady=2)
            try:
                ph = ImageTk.PhotoImage(Image.open(os.path.join(DEBUFF_DIR, it["file"])))
                self.photos.append(ph)
                tk.Label(row, image=ph, bg=BG).pack(side="left")
            except Exception:
                pass
            sc = self.bar.watch.scores.get(it["name"])
            tk.Label(row, text=f"  {it['name']}  ·  {RES_KO.get(it['res'], it['res'])} {it['value']:+g}%"
                     + (f"  ·  지금 일치도 {sc:.2f}" if sc is not None else ""),
                     fg=TEXT, bg=BG, font=self.bar.fs).pack(side="left")
            tk.Button(row, text="삭제", command=lambda n=it["name"]: self.delete(n)).pack(side="right", padx=4)

    def delete(self, name):
        cfg = self.bar.watch.cfg
        cfg["items"] = [it for it in cfg["items"] if it["name"] != name]
        self.bar.watch.save()
        self.fill()


if __name__ == "__main__":
    bar = StatBar()
    bar.root.mainloop()
