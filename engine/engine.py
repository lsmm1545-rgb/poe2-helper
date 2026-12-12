"""High-level engine: boots PoB2 headless in-process and exposes bridge commands."""
import json, os, sys, threading
from .luart import LuaState, LuaError

HERE = os.path.dirname(os.path.abspath(__file__))

def locate_pob(root):
    """Return (src_dir, runtime_dir) for a git/zip checkout (src/ + runtime/) or an installed copy (flat)."""
    root = os.path.abspath(root)
    for src in (os.path.join(root, "src"), root):
        if os.path.exists(os.path.join(src, "Launch.lua")) and os.path.isdir(os.path.join(src, "Modules")):
            for rt in (os.path.join(root, "runtime"), src, root):
                if os.path.isdir(os.path.join(rt, "lua")) and os.path.exists(os.path.join(rt, "lua", "dkjson.lua")):
                    return src, rt
    return None, None

def find_lua_lib(runtime_dir):
    if sys.platform == "win32":
        p = os.path.join(runtime_dir, "lua51.dll")
        if os.path.exists(p):
            return p
        raise FileNotFoundError("PoB2의 lua51.dll 을 찾지 못했습니다: " + p)
    for p in [os.environ.get("POE2HELPER_LUAJIT", ""), os.path.join(HERE, "libluajit.so"), "/usr/local/lib/libluajit-5.1.so"]:
        if p and os.path.exists(p):
            return p
    raise FileNotFoundError("LuaJIT shared library not found (set POE2HELPER_LUAJIT)")

class Engine:
    def __init__(self, pob_root, log=print, user_dir=None):
        self.pob_root = os.path.abspath(pob_root)
        self.lock = threading.Lock()
        src, rt = locate_pob(self.pob_root)
        if not src:
            raise FileNotFoundError("Path of Building 2 폴더가 올바르지 않습니다: " + self.pob_root)
        lib = find_lua_lib(rt)
        log("Lua 런타임 로드: " + lib)
        if sys.platform == "win32":
            import ctypes
            self._zlib = ctypes.CDLL(os.path.join(rt, "zlib1.dll"))  # keep loaded for ffi.load("zlib1")
        user_dir = user_dir or os.path.join(HERE, "..", "data", "pob_user")
        os.makedirs(user_dir, exist_ok=True)
        os.chdir(src)  # PoB resolves everything relative to src/
        self.S = LuaState(lib)
        def lstr(s):
            return "[==[" + s.replace("\\", "/") + "]==]"
        self.S.execute(("POB_SRC=%s RUNTIME_DIR=%s USER_DIR=%s HELPER_DIR=%s IS_WINDOWS=%s" % (
            lstr(src), lstr(rt), lstr(os.path.abspath(user_dir) + "/"), lstr(HERE), "true" if sys.platform == "win32" else "false")).encode())
        log("Path of Building 2 계산 엔진 시작 중...")
        with open(os.path.join(HERE, "boot.lua"), "rb") as f:
            self.S.execute(f.read(), b"@boot.lua")
        with open(os.path.join(HERE, "bridge.lua"), "rb") as f:
            self.S.execute(f.read(), b"@bridge.lua")
        log("엔진 준비 완료")

    def call(self, cmd, **kw):
        kw["cmd"] = cmd
        with self.lock:
            raw = self.S.call("__bridge", json.dumps(kw, ensure_ascii=False).encode("utf-8"))
        res = json.loads(raw.decode("utf-8", "replace"))
        if not res.get("ok"):
            e = RuntimeError(res.get("error", "알 수 없는 오류"))
            e.trace = res.get("trace")
            raise e
        return res.get("data")

    def lua(self, code):
        with self.lock:
            self.S.execute(code.encode("utf-8"))
