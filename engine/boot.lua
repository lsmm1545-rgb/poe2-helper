-- Bootstraps Path of Building 2 headless inside our Lua state.
-- Expects globals: POB_SRC (dir with Launch.lua), RUNTIME_DIR (dir with lua/ and dlls), HELPER_DIR, IS_WINDOWS
local ffi = require("ffi")
package.path = RUNTIME_DIR .. "/lua/?.lua;" .. RUNTIME_DIR .. "/lua/?/init.lua;" .. HELPER_DIR .. "/?.lua;" .. package.path
if IS_WINDOWS then
	package.cpath = RUNTIME_DIR .. "/?.dll;" .. package.cpath
end

-- lua-utf8: use PoB's native module on Windows, a byte-wise shim elsewhere
local okUtf8 = IS_WINDOWS and pcall(require, "lua-utf8")
if not okUtf8 then
	package.loaded["lua-utf8"] = nil
	package.preload["lua-utf8"] = function()
		local u = {}
		for k, v in pairs(string) do u[k] = v end
		u.next = function(s, i, d)
			if d and d < 0 then if i <= 1 then return nil end return i - 1 end
			if i > #s then return nil end
			return i + 1
		end
		return u
	end
end

-- zlib through FFI for Inflate/Deflate (build codes are zlib + base64)
ffi.cdef[[
typedef struct z_stream_s {
	const unsigned char *next_in; unsigned int avail_in; unsigned long total_in;
	unsigned char *next_out; unsigned int avail_out; unsigned long total_out;
	const char *msg; void *state; void *zalloc; void *zfree; void *opaque;
	int data_type; unsigned long adler; unsigned long reserved;
} z_stream;
int inflateInit2_(z_stream *strm, int windowBits, const char *version, int stream_size);
int inflate(z_stream *strm, int flush);
int inflateEnd(z_stream *strm);
int deflateInit2_(z_stream *strm, int level, int method, int windowBits, int memLevel, int strategy, const char *version, int stream_size);
int deflate(z_stream *strm, int flush);
int deflateEnd(z_stream *strm);
const char *zlibVersion(void);
]]
-- On Windows the host (Python) preloads zlib1.dll, so loading by bare name avoids non-ASCII path issues
local zlib = ffi.load(IS_WINDOWS and "zlib1" or "z")

