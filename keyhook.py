"""Which keys are held down, seen through a low-level keyboard hook.

While the game is in front, GetAsyncKeyState does not report its keys to other programs, but a low-level
keyboard hook still sees them (the stat bar's F9/F10 already work this way). The hook only watches: every key
goes on to the game unchanged, and nothing is ever sent to the game."""
import ctypes
import sys
import threading
import time
from ctypes import wintypes

_last_down = {}         # vk -> time of the latest key-down (held keys repeat, so this stays fresh)
_up = set()
_lock = threading.Lock()
_started = [False]
HOLD = 20               # safety net: a key whose key-up never arrived stops counting as held after this long
# (only the last key pressed repeats while held: Ctrl held before Alt sends no more key-downs, so a short
# window would drop Ctrl after a moment; the key-up is what really ends it)
STATS = {"hook": None, "events": 0}

ALIASES = {0x11: (0x11, 0xA2, 0xA3), 0x12: (0x12, 0xA4, 0xA5), 0x10: (0x10, 0xA0, 0xA1)}   # Ctrl, Alt, Shift


def start():
    if sys.platform != "win32" or _started[0]:
        return
    _started[0] = True
    threading.Thread(target=_run, daemon=True).start()


def down(vk):
    """True while the key is held, as far as the hook saw (falls back to GetAsyncKeyState)."""
    now = time.time()
    with _lock:
        for v in ALIASES.get(vk, (vk,)):
            t = _last_down.get(v)
            if t is not None and v not in _up and now - t < HOLD:
                return True
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def _run():
    u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")
    LRESULT = ctypes.c_ssize_t
    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    u.SetWindowsHookExW.restype = ctypes.c_void_p
    u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    u.CallNextHookEx.restype = LRESULT
    u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    k.GetModuleHandleW.restype = wintypes.HMODULE

    def proc(code, wparam, lparam):
        if code == 0:
            vk = ctypes.cast(lparam, ctypes.POINTER(wintypes.DWORD))[0]
            STATS["events"] += 1
            with _lock:
                if wparam in (0x100, 0x104):        # WM_KEYDOWN / WM_SYSKEYDOWN
                    _last_down[vk] = time.time()
                    _up.discard(vk)
                elif wparam in (0x101, 0x105):      # WM_KEYUP / WM_SYSKEYUP
                    _up.add(vk)
        return u.CallNextHookEx(None, code, wparam, lparam)

    hook_proc = HOOKPROC(proc)      # keep a reference: Windows calls it

    def install(old):
        # Windows asks the newest hook first; a program that hooks later and does not pass keys on would hide
        # them from us, so ours is put back on top every few seconds.
        new = u.SetWindowsHookExW(13, hook_proc, k.GetModuleHandleW(None), 0)   # WH_KEYBOARD_LL
        if new and old:
            u.UnhookWindowsHookEx(old)
        return new or old

    hook = install(None)
    STATS["hook"] = bool(hook)
    u.SetTimer(None, 0, 3000, None)
    msg = wintypes.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x0113:   # WM_TIMER
            hook = install(hook)
