"""Price window: shows the trade-site prices of the item you just copied in game (Ctrl+C).

A plain always-on-top Tk window (browser windows lose 'always on top' over the game). It stays off screen
until the helper reports a newly copied item, then appears next to the mouse without taking the focus, so
the game keeps your keys. Each option can be switched on/off and given a min/max, then searched again.
Esc (seen by the watch-only key hook) or ✕ hides it. Nothing is read from or sent to the game.

Run: pythonw price_win.py [port]
"""
import ctypes, json, os, sys, time, urllib.request, webbrowser
import tkinter as tk
from tkinter import font as tkfont

import keyhook

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("POE2HELPER_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
BG, PANEL, LINE, TEXT, MUTED = "#0f0d0b", "#17140f", "#3a3125", "#f2ead9", "#a89c86"
GOLD, GOLD2, RED, GREEN, BLUE = "#c9a45c", "#e6c47e", "#d9614c", "#7cbf6a", "#8fb8f5"
RARITY = {"normal": "#d8d8d8", "magic": "#8fb8f5", "rare": "#e8d56a", "unique": "#d9893c"}
PROP_KO = {"ar": "방어도", "ev": "회피", "es": "에너지 보호막", "spirit": "정신력", "block": "막기 확률"}
W = 470
OFF = -4000


def api(path, body=None, timeout=4):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def num(s):
    s = (s or "").strip().replace(",", ".")
    try:
        return float(s) if s else None
    except ValueError:
        return None


def fmt(v):
    if v is None:
        return ""
    return str(int(v)) if float(v).is_integer() else str(v)


class PriceWin:
    def __init__(self):
        self.root = r = tk.Tk()
        r.title("PoE2 시세")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=LINE)
        r.geometry(f"+{OFF}+{OFF}")
        fam = "맑은 고딕" if "맑은 고딕" in tkfont.families() else "Malgun Gothic"
        self.f = (fam, 9)
        self.fb = (fam, 9, "bold")
        self.fs = (fam, 8)
        self.ft = (fam, 12, "bold")
        self.outer = tk.Frame(r, bg=BG)
        self.outer.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Frame(self.outer, width=W, height=0, bg=BG).pack()
        self.seq = None
        self.res_sig = None
        self.shown = False
        self.hwnd = None
        self.vars = []
        self.build_empty()
        r.after(60, self._find_hwnd)
        r.after(300, self.poll)
        r.after(100, self.keys)
        r.after(1000, self.keep_on_top)
        keyhook.start()

    # ---------------------------------------------------------------- window
    def _find_hwnd(self):
        if sys.platform == "win32":
            self.hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            try:
                if not os.environ.get("PRICEWIN_CAPTURE"):     # (tests take screenshots of it)
                    ctypes.windll.user32.SetWindowDisplayAffinity(self.hwnd, 0x11)   # keep out of screen captures
            except Exception:
                pass

    def _place(self, x, y):
        if sys.platform == "win32" and self.hwnd:
            u = ctypes.windll.user32
            u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
            u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), x, y, 0, 0, 0x1 | 0x10)    # NOSIZE | NOACTIVATE
        else:
            self.root.geometry(f"+{x}+{y}")

    def _monitor(self, x, y):
        """Work area (left, top, right, bottom) of the monitor holding point x, y."""
        try:
            u = ctypes.windll.user32
            u.MonitorFromPoint.restype = ctypes.c_void_p
            hm = u.MonitorFromPoint(ctypes.c_longlong((y << 32) | (x & 0xFFFFFFFF)), 2)
            info = (ctypes.c_long * 10)()
            info[0] = 40
            u.GetMonitorInfoW(ctypes.c_void_p(hm), info)
            return info[5], info[6], info[7], info[8]
        except Exception:
            return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def show(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        pt = (ctypes.c_long * 2)()
        try:
            ctypes.windll.user32.GetCursorPos(pt)
            mx, my = pt[0], pt[1]
        except Exception:
            mx, my = self.root.winfo_screenwidth() // 2, self.root.winfo_screenheight() // 2
        L, T, R, B = self._monitor(mx, my)
        # beside the item: to the left of the cursor when there is room (inventory is on the right)
        x = mx - w - 30 if mx - w - 30 >= L else min(mx + 30, R - w)
        y = max(T, min(my - h // 3, B - h - 10))
        self._place(x, y)
        self.pos = (x, y)
        self.shown = True

    def hide(self):
        self._place(OFF, OFF)
        self.shown = False

    def keep_on_top(self):
        try:
            if self.shown and self.hwnd:
                u = ctypes.windll.user32
                u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
        except Exception:
            pass
        self.root.after(1000, self.keep_on_top)

    def keys(self):
        try:
            if self.shown and keyhook.down(0x1B):     # Esc
                self.hide()
        except Exception:
            pass
        self.root.after(100, self.keys)

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self._place(e.x_root - self._dx, e.y_root - self._dy)

    # ---------------------------------------------------------------- widgets
    def clear(self):
        for c in self.outer.winfo_children()[1:]:
            c.destroy()

    def btn(self, parent, text, cmd, fg=TEXT):
        b = tk.Label(parent, text=text, font=self.fs, fg=fg, bg="#16120d", padx=6, pady=1, cursor="hand2",
                     highlightbackground=LINE, highlightthickness=1)
        b.pack(side="left", padx=2)
        b.bind("<Button-1>", lambda e: cmd())
        return b

    def build_empty(self):
        self.clear()
        tk.Label(self.outer, text="시세 창 — 게임에서 아이템에 Ctrl+C", font=self.fb, fg=MUTED, bg=BG).pack(pady=8)

    def header(self, title, sub, color):
        hd = tk.Frame(self.outer, bg="#16120d")
        hd.pack(fill="x")
        left = tk.Frame(hd, bg="#16120d")
        left.pack(side="left", fill="x", expand=True, padx=8, pady=5)
        t = tk.Label(left, text=title, font=self.ft, fg=color, bg="#16120d", anchor="w", justify="left", wraplength=W - 150)
        t.pack(fill="x")
        s = tk.Label(left, text=sub, font=self.fs, fg=MUTED, bg="#16120d", anchor="w")
        s.pack(fill="x")
        tools = tk.Frame(hd, bg="#16120d")
        tools.pack(side="right", anchor="n", padx=4, pady=6)
        self.btn(tools, "↻ 검색", self.research, fg=GOLD2)
        self.btn(tools, "거래소", self.open_site)
        self.btn(tools, "✕", self.hide)
        for w in (hd, left, t, s):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

    def row(self, parent, label, opt, color=TEXT, tag=""):
        fr = tk.Frame(parent, bg=PANEL)
        fr.pack(fill="x", pady=1)
        on = tk.BooleanVar(value=bool(opt.get("on")))
        cb = tk.Checkbutton(fr, variable=on, bg=PANEL, activebackground=PANEL, selectcolor="#0c0a08",
                            fg=GOLD2, activeforeground=GOLD2, highlightthickness=0, bd=0)
        cb.pack(side="left")
        txt = (f"[{tag}] " if tag else "") + label
        lb = tk.Label(fr, text=txt, font=self.f, fg=color, bg=PANEL, anchor="w", justify="left", wraplength=W - 175)
        lb.pack(side="left", fill="x", expand=True)
        lb.bind("<Button-1>", lambda e: on.set(not on.get()))
        mx = tk.Entry(fr, width=6, font=self.f, bg="#0c0a08", fg=TEXT, insertbackground=TEXT, relief="flat",
                      highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD, justify="center")
        mn = tk.Entry(fr, width=6, font=self.f, bg="#0c0a08", fg=TEXT, insertbackground=TEXT, relief="flat",
                      highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD, justify="center")
        mx.pack(side="right", padx=(2, 4))
        mn.pack(side="right", padx=2)
        mn.insert(0, fmt(opt.get("min")))
        mx.insert(0, fmt(opt.get("max")))
        for e in (mn, mx):
            e.bind("<Return>", lambda ev: self.research())
            e.bind("<KeyRelease>", lambda ev: on.set(True) if ev.keysym not in ("Return", "Tab") else None)
        return {"on": on, "min": mn, "max": mx}

    # ---------------------------------------------------------------- content
    def build(self, s):
        self.clear()
        it, o = s["item"], s["opts"]
        sub = it["cls"] + (" · 아이템 레벨 " + str(it["ilvl"]) if it.get("ilvl") else "") + (" · 타락" if it.get("corrupted") else "")
        self.header(it["title"], sub, RARITY.get(it["rarity"], TEXT))
        body = tk.Frame(self.outer, bg=BG)
        body.pack(fill="x", padx=6, pady=4)
        hdr = tk.Frame(body, bg=BG)
        hdr.pack(fill="x")
        tk.Label(hdr, text="검색 조건 (체크한 것만)", font=self.fs, fg=GOLD, bg=BG).pack(side="left")
        tk.Label(hdr, text="최대 ", font=self.fs, fg=MUTED, bg=BG, width=6).pack(side="right", padx=(2, 4))
        tk.Label(hdr, text="최소", font=self.fs, fg=MUTED, bg=BG, width=6).pack(side="right", padx=2)
        box = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        box.pack(fill="x")
        self.v_stats = []
        for st, op in zip(it["stats"], o["stats"]):
            g = st["group"]
            col = BLUE if g == "explicit" else ("#b9a2e0" if g in ("rune", "enchant") else "#d8d8d8")
            self.v_stats.append(self.row(box, st["ko"], op, col, s.get("groupKo", {}).get(g, "")))
        self.v_props = {}
        for k, op in o.get("props", {}).items():
            self.v_props[k] = self.row(box, f"{PROP_KO.get(k, k)} {fmt(it['props'].get(k))}", op, MUTED)
        self.v_ilvl = self.row(box, "아이템 레벨", o["ilvl"], MUTED) if it.get("ilvl") else None
        self.v_q = self.row(box, "품질", o["quality"], MUTED) if it.get("quality") else None
        tg = tk.Frame(body, bg=BG)
        tg.pack(fill="x", pady=(3, 0))
        self.v_online = tk.BooleanVar(value=o.get("online", True))
        self.v_base = tk.BooleanVar(value=o.get("base", False))
        for var, txt in ((self.v_online, "접속 중인 판매자만"), (self.v_base, f"같은 베이스만 ({it['base']})")):
            tk.Checkbutton(tg, text=txt, variable=var, font=self.fs, fg=GOLD2, bg=BG, activebackground=BG,
                           activeforeground=GOLD2, selectcolor="#0c0a08", highlightthickness=0, bd=0).pack(side="left", padx=(0, 8))
        self.res_box = tk.Frame(self.outer, bg=BG)
        self.res_box.pack(fill="x", padx=6, pady=(2, 6))
        self.res_sig = None

    def collect(self):
        def one(v):
            return {"on": bool(v["on"].get()), "min": num(v["min"].get()), "max": num(v["max"].get())}
        o = {"stats": [one(v) for v in self.v_stats], "props": {k: one(v) for k, v in self.v_props.items()},
             "online": bool(self.v_online.get()), "base": bool(self.v_base.get()),
             "ilvl": one(self.v_ilvl) if self.v_ilvl else {"on": False}, "quality": one(self.v_q) if self.v_q else {"on": False}}
        return o

    def research(self):
        if self.seq is None:
            return
        try:
            s = api("/api/x/price_search", {"seq": self.seq, "opts": self.collect()})
            self.results(s.get("data", s))
        except Exception as ex:
            self.results({"busy": False, "error": str(ex), "res": None})

    def open_site(self):
        s = self.last or {}
        url = ((s.get("res") or {}).get("url")) or "https://poe.kakaogames.com/trade2/search/poe2/"
        webbrowser.open(url)

    def results(self, s):
        sig = (s.get("busy"), s.get("error"), json.dumps(s.get("res"), sort_keys=True)[:4000])
        if sig == self.res_sig:
            return
        self.res_sig = sig
        for c in self.res_box.winfo_children():
            c.destroy()
        rb = self.res_box
        if s.get("busy"):
            tk.Label(rb, text="카카오 거래소에서 찾는 중…", font=self.fb, fg=GOLD2, bg=BG).pack(anchor="w", pady=4)
            return
        if s.get("error"):
            tk.Label(rb, text=s["error"], font=self.f, fg=RED, bg=BG, wraplength=W - 20, justify="left").pack(anchor="w", pady=4)
            return
        res = s.get("res")
        if not res:
            return
        if not res["rows"]:
            tk.Label(rb, text="같은 조건의 매물이 없어요. 체크를 몇 개 풀거나 최소값을 낮춰서 ↻ 검색 해 보세요.",
                     font=self.f, fg=MUTED, bg=BG, wraplength=W - 20, justify="left").pack(anchor="w", pady=4)
            return
        summ = f"매물 {res['total']}개"
        if res.get("low") is not None:
            summ += f" · 최저 약 {res['low']:.1f} 엑잘 · 중간 약 {res['median']:.1f} 엑잘 (앞 10개 기준)"
        tk.Label(rb, text=summ, font=self.fb, fg=GREEN, bg=BG, anchor="w").pack(fill="x", pady=(2, 2))
        tb = tk.Frame(rb, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        tb.pack(fill="x")
        cols = [("가격", 16), ("레벨", 5), ("품질", 5), ("판매자", 18), ("올린 지", 7)]
        for j, (h, w) in enumerate(cols):
            tk.Label(tb, text=h, font=self.fs, fg=GOLD, bg=PANEL, width=w, anchor="w").grid(row=0, column=j, sticky="w", padx=2)
        for i, x in enumerate(res["rows"], start=1):
            price = f"{fmt(x['amount'])} × {x['curKo']}" if x.get("amount") is not None else "가격 없음"
            vals = [price, fmt(x.get("ilvl")), (x["quality"] + "%") if x.get("quality") else "",
                    x.get("account", "")[:18], x.get("age", "")]
            for j, v in enumerate(vals):
                tk.Label(tb, text=v, font=self.f, fg=TEXT if j else GOLD2, bg=PANEL, width=cols[j][1],
                         anchor="w").grid(row=i, column=j, sticky="w", padx=2)
        tk.Label(rb, text="가격은 카카오 거래소에 올라온 값 그대로예요 (엑잘 환산은 poe.ninja 참고값). Esc로 닫기.",
                 font=self.fs, fg=MUTED, bg=BG, wraplength=W - 20, justify="left").pack(anchor="w", pady=(3, 0))
        self.refit()

    def refit(self):
        """The results make the window taller: keep its bottom on the screen."""
        if not self.shown:
            return
        self.root.update_idletasks()
        x, y, h = self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_reqheight()
        L, T, R, B = self._monitor(x + 20, y + 20)
        if y + h > B - 10:
            self._place(x, max(T, B - h - 10))

    # ---------------------------------------------------------------- polling
    last = None

    def poll(self):
        try:
            s = api("/api/x/price_state", {})
            s = s.get("data", s)
            self.last = s
            if s.get("seq") != self.seq:
                self.seq = s.get("seq")
                if s.get("item"):
                    self.build(s)
                    self.results(s)
                    self.show()
                elif s.get("error"):
                    self.clear()
                    self.header("시세 확인", "", TEXT)
                    tk.Label(self.outer, text=s["error"], font=self.f, fg=RED, bg=BG, wraplength=W - 20).pack(padx=8, pady=8)
                    self.show()
            elif s.get("item"):
                self.results(s)
        except Exception:
            pass
        self.root.after(400, self.poll)


if __name__ == "__main__":
    PriceWin().root.mainloop()
