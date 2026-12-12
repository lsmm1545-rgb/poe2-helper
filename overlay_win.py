"""Small always-on-top zone overlay window (native, no browser).

Browsers (Edge/Chrome) drop the 'always on top' flag Windows gives them, so the overlay drawn over the
game is a plain Tk window instead. It only asks the helper (http://127.0.0.1:PORT/api/zone) what zone
you are in; it does not touch the game.

Run: pythonw overlay_win.py [port]
"""
import json, os, sys, threading, time, urllib.request, webbrowser
import tkinter as tk

import glass
import keyhook
from tkinter import font as tkfont

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("POE2HELPER_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
POS_FILE = os.path.join(APP_DIR, "data", "overlay_window.json")

BG, PANEL, LINE, TEXT, MUTED = "#0f0d0b", "#17140f", "#2e281f", "#f2ead9", "#c2b69f"
GOLD, GOLD2, RED, GREEN, BOSS = "#c9a45c", "#e6c47e", "#d9614c", "#7cbf6a", "#f0a08f"
ALPHAS = [(0.85, "85%"), (0.5, "50%"), (0.0, "0%"), (1.0, "100%")]     # background only; text stays solid
WIDTH = 330                 # changed by the user with the corner grip (saved in the position file)
MIN_W, MAX_W = 260, 640
SHOW_SAVED_MAP = False      # True: the saved map capture; False: the layout candidates sketch (user's choice)
FONT_STEPS = [-1, 0, 1, 2, 3, 4]     # text size offset in points (가 button)


def api(path, body=None, timeout=3):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def load_pos():
    try:
        with open(POS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_pos(d):
    try:
        os.makedirs(os.path.dirname(POS_FILE), exist_ok=True)
        with open(POS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def _dbg(msg):
    try:
        import time as _t
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "overlay_debug.log"), "a",
                  encoding="utf-8") as f:
            f.write(_t.strftime("%H:%M:%S ") + msg + chr(10))
    except Exception:
        pass


def force_topmost(hwnd):
    """Tk's -topmost plus a direct SetWindowPos, re-applied often: a borderless game that takes focus
    can push other windows down."""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # NOSIZE|NOMOVE|NOACTIVATE


class Overlay:
    def __init__(self):
        self.root = r = tk.Tk()
        r.title("PoE2 맵 안내")
        r.overrideredirect(True)          # no title bar; drag by the header
        r.configure(bg=LINE)
        r.attributes("-topmost", True)
        pos = load_pos()
        self.alpha_i = pos.get("alpha_i", 0) % len(ALPHAS)
        self.alpha = float(pos.get("alpha") or ALPHAS[self.alpha_i][0])
        self.auto_hide = pos.get("auto_hide", True)     # hide while another program is in front of the game
        self.passthru = pos.get("passthru", True)        # clicks go through to the game (Ctrl+Alt+C switches)
        self._pass_now = None
        self.user_hidden = False                        # Ctrl+Alt+H
        self.hidden = False
        self.game_seen = False
        self.away_since = None
        self._keys = {}
        self.collapsed = bool(pos.get("collapsed", False))
        self.rebuild = False
        r.geometry(f"+{pos.get('x', 16)}+{pos.get('y', 110)}")
        # window width (drag the corner grip) and text size (가 button) are the user's own settings
        global WIDTH
        WIDTH = max(MIN_W, min(MAX_W, int(pos.get("width", 330))))
        self.fsz = max(FONT_STEPS[0], min(FONT_STEPS[-1], int(pos.get("font", 0))))
        k = self.fsz

        fam = "맑은 고딕" if "맑은 고딕" in tkfont.families() else "Malgun Gothic"
        self.f_title = (fam, 13 + k, "bold")
        self.f = (fam, 9 + k, "bold")
        self.f_b = (fam, 9 + k, "bold")
        self.f_s = (fam, 8 + k, "bold")
        self.fnt_s = tkfont.Font(family=fam, size=8 + k, weight="bold")

        outer = tk.Frame(r, bg=BG)
        outer.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Frame(outer, width=WIDTH, height=0, bg=BG).pack()  # fixes the window width

        # header (drag handle)
        hd = tk.Frame(outer, bg="#16120d")
        hd.pack(fill="x")
        left = tk.Frame(hd, bg="#16120d")
        left.pack(side="left", fill="x", expand=True, padx=(8, 0), pady=(6, 5))
        self.l_name = glass.OLabel(left, text="지역 대기 중...", font=self.f_title, fg=GOLD2, bg="#16120d",
                               anchor="w", justify="left", wraplength=WIDTH - 110)
        self.l_name.pack(fill="x")
        self.l_info = glass.OLabel(left, text="빌드 도우미에 연결 중", font=self.f_s, fg=MUTED, bg="#16120d",
                               anchor="w", justify="left", wraplength=WIDTH - 110)
        self.l_info.pack(fill="x")
        self.l_timer = glass.OLabel(left, text="", font=self.f_s, fg=MUTED, bg="#16120d", anchor="w")
        tools = tk.Frame(hd, bg="#16120d")
        tools.pack(side="right", anchor="n", padx=4, pady=5)
        self.b_font = self._btn(tools, self._font_txt(), lambda: self.step_font(1))
        self.b_font.bind("<Button-3>", lambda e: self.step_font(-1))
        self.b_alpha = self._btn(tools, "◐" + f"{round(self.alpha * 100)}%", self.cycle_alpha)
        self.b_fold = self._btn(tools, "▴" if not self.collapsed else "▾", self.toggle_fold)
        self._btn(tools, "✕", self.close)
        for w in (hd, left, self.l_name, self.l_info):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", lambda e: self._save())

        # body
        self.body = tk.Frame(outer, bg=BG)
        b = self.body
        RB = "#1d170d"
        self.reward_box = tk.Frame(b, bg=RB, highlightbackground="#6b5427", highlightthickness=1)
        self.reward_title = glass.OLabel(self.reward_box, text="이 지역 퀘스트 보상", font=self.f_b, fg=GOLD, bg=RB,
                                     anchor="w")
        self.reward_title.pack(fill="x", padx=7, pady=(5, 0))
        self.reward_rows = tk.Frame(self.reward_box, bg=RB)
        self.reward_rows.pack(fill="x", padx=7, pady=(1, 6))
        self.done = {}
        self.boss_box, self.boss_lbl = self._box(b, "보스", fg=BOSS)
        nb = tk.Frame(b, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        nh = tk.Frame(nb, bg=PANEL)
        nh.pack(fill="x", padx=7, pady=(5, 2))
        glass.OLabel(nh, text="내 메모 (자동 저장)", font=self.f_b, fg=GOLD, bg=PANEL).pack(side="left")
        self.l_saved = glass.OLabel(nh, text="", font=self.f_s, fg=GREEN, bg=PANEL)
        self.l_saved.pack(side="right")
        self.note = tk.Text(nb, width=1, height=3, font=self.f, bg="#0c0a08", fg=TEXT, insertbackground=TEXT,
                            relief="flat", wrap="word", highlightthickness=1, highlightbackground=LINE,
                            highlightcolor=GOLD, padx=5, pady=3)
        self.note.pack(fill="x", padx=7, pady=(0, 7))
        self.note.bind("<<Modified>>", self._note_changed)
        self.note_box = nb
        self.map_box = tk.Frame(b, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        self.map_lbl = glass.OLabel(self.map_box, font=self.f_s, fg=MUTED, bg=PANEL, justify="left",
                                anchor="w", wraplength=WIDTH - 30)
        self.map_lbl.pack(fill="x", padx=7, pady=5)
        self.map_img = tk.Label(self.map_box, bg=PANEL)
        # play timer drawn on the map's top-left corner (bg just off the map colour so it stays solid)
        self.map_timer = glass.OLabel(self.map_box, text="", font=self.f_s, fg=GOLD2, bg="#0b100e", padx=3)
        self.map_lbl.bind("<Button-1>", lambda e: webbrowser.open(BASE + "/overlay"))
        self.mon_box, self.mon_lbl = self._box(b, "몬스터", fg=MUTED)
        # extra lines from the helper: danger warnings, the item just copied (Ctrl+C), play timer
        self.warn_box, self.warn_lbl = self._box(b, "⚠ 위험", border="#8a3a2a", fg="#ff8a70")
        self.item_box, self.item_lbl = self._box(b, "방금 복사한 아이템", border="#6b5427")
        self.guide_box = tk.Frame(b, bg="#101a14", highlightbackground="#3f7a55", highlightthickness=1)
        gh = tk.Frame(self.guide_box, bg="#101a14")
        gh.pack(fill="x", padx=7, pady=(5, 0))
        glass.OLabel(gh, text="📌 가이드", font=self.f_b, fg=GREEN, bg="#101a14", anchor="w").pack(side="left")
        # opens the game-style page: skill window and passive tree for the character's level
        g_open = glass.OLabel(gh, text="스킬 창·트리 보기 ▸", font=self.f_s, fg=GOLD, bg="#101a14", cursor="hand2")
        g_open.pack(side="right")
        g_open.bind("<Button-1>", lambda e: webbrowser.open(BASE + "/guide"))
        self.guide_rows = tk.Frame(self.guide_box, bg="#101a14")
        self.guide_rows.pack(fill="x", padx=7, pady=(1, 6))
        self.extra_sig = None

        self.zone = None
        self.sig = None
        self.note_timer = None
        self.loading_note = False
        self.photo = None
        self.hwnd = None
        if not self.collapsed:
            self.body.pack(fill="x", padx=8, pady=(6, 2))
        # only the background takes the transparency setting; text and buttons stay solid
        def drag(w):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", lambda e: self._save())
        self.glass = glass.Glass(r, BG, (BG, PANEL, "#16120d", RB, "#101a14", "#0b100d", "#0c0a08"), self.alpha,
                                 bind=drag, title="PoE2 맵 안내")
        self.glass.recolor()
        # corner grip: drag left/right to change the window width (solid colour so it can always be grabbed)
        grip = tk.Label(r, text="◢", font=(fam, 9), fg=GOLD, bg=LINE, cursor="size_we", padx=1, pady=0)
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<ButtonPress-1>", self._size_start)
        grip.bind("<B1-Motion>", self._size_move)
        grip.bind("<ButtonRelease-1>", self._size_end)
        self.grip = grip
        r.after(50, self._find_hwnd)
        r.after(200, self.poll)
        r.after(1000, self.keep_on_top)
        r.after(500, self.watch)
        keyhook.start()

    # ---------- small widgets ----------
    def _btn(self, parent, text, cmd):
        b = tk.Label(parent, text=text, font=self.f_s, fg=TEXT, bg="#16120d", padx=5, pady=1,
                     highlightbackground=LINE, highlightthickness=1, cursor="hand2")
        b.pack(side="left", padx=1)
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(highlightbackground=GOLD))
        b.bind("<Leave>", lambda e: b.configure(highlightbackground=LINE))
        return b

    def _box(self, parent, title, border=LINE, bg=PANEL, fg=TEXT):
        box = tk.Frame(parent, bg=bg, highlightbackground=border, highlightthickness=1)
        glass.OLabel(box, text=title, font=self.f_b, fg=GOLD, bg=bg, anchor="w").pack(fill="x", padx=7, pady=(5, 0))
        lbl = glass.OLabel(box, font=self.f, fg=fg, bg=bg, justify="left", anchor="w", wraplength=WIDTH - 30)
        lbl.pack(fill="x", padx=7, pady=(1, 6))
        return box, lbl

    # ---------- window behaviour ----------
    def _find_hwnd(self):
        if sys.platform == "win32":
            import ctypes
            self.hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            force_topmost(self.hwnd)
            try:  # leave the overlay out of screen captures (the stat bar's debuff scan looks under it)
                ctypes.windll.user32.SetWindowDisplayAffinity(self.hwnd, 0x11)
            except Exception:
                pass

    def keep_on_top(self):
        try:
            if self.hidden:
                return
            self.root.attributes("-topmost", True)
            force_topmost(self.hwnd)
        finally:
            self.root.after(1000, self.keep_on_top)

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _save(self):
        if self.hidden:        # a withdrawn window reports no useful position
            return
        save_pos({"x": self.root.winfo_x(), "y": self.root.winfo_y(), "alpha_i": self.alpha_i, "alpha": self.alpha,
                  "auto_hide": self.auto_hide, "passthru": self.passthru, "collapsed": self.collapsed,
                  "width": getattr(self, "_new_w", None) or WIDTH, "font": self.fsz})

    # ---------- user size settings ----------
    def _font_txt(self):
        return "가" + (f"{self.fsz:+d}" if self.fsz else "")

    def step_font(self, d):
        """Left click: bigger text, right click: smaller (wraps around)."""
        i = FONT_STEPS.index(self.fsz) if self.fsz in FONT_STEPS else 1
        self.fsz = FONT_STEPS[(i + d) % len(FONT_STEPS)]
        self._rebuild()

    def _size_start(self, e):
        self._sx, self._sw = e.x_root, WIDTH
        self._new_w = None

    def _size_move(self, e):
        w = max(MIN_W, min(MAX_W, self._sw + e.x_root - self._sx))
        self._new_w = w
        self.root.geometry(f"{w + 2}x{self.root.winfo_height()}")     # preview; the content is laid out again on release
        tk.Misc.tkraise(self.grip)

    def _size_end(self, e):
        if self._new_w and self._new_w != WIDTH:
            self._rebuild()
        self._new_w = None

    def _rebuild(self):
        """Settings that change the whole layout: save, close this window and build it again."""
        self._save()
        self.rebuild = True
        try:
            if getattr(self, "big", None):
                self.big.destroy()
        except Exception:
            pass
        self.root.destroy()

    def open_guide(self):
        # poe2way.com: act guide for the campaign, atlas map table (layout, bosses, terrain map) for maps
        i = (self.zone or {}).get("info") or {}
        webbrowser.open("https://www.poe2way.com/atlas" if i.get("isMap") else "https://www.poe2way.com/act-guide")

    def cycle_alpha(self):
        self.alpha_i = (self.alpha_i + 1) % len(ALPHAS)
        self.set_alpha(ALPHAS[self.alpha_i][0])

    def set_alpha(self, a):
        self.alpha = max(0.0, min(1.0, round(a, 2)))
        self.glass.set_alpha(self.alpha)
        self.b_alpha.configure(text="◐" + f"{round(self.alpha * 100)}%")
        self._save()

    # ---------- hide while away from the game, and keyboard shortcuts ----------
    # Ctrl+Alt+Up/Down: opacity   Ctrl+Alt+H: hide/show   Ctrl+Alt+T: auto-hide on/off
    # The keys are only looked at (GetAsyncKeyState); nothing is sent to the game or taken from it.
    def _fg(self):
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        h = u.GetForegroundWindow()
        if not h:
            return None, "", 0
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(wintypes.HWND(h), buf, 256)
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
        return h, buf.value, pid.value

    def apply_pass(self, on):
        """Click-through: with WS_EX_TRANSPARENT Windows hands every click on the overlay to the window under it."""
        if sys.platform != "win32" or not getattr(self, "hwnd", None) or on == self._pass_now:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        st = u.GetWindowLongW(self.hwnd, -20) | 0x80000 | 0x08000000      # layered, never takes focus
        st = (st | 0x20) if on else (st & ~0x20)
        u.SetWindowLongW(self.hwnd, -20, st)
        self._pass_now = on
        self.glass.set_pass(on)
        self.root.configure(bg=LINE if on else GOLD)      # gold border = the overlay takes clicks

    def toggle_pass(self):
        self.passthru = not self.passthru
        self._save()

    def _show(self, on):
        if on == (not self.hidden):
            return
        self.hidden = not on
        if on:
            self.root.deiconify()
            self._pass_now = None
            force_topmost(self.hwnd)
        else:
            self.root.withdraw()
            if getattr(self, "big", None):
                self.toggle_big()

    def watch(self):
        try:
            if sys.platform != "win32":
                return
            import ctypes, time
            u = ctypes.windll.user32
            down = keyhook.down       # keys seen through a watch-only hook (the game hides them otherwise)
            held = down(0x11) and down(0x12)
            # click-through, except while Ctrl+Alt is held (to press a button on the overlay) or when switched off
            self.apply_pass(self.passthru and not held)
            if held:                                            # Ctrl + Alt
                for vk, fn in ((0x43, self.toggle_pass), (0x26, lambda: self.set_alpha(self.alpha + 0.1)), (0x28, lambda: self.set_alpha(self.alpha - 0.1)),
                               (0x48, self.toggle_hidden), (0x54, self.toggle_auto_hide), (0x4D, self.toggle_big)):
                    d = down(vk)
                    if d and not self._keys.get(vk):
                        fn()
                    self._keys[vk] = d
            else:
                self._keys.clear()
            h, title, pid = self._fg()
            in_game = "Path of Exile" in title
            ours = pid == os.getpid() or title in ("PoE2 맵 안내", "PoE2 상태바")       # this overlay, the stat bar
            if in_game:
                self.game_seen = True
            if in_game or ours or not h:
                self.away_since = None
            elif self.away_since is None:
                self.away_since = time.time()
            away = self.auto_hide and self.game_seen and self.away_since is not None and time.time() - self.away_since > 0.25
            self._show(not (self.user_hidden or away))
        except Exception as ex:
            if str(ex) != getattr(self, "_dbg_err", None):
                self._dbg_err = str(ex)
                import traceback
                _dbg("watch error: " + traceback.format_exc())
        finally:
            self.root.after(100, self.watch)

    def toggle_hidden(self):
        self.user_hidden = not self.user_hidden

    def toggle_auto_hide(self):
        self.auto_hide = not self.auto_hide
        self._save()
        self._info("알트탭 자동 숨김 " + ("켜짐" if self.auto_hide else "꺼짐") + " (Ctrl+Alt+T)", fg=GREEN)
        self.sig = None        # the normal info line comes back at the next refresh

    def toggle_fold(self):
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.body.pack_forget()
        else:
            self.body.pack(fill="x", padx=8, pady=(6, 2))
        self.b_fold.configure(text="▾" if self.collapsed else "▴")
        self._save()

    def close(self):
        self._flush_note()
        self._save()
        self.root.destroy()

    # ---------- data ----------
    def poll(self):
        def work():
            try:
                d = api("/api/zone").get("data") or {}
            except Exception:
                d = None
            self.root.after(0, lambda: self.apply(d))
        threading.Thread(target=work, daemon=True).start()

    def apply(self, d):
        try:
            if d is not None:
                self.last_ok = time.time()
            elif time.time() - getattr(self, "last_ok", time.time()) > 60:
                os._exit(0)         # the helper is gone (not just restarting): do not stay behind on its own
            if d is None:
                if not self.zone:
                    self._info("빌드 도우미가 꺼져 있습니다 (start.bat 실행)", fg=RED)
                return
            w = d.get("watch") or {}
            z = d.get("current")
            if isinstance(d.get("done"), dict) and set(d["done"]) != set(self.done):
                self.done = d["done"]
                if self.zone:
                    self.render_rewards()
            if not z:
                msg = {"watching": "게임 로그 연결됨 · 지역에 들어가면 표시됩니다",
                       "no_log": "게임 로그를 못 찾음 · 도우미의 '맵 안내 오버레이' 탭에서 설치 폴더 지정"}
                self._info(msg.get(w.get("status"), "게임 로그 확인 중"),
                                      fg=GREEN if w.get("status") == "watching" else MUTED)
                return
            self.char = d.get("char") or {}
            self.render_extra(d.get("extra") or {})
            sig = (z.get("id"), z.get("local"), (z.get("info") or {}).get("known"), z.get("image"),
                   self.char.get("name"), self.char.get("level"))
            if sig != self.sig:
                self.sig = sig
                self.render(z)
        finally:
            try:
                self.glass.recolor()        # widgets built just now get the see-through background too
            except Exception:
                pass
            self.root.after(1000, self.poll)

    def render(self, z):
        self._flush_note()
        self.zone = z
        i = z.get("info") or {}
        name = z.get("local") or (i.get("baseName") if i.get("known") else z.get("id"))
        self.l_name.configure(text=name or "?")
        sub = []
        if z.get("local") and i.get("known") and i.get("baseName"):
            sub.append(i["baseName"])
        if i.get("known") and i.get("act"):
            sub.append("맵" if i.get("isMap") else f"{i['act']}막")
        sub.append(f"지역 레벨 {z.get('level')}")
        ch = getattr(self, "char", None) or {}
        if ch.get("name"):
            sub.insert(0, f"{ch['name']}" + (f" Lv{ch['level']}" if ch.get("level") else ""))
        if i.get("isTown"):
            sub.append("마을")
        if i.get("isHideout"):
            sub.append("은신처")
        self._info("")         # name, level, act and area level are shown elsewhere

        for box in (self.reward_box, self.boss_box, self.note_box, self.map_box, self.mon_box):
            box.pack_forget()
        rw = i.get("rewards") or []
        if rw:
            self.render_rewards()
            self.reward_box.pack(fill="x", pady=(0, 6))
        # the boss box is no longer shown (removed at the user's request)
        self.loading_note = True
        self.note.delete("1.0", "end")
        self.note.insert("1.0", z.get("note") or "")
        self.note.edit_modified(False)
        self.loading_note = False
        # the memo box is no longer shown (removed at the user's request)
        # campaign layouts turned out to repeat between visits, so a map saved once stays useful
        if SHOW_SAVED_MAP:
            self.render_map(z)
            self.map_box.pack(fill="x", pady=(0, 6))
        else:
            self.photo = None
            self._place_timer()
        self.extra_sig = None       # the guide box hides its sketch when a saved map exists
        # the monster list is no longer shown (removed at the user's request)

    def render_extra(self, x):
        t = x.get("timer") or {}
        it = x.get("item")
        gd = x.get("guide") or []
        sig = (tuple(w["msg"] for w in x.get("warn") or []), x.get("itemT") if it else None,
               tuple((g["text"], g.get("sub")) for g in gd))
        tm = ("⏱ " + t["play"] + (" · " + t["act"] if t.get("act") else "")) if t.get("play") else ""
        if tm != getattr(self, "_tm", None):
            self._tm = tm
            self.l_timer.configure(text=tm)
            self.map_timer.configure(text=tm)
            self._place_timer()
        if sig == self.extra_sig:
            return
        self.extra_sig = sig
        for box in (self.warn_box, self.item_box, self.guide_box):
            box.pack_forget()
        first = self.body.winfo_children()[0] if self.body.winfo_children() else None
        kw = {"before": first} if first is not None and first.winfo_manager() else {}
        if it:
            color = {"up": GREEN, "down": "#ff8a70", "side": TEXT}.get(it.get("sev"), MUTED)
            lines = [it["text"]] + ([it["sub"]] if it.get("sub") else []) + ([it["name"]] if it.get("name") else [])
            self.item_lbl.configure(text=chr(10).join(lines), fg=color)
            self.item_box.pack(fill="x", pady=(0, 6), **kw)
            kw = {"before": self.item_box}
        self._guide_rows = gd
        if gd:
            G = "#101a14"
            for w in self.guide_rows.winfo_children():
                w.destroy()
            for g in gd:
                if g.get("kind") == "layout" and SHOW_SAVED_MAP and (self.zone or {}).get("image"):
                    continue        # the real saved map is shown below instead of the sketch
                if g.get("kind") == "passive":
                    continue        # the next passive is shown on the bottom stat bar only
                row = tk.Frame(self.guide_rows, bg=G)
                row.pack(fill="x", pady=(0, 3))
                if g.get("kind") == "passive":
                    btn = tk.Label(row, text="✔ 찍었음", font=self.f_s, fg=TEXT, bg=G, padx=4, cursor="hand2",
                                   highlightbackground="#3f7a55", highlightthickness=1)
                    btn.pack(side="right", anchor="n")
                    btn.bind("<Button-1>", lambda e, i=g["id"]: self.guide_done(i))
                glass.OLabel(row, text=g["text"], font=self.f_b, fg=TEXT, bg=G, anchor="w", justify="left",
                         wraplength=WIDTH - 30).pack(fill="x")
                if g.get("sub"):
                    glass.OLabel(row, text=g["sub"], font=self.f_s, fg=MUTED, bg=G, anchor="w", justify="left",
                             wraplength=WIDTH - 30).pack(fill="x")
                if g.get("kind") == "layout":
                    if getattr(self, "layout_zone", None) != g.get("zone"):
                        self.fetch_layout(g.get("zone"))
                    elif self.layout:
                        self.draw_layout(row, G)
            self.guide_box.pack(fill="x", pady=(0, 6), **kw)
            kw = {"before": self.guide_box}
        if x.get("warn"):
            self.warn_lbl.configure(text=chr(10).join(w["msg"] for w in x["warn"]))
            self.warn_box.pack(fill="x", pady=(0, 6), **kw)

    # ---- layout sketch (one of the zone's possible layouts; arrows flip through them) ----
    def fetch_layout(self, zone_id):
        def work():
            try:
                d = api("/api/x/layout", {})
                self.layout = d.get("data") or {}
            except Exception:
                self.layout = {}
            self.layout_idx = 0
            self.extra_sig = None
        self.layout_zone = zone_id
        self.layout = None
        threading.Thread(target=work, daemon=True).start()

    def layout_step(self, n):
        self.layout_idx = getattr(self, "layout_idx", 0) + n
        self.extra_sig = None

    def layout_rotate(self):
        def work():
            try:
                self.layout = api("/api/x/layout", {"rotate": True}).get("data") or {}
            except Exception:
                pass
            self.extra_sig = None
        threading.Thread(target=work, daemon=True).start()

    def layout_call(self, **kw):
        def work():
            try:
                self.layout = api("/api/x/layout", kw).get("data") or {}
            except Exception:
                pass
            self.extra_sig = None
        threading.Thread(target=work, daemon=True).start()

    def _lbtn(self, bar, txt, fn, bg):
        b = tk.Label(bar, text=txt, font=self.f_s, fg=TEXT, bg=bg, padx=5, cursor="hand2",
                     highlightbackground="#3f7a55", highlightthickness=1)
        b.pack(side="left", padx=(0, 4))
        b.bind("<Button-1>", lambda e: fn())

    def draw_layout(self, parent, bg):
        sm = (self.layout or {}).get("summary")
        if sm and not getattr(self, "layout_raw", False):
            return self.draw_summary(parent, bg, sm)
        return self.draw_variants(parent, bg)

    def toggle_raw(self):
        self.layout_raw = not getattr(self, "layout_raw", False)
        self.layout_idx = 0
        self.extra_sig = None

    def draw_summary(self, parent, bg, sm):
        fams = sm["families"]
        f = fams[self.layout_idx % len(fams)]
        bar = tk.Frame(parent, bg=bg)
        bar.pack(fill="x")
        if len(fams) > 1:
            self._lbtn(bar, "◀", lambda: self.layout_step(-1), bg)
            self._lbtn(bar, "▶", lambda: self.layout_step(1), bg)
        self._lbtn(bar, "↻", lambda: self.layout_call(rotate=True), bg)
        self._lbtn(bar, "↔", lambda: self.layout_call(flip=True), bg)
        self._lbtn(bar, "후보", self.toggle_raw, bg)
        ccol = {"확정": "#8be07a", "높음": "#8be07a", "보통": "#d8c36a", "랜덤": "#ff8a70", "후보": "#d8c36a"}
        glass.OLabel(bar, text=f.get("label") or f"입구 {f['edgeKo']}", font=self.f_s, fg=ccol.get(f["conf"], MUTED), bg=bg).pack(side="left")
        g = f.get("graph")
        W, H, pad = WIDTH - 30, 200, 26
        c = tk.Canvas(parent, width=W, height=H, bg="#0b100d", highlightthickness=0)
        c.pack(pady=(3, 0))
        pts = [(0.0, 0.0)] + [(i["x"], i["y"]) for i in f["items"]] + (list(g["nodes"].values()) if g else [])
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        spanx, spany = max(max(xs) - min(xs), 0.2), max(max(ys) - min(ys), 0.2)
        sc = min((W - 2 * pad - 60) / spanx, (H - 2 * pad) / spany)
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        P = lambda x, y: (W / 2 + (x - cx) * sc, H / 2 - (y - cy) * sc)
        # frame like a map outline, compass at the top right
        c.create_rectangle(6, 6, W - 6, H - 6, outline="#2c4a45", width=1)
        c.create_text(W - 34, 16, text="지도 화면 기준", fill=MUTED, font=self.f_s)
        col = {"boss": "#ff6b5a", "exit": "#5fd38a", "mark": "#b79cff"}
        ex, ey = P(0, 0)
        if g:       # one real layout: its own paths, no guessed route lines
            for p, q in g["edges"]:
                c.create_line(*P(*g["nodes"][p]), *P(*g["nodes"][q]), fill="#4d6b5a", width=3)
            for x, y in g["nodes"].values():
                px, py = P(x, y)
                c.create_oval(px - 2, py - 2, px + 2, py + 2, fill="#6f8f7c", outline="")
        else:
            route = [(ex, ey)] + [P(i["x"], i["y"]) for i in f["items"] if i["kind"] == "boss"]
            last = route[-1]
            for a, b in zip(route, route[1:]):
                c.create_line(*a, *b, fill="#5fd38a", width=3)
            for i in f["items"]:
                if i["kind"] == "exit":
                    c.create_line(*last, *P(i["x"], i["y"]), fill="#5fd38a", width=3)
                elif i["kind"] == "mark":
                    c.create_line(ex, ey, *P(i["x"], i["y"]), fill="#b79cff", width=2, dash=(4, 4))

        placed = []

        def tag(x, y, text, color, below=False):
            tw = self.fnt_s.measure(text) + 10
            tries = [(0, 16), (0, -16)] if below else [(0, -16), (0, 16)]
            tries += [(tw / 2 + 12, 0), (-tw / 2 - 12, 0), (0, -34), (0, 34), (tw / 2 + 12, -18), (-tw / 2 - 12, -18),
                      (tw / 2 + 12, 18), (-tw / 2 - 12, 18)]
            for ox, oy in tries:
                x2 = min(max(x + ox, tw / 2 + 4), W - tw / 2 - 4)
                y2 = min(max(y + oy, 12), H - 12)
                r = (x2 - tw / 2, y2 - 9, x2 + tw / 2, y2 + 9)
                if not any(r[0] < q[2] and q[0] < r[2] and r[1] < q[3] and q[1] < r[3] for q in placed):
                    break
            placed.append(r)
            c.create_rectangle(*r, fill="#101613", outline=color)
            c.create_text(x2, y2, text=text, fill=color, font=self.f_s)

        c.create_oval(ex - 6, ey - 6, ex + 6, ey + 6, outline="#7cc7ff", width=2)
        c.create_oval(ex - 2, ey - 2, ex + 2, ey + 2, fill="#7cc7ff", outline="")
        tag(ex, ey, sm["entry"], "#7cc7ff", below=ey < H - 40)
        for i in f["items"]:
            x, y = P(i["x"], i["y"])
            color = col[i["kind"]]
            if i["kind"] == "boss":
                c.create_oval(x - 7, y - 7, x + 7, y + 7, fill=color, outline="")
                c.create_text(x, y, text="×", fill="#1a0c0a", font=self.f_b)
            elif i["kind"] == "exit":
                c.create_rectangle(x - 6, y - 6, x + 6, y + 6, fill=color, outline="")
                c.create_text(x, y, text="▸", fill="#0b1a10", font=self.f_s)
            else:
                c.create_polygon(x, y - 7, x + 7, y, x, y + 7, x - 7, y, fill=color, outline="")
            name = i["name"]
            if i["kind"] == "boss" and len(name) > 7:
                name = name.split()[-1]
            tag(x, y, name, color, below=(y < 34))

    def draw_variants(self, parent, bg):
        tops = (self.layout or {}).get("tops") or []
        if not tops:
            return
        import math
        t = tops[self.layout_idx % len(tops)]
        def turn(x, y):   # the helper already hands the points out the way the game shows them
            return x, y
        pts = {str(n[0]): turn(n[1], n[2]) for n in t["nodes"]}
        labs = [(turn(l["x"], l["y"]), l) for l in t["labels"]]
        xs = [p[0] for p in pts.values()] + [p[0][0] for p in labs]
        ys = [p[1] for p in pts.values()] + [p[0][1] for p in labs]
        W, H, pad = WIDTH - 30, 190, 16
        sx = (W - 2 * pad) / max(1, max(xs) - min(xs))
        sy = (H - 2 * pad) / max(1, max(ys) - min(ys))
        s = min(sx, sy)
        ox = pad + ((W - 2 * pad) - s * (max(xs) - min(xs))) / 2 - s * min(xs)
        oy = pad + ((H - 2 * pad) - s * (max(ys) - min(ys))) / 2 - s * min(ys)
        P = lambda p: (ox + s * p[0], oy + s * p[1])
        bar = tk.Frame(parent, bg=bg)
        bar.pack(fill="x")
        self._lbtn(bar, "◀", lambda: self.layout_step(-1), bg)
        self._lbtn(bar, "▶", lambda: self.layout_step(1), bg)
        if (self.layout or {}).get("summary"):
            self._lbtn(bar, "약도", self.toggle_raw, bg)
        glass.OLabel(bar, text=f"가능한 배치 {self.layout_idx % len(tops) + 1}/{len(tops)}", font=self.f_s, fg=MUTED, bg=bg).pack(side="left")
        c = tk.Canvas(parent, width=W, height=H, bg="#0b100d", highlightthickness=0)
        c.pack(pady=(3, 0))
        for a, b in t["edges"]:
            if str(a) in pts and str(b) in pts:
                c.create_line(*P(pts[str(a)]), *P(pts[str(b)]), fill="#4a4f47", width=2)
        for p in pts.values():
            x, y = P(p)
            c.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#6a6f66", outline="")
        col = {"zone": "#7cc7ff", "boss": "#ff6b5a", "exit": "#7cc7ff", "entry": "#8be07a", "checkpoint": "#d8c36a"}
        prev_ko = None
        for g in getattr(self, "_guide_rows", []):
            if g.get("kind") == "layout":
                prev_ko = g.get("prevKo")
        for p, l in labs:
            if not l.get("kind"):
                continue
            x, y = P(p)
            color = col.get(l["kind"], TEXT)
            if l["kind"] == "zone" and prev_ko and l.get("ko") == prev_ko:
                color = "#8be07a"
            c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=color, outline="")
            name = l.get("ko") or l["name"]
            if color == "#8be07a" and l["kind"] == "zone":
                name = "입구(" + name + ")"
            c.create_text(min(max(x, 30), W - 30), y - 11 if y > 20 else y + 11, text=name, fill=color, font=self.f_s)

    def guide_done(self, node_id):
        def work():
            try:
                api("/api/x/guide_done", {"id": node_id})
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def render_rewards(self):
        RB = "#1d170d"
        for w in self.reward_rows.winfo_children():
            w.destroy()
        rw = ((self.zone or {}).get("info") or {}).get("rewards") or []
        got = 0
        for r in rw:
            done = r.get("id") in self.done
            got += done
            text = r.get("statKo") or r.get("stat") or ""
            opts = r.get("optionsKo") or r.get("options")
            if opts:
                text = "다음 중 하나 선택:\n" + "\n".join("  · " + o.replace("\n", " / ") for o in opts)
            row = tk.Frame(self.reward_rows, bg=RB, cursor="hand2")
            row.pack(fill="x", pady=1)
            box = tk.Label(row, text="☑" if done else "☐", font=(self.f[0], 11 + self.fsz), fg=GREEN if done else GOLD2,
                           bg=RB, cursor="hand2")
            box.pack(side="left", anchor="n")
            col = tk.Frame(row, bg=RB, cursor="hand2")
            star = "⭐ " if r.get("points") else ""
            where = (r.get("info") or "").strip() + (" ✓" if done else "")
            room = WIDTH - 50
            wide = self.fnt_s.measure(where) + 10
            side = wide <= room * 0.45          # short enough to sit on the same line
            l2 = glass.OLabel(row if side else col, text=where if side else "얻는 곳: " + where, font=self.f_s,
                          fg=GREEN if done else MUTED, bg=RB, anchor="e" if side else "w", cursor="hand2")
            if side:
                l2.pack(side="right", anchor="n", pady=(2, 0))
            col.pack(side="left", fill="x", expand=True, padx=(4, 0))
            l1 = glass.OLabel(col, text=star + text, font=self.f_b, fg=MUTED if done else TEXT, bg=RB,
                          justify="left", anchor="w", wraplength=room - (wide if side else 0), cursor="hand2")
            l1.pack(fill="x")
            if not side:
                l2.pack(fill="x")
            for w in (row, box, col, l1, l2):
                w.bind("<Button-1>", lambda e, rid=r.get("id"), d=done: self.toggle_done(rid, not d))
        self.reward_title.configure(text=f"이 지역 퀘스트 보상 ({got}/{len(rw)} 받음)")

    def toggle_done(self, rid, done):
        if not rid:
            return
        if done:
            self.done[rid] = 1
        else:
            self.done.pop(rid, None)
        self.render_rewards()

        def work():
            try:
                api("/api/quest/done", {"id": rid, "done": done})
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def toggle_big(self):
        """Ctrl+Alt+M: the saved map, large, in the middle of the screen. Clicks pass through it to the game."""
        if getattr(self, "big", None):
            self.big.destroy()
            self.big = None
            return
        raw = getattr(self, "map_raw", None)
        if not raw:
            return
        import base64, ctypes
        try:
            import mapclean
            sw = self.root.winfo_screenwidth()
            data = mapclean.clean(raw, int(sw * 0.6)) or raw
        except Exception:
            data = raw
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.attributes("-alpha", 0.82)
        w.configure(bg=LINE)
        self.big_photo = tk.PhotoImage(data=base64.b64encode(data))
        tk.Label(w, image=self.big_photo, bg="#0b100d", bd=0).pack(padx=1, pady=1)
        w.update_idletasks()
        x = (self.root.winfo_screenwidth() - w.winfo_reqwidth()) // 2
        y = (self.root.winfo_screenheight() - w.winfo_reqheight()) // 2
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        try:
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetParent.restype = wintypes.HWND
            u.GetWindowLongW.restype = ctypes.c_long
            u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            h = u.GetParent(wintypes.HWND(w.winfo_id())) or w.winfo_id()
            u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) | 0x80000 | 0x08000000 | 0x20)
        except Exception:
            pass
        self.big = w

    def _info(self, text, fg=MUTED):
        """Short notice under the title; the line disappears when there is nothing to say."""
        self.l_info.configure(text=text, fg=fg)
        if text and not self.l_info.winfo_manager():
            self.l_info.pack(fill="x", after=self.l_name)
        elif not text and self.l_info.winfo_manager():
            self.l_info.pack_forget()

    def _place_timer(self):
        """The timer sits on the map's top-left corner; without a map it goes back under the title."""
        on_map = bool(getattr(self, "photo", None)) and self.map_img.winfo_manager()
        tm = getattr(self, "_tm", "") or ""
        if on_map and tm:
            self.map_timer.place(in_=self.map_img, x=3, y=3)
            tk.Misc.tkraise(self.map_timer)      # Canvas.lift means something else
        else:
            self.map_timer.place_forget()
        if tm and not on_map:
            if not self.l_timer.winfo_manager():
                self.l_timer.pack(fill="x")
        elif self.l_timer.winfo_manager():
            self.l_timer.pack_forget()

    def render_map(self, z):
        self.photo = None
        self.map_raw = None
        self.map_img.pack_forget()
        self._place_timer()
        if z.get("image"):
            try:
                with urllib.request.urlopen(f"{BASE}/zoneimg?key={urllib.request.quote(z['key'])}", timeout=3) as r:
                    raw = r.read()
                import base64
                self.map_raw = raw
                try:        # only the map itself: outline, icons and labels on a plain background
                    import mapclean
                    small = mapclean.clean(raw, WIDTH - 30)
                except Exception:
                    small = None
                if small:
                    self.photo = tk.PhotoImage(data=base64.b64encode(small))
                else:
                    ph = tk.PhotoImage(data=base64.b64encode(raw))  # PNG/GIF
                    k = max(1, -(-ph.width() // (WIDTH - 30)))
                    self.photo = ph.subsample(k, k) if k > 1 else ph
                self.map_img.configure(image=self.photo)
                self.map_img.pack(padx=7, pady=(0, 7))
                self._place_timer()
                self.map_lbl.configure(text="저장한 지도 · 크게 보기 Ctrl+Alt+M (바꾸기/지우기: 클릭)" + chr(10) + "■ 출구  ☠ 보스·특수 지점  ● 체크포인트", fg=GOLD, cursor="hand2")
                if getattr(self, "big", None):
                    self.toggle_big()
                return
            except Exception:
                pass
        self.map_lbl.configure(text="📷 지도 캡처 저장하기: 여기를 클릭 → 열린 창에 Ctrl+V (선택 기능)",
                               fg=MUTED, cursor="hand2")

    def _note_changed(self, _e):
        if self.loading_note or not self.note.edit_modified():
            return
        self.note.edit_modified(False)
        if self.note_timer:
            self.root.after_cancel(self.note_timer)
        self.note_timer = self.root.after(600, self._flush_note)

    def _flush_note(self):
        if not self.note_timer or not self.zone:
            return
        self.root.after_cancel(self.note_timer)
        self.note_timer = None
        key, text = self.zone.get("key"), self.note.get("1.0", "end-1c")
        self.zone["note"] = text

        def work():
            try:
                api("/api/zone/note", {"key": key, "text": text})
                ok = True
            except Exception:
                ok = False
            self.root.after(0, lambda: self._saved(ok))
        threading.Thread(target=work, daemon=True).start()

    def _saved(self, ok):
        self.l_saved.configure(text="저장됨" if ok else "저장 실패", fg=GREEN if ok else RED)
        self.root.after(1200, lambda: self.l_saved.configure(text=""))

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    while True:             # built again after a width or text size change
        o = Overlay()
        o.run()
        if not o.rebuild:
            break
