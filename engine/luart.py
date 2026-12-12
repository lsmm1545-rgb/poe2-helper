"""Minimal ctypes binding to a LuaJIT shared library (PoB2's own lua51.dll on Windows)."""
import ctypes, os, sys

LUA_GLOBALSINDEX = -10002

class LuaError(Exception):
    pass

class LuaState:
    def __init__(self, libpath):
        if sys.platform == "win32":
            # make sibling DLLs (lua-utf8.dll, zlib1.dll ...) resolvable
            os.add_dll_directory(os.path.dirname(os.path.abspath(libpath)))
        lib = ctypes.CDLL(libpath)
        self.lib = lib
        vp = ctypes.c_void_p
        lib.luaL_newstate.restype = vp
        lib.luaL_openlibs.argtypes = [vp]
        lib.luaL_loadbuffer.argtypes = [vp, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        lib.luaL_loadbuffer.restype = ctypes.c_int
        lib.lua_pcall.argtypes = [vp, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.lua_pcall.restype = ctypes.c_int
        lib.lua_tolstring.argtypes = [vp, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
        lib.lua_tolstring.restype = ctypes.POINTER(ctypes.c_char)
        lib.lua_settop.argtypes = [vp, ctypes.c_int]
        lib.lua_gettop.argtypes = [vp]
        lib.lua_gettop.restype = ctypes.c_int
        lib.lua_getfield.argtypes = [vp, ctypes.c_int, ctypes.c_char_p]
        lib.lua_pushlstring.argtypes = [vp, ctypes.c_char_p, ctypes.c_size_t]
        self.L = lib.luaL_newstate()
        lib.luaL_openlibs(self.L)

    def _tostr(self, idx):
        n = ctypes.c_size_t()
        p = self.lib.lua_tolstring(self.L, idx, ctypes.byref(n))
        if not p:
            return None
        return ctypes.string_at(p, n.value)

    def execute(self, code: bytes, name=b"=chunk"):
        lib, L = self.lib, self.L
        if isinstance(code, str):
            code = code.encode("utf-8")
        if lib.luaL_loadbuffer(L, code, len(code), name) != 0 or lib.lua_pcall(L, 0, 0, 0) != 0:
            err = self._tostr(-1)
            lib.lua_settop(L, 0)
            raise LuaError((err or b"?").decode("utf-8", "replace"))

    def call(self, fname: str, arg: bytes) -> bytes:
        """Call global function fname(arg_string) -> string."""
        lib, L = self.lib, self.L
        lib.lua_getfield(L, LUA_GLOBALSINDEX, fname.encode())
        lib.lua_pushlstring(L, arg, len(arg))
        if lib.lua_pcall(L, 1, 1, 0) != 0:
            err = self._tostr(-1)
            lib.lua_settop(L, 0)
            raise LuaError((err or b"?").decode("utf-8", "replace"))
        out = self._tostr(-1)
        lib.lua_settop(L, 0)
        return out or b""
