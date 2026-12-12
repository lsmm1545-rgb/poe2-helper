"""Keeping the game data current around a new season.

1. Update check: asks GitHub when the data folder of Path of Building 2 last changed on the release
   (master) and development (dev) branches and compares that with the copy the helper uses.
2. Patch-note overrides: data/overrides.json holds number changes from patch notes (skill damage,
   passive node lines) that are laid over the PoB data in memory at start. PoB's own files are never
   edited, and the overrides switch themselves off once a PoB copy newer than them is installed.
"""
import json, os, threading, time, urllib.request
from datetime import datetime, timezone

REPO = "PathOfBuildingCommunity/PathOfBuilding-PoE2"
BRANCHES = {"master": "정식판", "dev": "개발판"}
MARK = "helper_source.json"
CHECK = {"checked": None, "error": None, "branches": {}, "installed": None, "newer": []}
OVR = {"status": "none", "message": "덮어쓰기 파일이 없습니다.", "result": None, "file": None}


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def latest_data_commit(branch):
    url = f"https://api.github.com/repos/{REPO}/commits?sha={branch}&path=src&per_page=1"
    req = urllib.request.Request(url, headers={"User-Agent": "poe2-helper", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        c = json.load(r)[0]
    return {"sha": c["sha"][:10], "date": c["commit"]["committer"]["date"],
            "message": c["commit"]["message"].split("\n")[0][:120]}


def installed(root):
    """Where the PoB copy in use came from and how new its data is."""
    try:
        with open(os.path.join(root, MARK), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        pass
    try:   # copies from before this feature, or a PoB the user installed: the files' own time is the best guess
        return {"branch": None, "date": _iso(os.path.getmtime(os.path.join(root, "manifest.xml"))), "guess": True}
    except Exception:
        return {"branch": None, "date": None, "guess": True}


def mark(root, branch):
    """Called right after a download: remember which branch and which data it was."""
    info = {"branch": branch, "date": _iso(time.time()), "downloaded": _iso(time.time())}
    try:
        info.update(latest_data_commit(branch))
    except Exception:
        pass
    with open(os.path.join(root, MARK), "w", encoding="utf-8") as f:
        json.dump(info, f)
    return info


def check(root):
    inst = installed(root)
    CHECK["installed"] = inst
    out, err = {}, None
    for b in BRANCHES:
        try:
            out[b] = latest_data_commit(b)
            out[b]["ko"] = BRANCHES[b]
        except Exception as ex:
            err = f"업데이트 확인 실패: {ex}"
    CHECK.update(branches=out, error=err if not out else None, checked=_iso(time.time()))
    mine = inst.get("branch") or "master"      # the bell is for the branch in use; dev changes almost daily
    CHECK["newer"] = [b for b, c in out.items() if b == mine and inst.get("date") and c["date"] > inst["date"]
                      and c.get("sha") != inst.get("sha")]
    return CHECK


def check_async(root):
    threading.Thread(target=lambda: check(root), daemon=True).start()


# ----------------------------------------------------------------------------------------------
def apply_overrides(engine, root, data_dir, log=lambda m: None):
    path = os.path.join(data_dir, "overrides.json")
    OVR["file"] = path
    if not os.path.exists(path):
        OVR.update(status="none", message="덮어쓰기 파일이 없습니다.", result=None)
        try:
            engine.call("apply_overrides", skills=[], nodes=[])     # clears what an earlier file put in
        except Exception:
            pass
        return OVR
    try:
        with open(path, encoding="utf-8") as f:
            o = json.load(f)
    except Exception as ex:
        OVR.update(status="error", message=f"overrides.json을 읽지 못했습니다: {ex}", result=None)
        return OVR
    inst = installed(root)
    made = o.get("created") or _iso(os.path.getmtime(path))
    if inst.get("date") and inst["date"] > made and not o.get("force"):
        engine.call("apply_overrides", skills=[], nodes=[])
        OVR.update(status="skipped", result=None,
                   message=f"쓰고 있는 PoB2 데이터({inst['date'][:10]})가 덮어쓰기({made[:10]})보다 새것이라 적용하지 않았습니다.")
        log("패치노트 덮어쓰기: " + OVR["message"])
        return OVR
    try:
        r = engine.call("apply_overrides", skills=o.get("skills") or [], nodes=o.get("nodes") or [])
    except Exception as ex:
        OVR.update(status="error", message=f"적용 실패: {ex}", result=None)
        return OVR
    n = len(r["skills"]) + len(r["nodes"])
    OVR.update(status="applied", result=r, note=o.get("note"),
               message=f"{o.get('note') or '패치노트 덮어쓰기'}: {n}건 적용" + (f", {len(r['missed'])}건은 찾지 못함" if r["missed"] else ""))
    log(OVR["message"])
    return OVR


def status():
    return {"check": CHECK, "overrides": OVR}
