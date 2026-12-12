"""Icon in the taskbar's notification area (system tray) for the helper, with a right-click menu.
Plain Win32 calls through ctypes; nothing to install. Runs its own thread with its own message loop."""
import ctypes
import os
import sys
import threading
from ctypes import wintypes

WM_APP_TRAY = 0x8001
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
WM_DESTROY, WM_COMMAND, WM_NULL, WM_CLOSE = 0x0002, 0x0111, 0x0000, 0x0010
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
MF_STRING, MF_SEPARATOR, MF_GRAYED = 0x0, 0x800, 0x1
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


STATE = {"hwnd": None, "nid": None}


def _api():
    u, s, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.CreatePopupMenu.restype = wintypes.HMENU
    u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HWND, wintypes.LPVOID]
    u.TrackPopupMenu.restype = ctypes.c_int
    u.DestroyMenu.argtypes = [wintypes.HMENU]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    u.RegisterWindowMessageW.restype = wintypes.UINT
    u.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
    u.LoadIconW.restype = wintypes.HICON
    s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    s.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
    s.ExtractIconW.restype = wintypes.HICON
    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k.GetModuleHandleW.restype = wintypes.HMODULE
    return u, s, k


def start(tip, menu, default=None, notice=None):
    """menu: list of (label, function) or None for a separator. Left double-click runs `default`.
    `notice`: a balloon text shown once when the icon appears."""
    if sys.platform != "win32":
        return
    threading.Thread(target=_run, args=(tip, menu, default, notice), daemon=True).start()


def _run(tip, menu, default, notice):
    try:
        u, s, k = _api()
        hinst = k.GetModuleHandleW(None)
        taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")

        def add():
            s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        def show_menu(hwnd):
            h = u.CreatePopupMenu()
            for i, item in enumerate(menu):
                if item is None:
                    u.AppendMenuW(h, MF_SEPARATOR, 0, None)
                else:
                    u.AppendMenuW(h, MF_STRING, 100 + i, item[0])
            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(hwnd)        # without this the menu does not close when clicking elsewhere
            cmd = u.TrackPopupMenu(h, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None)
            u.PostMessageW(hwnd, WM_NULL, 0, 0)
            u.DestroyMenu(h)
            if cmd >= 100 and menu[cmd - 100]:
                threading.Thread(target=menu[cmd - 100][1], daemon=True).start()

        def proc(hwnd, msg, wparam, lparam):
            if msg == WM_APP_TRAY:
                ev = lparam & 0xFFFF
                if ev == WM_RBUTTONUP:
                    show_menu(hwnd)
                elif ev == WM_LBUTTONDBLCLK and default:
                    threading.Thread(target=default, daemon=True).start()
                return 0
            if msg == taskbar_created:       # Explorer restarted: the icon has to be added again
                add()
                return 0
            if msg == WM_DESTROY:
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        wndproc = WNDPROC(proc)
        STATE["proc"] = wndproc            # keep a reference: Windows calls it
        wc = WNDCLASSW()
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "PoE2HelperTray"
        u.RegisterClassW(ctypes.byref(wc))
        hwnd = u.CreateWindowExW(0, "PoE2HelperTray", "PoE2 빌드 도우미 트레이", 0, 0, 0, 0, 0, None, None, hinst, None)
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        icon = s.ExtractIconW(hinst, exe if os.path.exists(exe) else sys.executable, 0)
        if not icon or icon == 1:
            icon = u.LoadIconW(None, ctypes.c_void_p(32512))       # IDI_APPLICATION
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = icon
        nid.szTip = tip[:127]
        add()
        STATE.update(hwnd=hwnd, nid=nid, shell=s)
        if notice:
            nid.uFlags = NIF_INFO
            nid.szInfo = notice[:255]
            nid.szInfoTitle = tip[:63]
            s.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
    except Exception as ex:
        print(f"트레이 아이콘을 만들지 못했습니다: {ex}", flush=True)


def notify(text, title="PoE2 빌드 도우미"):
    """Show a balloon message from the tray icon."""
    try:
        nid = STATE.get("nid")
        if nid is None:
            return
        nid.uFlags = NIF_INFO
        nid.szInfo = text[:255]
        nid.szInfoTitle = title[:63]
        STATE["shell"].Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    except Exception:
        pass


def remove():
    """Take the icon away (call before the process ends, or it lingers until the mouse passes over it)."""
    try:
        if STATE.get("nid") is not None:
            STATE["shell"].Shell_NotifyIconW(NIM_DELETE, ctypes.byref(STATE["nid"]))
            STATE["nid"] = None
    except Exception:
        pass
