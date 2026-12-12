"""See-through background, solid text.

A window can only be made see-through as a whole (text included). So the window is split in two:
  - the content window keeps its text and buttons fully solid; its background is painted in one key colour
    that Windows leaves out entirely (-transparentcolor),
  - a plain "backer" window of the background colour sits right behind it, the same size, and only that one
    gets the chosen transparency (0% = no background at all).
Clickable widgets (cursor "hand2") keep a solid background, so they can still be clicked everywhere."""
import sys
import tkinter as tk

KEY = "#020302"         # the colour Windows leaves out; dark, so the soft edges of letters stay readable


class OLabel(tk.Canvas):
    """A text label with a thin dark outline around every letter, like the game's own UI text, so it stays
    readable over any scenery once the background is see-through. Takes the usual Label options for text."""
    OPTS = ("text", "font", "fg", "wraplength", "justify", "anchor", "padx", "pady", "outline")

    def __init__(self, master, text="", font=None, fg="#ffffff", bg=None, wraplength=0, justify="left",
                 anchor="w", padx=0, pady=0, outline="#000000", cursor="", **_ignored):
        self._o = dict(text=text, font=font, fg=fg, wraplength=wraplength, justify=justify, anchor=anchor,
                       padx=padx, pady=pady, outline=outline)
        super().__init__(master, bg=bg or master.cget("bg"), highlightthickness=0, bd=0, cursor=cursor,
                         width=1, height=1)
        self._draw()

    def configure(self, cnf=None, **kw):
        kw.update(cnf or {})
        mine = {k: kw.pop(k) for k in list(kw) if k in self.OPTS}
        if "foreground" in kw:
            mine["fg"] = kw.pop("foreground")
        res = super().configure(**kw) if kw else None
        if mine:
            self._o.update(mine)
            self._draw()
        return res

    config = configure

    def cget(self, key):
        return self._o[key] if key in self._o else super().cget(key)

    def _draw(self):
        o = self._o
        self.delete("all")
        t = str(o["text"] or "")
        if not t:
            self.configure(width=1, height=1)
            return
        px, py = int(o["padx"] or 0) + 1, int(o["pady"] or 0) + 1
        kw = dict(text=t, font=o["font"], anchor="nw", justify=o["justify"], width=int(o["wraplength"] or 0))
        top = self.create_text(px, py, fill=o["fg"], **kw)
        x0, y0, x1, y1 = self.bbox(top)
        for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
            self.create_text(px + dx, py + dy, fill=o["outline"], **kw)
        self.tag_raise(top)
        super().configure(width=x1 - x0 + 2 * px, height=y1 - y0 + 2 * py)


class Glass:
    def __init__(self, root, bg, swap, alpha, bind=None, title=None):
        """root: the content window. bg: background colour shown by the backer. swap: background colours of the
        content that become see-through. alpha: backer opacity 0..1. bind: called with the backer window so it
        can get the same mouse bindings as the content (dragging, menus)."""
        self.root, self.bg, self.alpha = root, bg, alpha
        self.swap = {c.lower() for c in swap}
        self.hwnd = self.back_hwnd = None
        self._geo = None
        self._pass = None
        self._tick = 0
        root.attributes("-alpha", 1.0)
        root.attributes("-transparentcolor", KEY)
        self.back = b = tk.Toplevel(root)
        b.overrideredirect(True)
        if title:
            b.title(title)      # other helper windows recognise ours by title
        b.attributes("-topmost", True)
        b.configure(bg=bg)
        b.attributes("-alpha", self._shown_alpha())
        if bind:
            bind(b)
        root.after(80, self._loop)

    # ----- colours -----
    def recolor(self, w=None):
        """Turn the background of every non-clickable widget see-through (run again after building new widgets)."""
        w = w or self.root
        try:
            if w is not self.root and str(w.cget("cursor")) != "hand2" and str(w.cget("bg")).lower() in self.swap:
                w.configure(bg=KEY)
        except tk.TclError:
            pass
        for c in w.winfo_children():
            if c is not self.back:
                self.recolor(c)

    # ----- opacity / click-through -----
    def set_alpha(self, a):
        self.alpha = max(0.0, min(1.0, a))
        self.back.attributes("-alpha", self._shown_alpha())
        self._geo = None

    def _shown_alpha(self):
        """At 0% the backer stays as a nearly invisible 1% layer: Windows sends clicks on fully see-through
        pixels to the window underneath, so without it the window could only be grabbed by its letters."""
        return max(0.01, min(1.0, self.alpha))

    def set_pass(self, on):
        """Clicks go through the backer as well when the content lets them through."""
        self._pass = on
        self._apply_pass()

    def _apply_pass(self):
        if sys.platform != "win32" or not self.back_hwnd or self._pass is None:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        st = u.GetWindowLongW(self.back_hwnd, -20) | 0x80000 | 0x08000000 | 0x80     # layered, no focus, no taskbar
        st = (st | 0x20) if self._pass else (st & ~0x20)
        u.SetWindowLongW(self.back_hwnd, -20, st)

    # ----- keep the backer under the content -----
    def _loop(self):
        try:
            self._sync()
        except Exception:
            pass
        self.root.after(100, self._loop)

    def _sync(self):
        r, b = self.root, self.back
        if sys.platform == "win32" and not self.back_hwnd:
            import ctypes
            u = ctypes.windll.user32
            self.hwnd = u.GetParent(r.winfo_id()) or r.winfo_id()
            self.back_hwnd = u.GetParent(b.winfo_id()) or b.winfo_id()
            try:      # out of screen captures, like the content window
                u.SetWindowDisplayAffinity(self.back_hwnd, 0x11)
            except Exception:
                pass
            self._apply_pass()
        shown = r.state() != "withdrawn" and r.winfo_viewable()
        if not shown:
            if b.state() != "withdrawn":
                b.withdraw()
            self._geo = None
            return
        geo = (r.winfo_width(), r.winfo_height(), r.winfo_x(), r.winfo_y())
        if b.state() == "withdrawn":
            b.deiconify()
            b.attributes("-alpha", self._shown_alpha())
            self._apply_pass()
            self._geo = None
        if geo != self._geo:
            self._geo = geo
            b.geometry("%dx%d+%d+%d" % geo)
        self._tick += 1
        if self._tick % 5 == 0 and sys.platform == "win32" and self.hwnd and self.back_hwnd:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            # just behind the content window (both stay always-on-top)
            u.SetWindowPos(self.back_hwnd, self.hwnd, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