local function zrun(data, isInflate, gz)
	local strm = ffi.new("z_stream")
	local ret
	if isInflate then
		ret = zlib.inflateInit2_(strm, 15 + 32, zlib.zlibVersion(), ffi.sizeof(strm))
	else
		ret = zlib.deflateInit2_(strm, 9, 8, gz and 31 or 15, 8, 0, zlib.zlibVersion(), ffi.sizeof(strm))
	end
	if ret ~= 0 then return nil, "zlib init failed" end
	local inbuf = ffi.new("unsigned char[?]", #data)
	ffi.copy(inbuf, data, #data)
	strm.next_in = inbuf
	strm.avail_in = #data
	local chunk = 65536
	local outbuf = ffi.new("unsigned char[?]", chunk)
	local parts = {}
	repeat
		strm.next_out = outbuf
		strm.avail_out = chunk
		if isInflate then ret = zlib.inflate(strm, 0) else ret = zlib.deflate(strm, 4) end
		if ret < 0 and ret ~= -5 then
			if isInflate then zlib.inflateEnd(strm) else zlib.deflateEnd(strm) end
			return nil, "zlib error " .. ret
		end
		parts[#parts + 1] = ffi.string(outbuf, chunk - strm.avail_out)
	until ret == 1 or (strm.avail_in == 0 and strm.avail_out ~= 0 and isInflate)
	if isInflate then zlib.inflateEnd(strm) else zlib.deflateEnd(strm) end
	return table.concat(parts)
end

-- SimpleGraphic host API stubs (same set as PoB2's src/HeadlessWrapper.lua).
-- Older PoB2 checkouts shipped these as _SimpleGraphic.def.lua; current releases do not.
local imageHandleClass = {}
imageHandleClass.__index = imageHandleClass
function NewImageHandle() return setmetatable({}, imageHandleClass) end
function imageHandleClass:Load() self.valid = true end
function imageHandleClass:Unload() self.valid = false end
function imageHandleClass:IsValid() return self.valid end
function imageHandleClass:SetLoadingPriority() end
function imageHandleClass:ImageSize() return 1, 1 end
function RenderInit() end
function GetScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 1 end
function SetDPIScaleOverridePercent() end
function SetClearColor() end
function SetDrawLayer() end
function SetViewport() end
function SetDrawColor() end
function GetDrawColor() end
function DrawImage() end
function DrawImageQuad() end
function DrawString() end
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function StripEscapes(text) return (text:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "")) end
function GetAsyncCount() return 0 end
function NewFileSearch() end
function SetWindowTitle() end
function GetCursorPos() return 0, 0 end
function SetCursorPos() end
function ShowCursor() end
function IsKeyDown() end
function Copy() end
function Paste() end
function MakeDir() end
function RemoveDir() end
function SetWorkDir() end
function GetWorkDir() return "" end
function LaunchSubScript() end
function AbortSubScript() end
function IsSubScriptRunning() end
function LoadModule(fileName, ...)
	if not fileName:match("%.lua") then fileName = fileName .. ".lua" end
	local func, err = loadfile(fileName)
	if func then return func(...) end
	error("LoadModule() error loading '" .. fileName .. "': " .. err)
end
function PCall(func, ...)
	local ret = { pcall(func, ...) }
	if ret[1] then
		table.remove(ret, 1)
		return nil, unpack(ret)
	end
	return ret[2]
end
function PLoadModule(fileName, ...)
	if not fileName:match("%.lua") then fileName = fileName .. ".lua" end
	local func, err = loadfile(fileName)
	if func then return PCall(func, ...) end
	error("PLoadModule() error loading '" .. fileName .. "': " .. err)
end
function ConPrintf(fmt, ...) end
function ConPrintTable() end
function ConExecute() end
function ConClear() end
function SpawnProcess() end
function OpenURL() end
function SetProfiling() end
function Restart() end
function Exit() end
function TakeScreenshot() end
function GetCloudProvider() return nil, nil, nil end
function SetCallback(name, func) __callbackTable__[name] = func end
function GetCallback(name) return __callbackTable__[name] end
function SetMainObject(obj) __mainObject__ = obj end

function Inflate(data) return zrun(data, true) end
function Deflate(data, isGzip) return zrun(data, false, isGzip) end
local t0 = os.clock()
function GetTime() return math.floor((os.clock() - t0) * 1000) end
function GetScriptPath() return POB_SRC end
function GetRuntimePath() return RUNTIME_DIR end
function GetUserPath() return USER_DIR end
io.read = function() return "" end -- never block on prompts

local l_require = require
function require(name)
	if name == "lcurl.safe" then return end
	return l_require(name)
end

arg = {}
function GetVirtualScreenSize() return 1920, 1080 end
__callbackTable__ = { }
function runCallback(name, ...)
	if __callbackTable__[name] then
		return __callbackTable__[name](...)
	elseif __mainObject__ and __mainObject__[name] then
		return __mainObject__[name](__mainObject__, ...)
	end
end
dofile("Launch.lua")
__mainObject__.continuousIntegrationMode = false
runCallback("OnInit")
runCallback("OnFrame")
if __mainObject__.promptMsg then
	error("PoB2 startup failed: " .. tostring(__mainObject__.promptMsg))
end
-- let deferred loaders (item bases, uniques) finish
for _ = 1, 200 do
	if not next(__mainObject__.main.onFrameFuncs or {}) then break end
	runCallback("OnFrame")
end
build = __mainObject__.main.modes["BUILD"]
