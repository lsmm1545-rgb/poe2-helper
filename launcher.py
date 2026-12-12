"""Start the helper after fetching a newer version of the helper itself, if one was published.

Where updates come from: update_source.json ({"repo": "owner/name", "branch": "main"}), a public GitHub repository.
What can change: only the files listed in that repository's version.json (program files). The user's data
(data/, config.json), the bundled Python (python/) and PoB2 (pob2/, it has its own updater) are never touched.
Every file is checked against its SHA-256 from version.json before anything is replaced, and the files of one
version are all taken from the same commit. Without internet, or if anything goes wrong, the helper just starts
as it is. Messages go to data/update.log.
"""
import hashlib, json, os, runpy, shutil, sys, tempfile, time, urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(APP_DIR, "data")
PROTECTED = ("data/", "python/", "pob2/", "config.json", "update_source.json")
UA = {"User-Agent": "poe2-helper-updater"}


def log(msg):
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, "update.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def get(url, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def safe(rel):
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or ":" in rel or ".." in rel.split("/") or any(rel == p.rstrip("/") or rel.startswith(p) for p in PROTECTED):
        return None
    return os.path.join(APP_DIR, *rel.split("/"))


def update():
    src = read_json(os.path.join(APP_DIR, "update_source.json"))
    if not src or not src.get("repo"):
        return
    repo, branch = src["repo"], src.get("branch") or "main"
    local = read_json(os.path.join(APP_DIR, "version.json"), {"version": 0, "files": {}})
    commit = json.loads(get(f"https://api.github.com/repos/{repo}/commits/{branch}", timeout=5))["sha"]
    raw = f"https://raw.githubusercontent.com/{repo}/{commit}/"
    remote = json.loads(get(raw + "version.json"))
    if int(remote.get("version", 0)) <= int(local.get("version", 0)):
        return
    staged, tmp = [], tempfile.mkdtemp(prefix="poe2upd_")
    try:
        for rel, want in remote["files"].items():
            dst = safe(rel)
            if dst is None:
                log("건너뜀(보호된 경로): " + rel)
                continue
            if os.path.exists(dst) and sha256(dst) == want:
                continue
            body = get(raw + urllib.request.quote(rel), timeout=30)
            if hashlib.sha256(body).hexdigest() != want:
                raise RuntimeError("파일 확인 실패: " + rel)
            p = os.path.join(tmp, str(len(staged)))
            with open(p, "wb") as f:
                f.write(body)
            staged.append((p, dst))
        # everything downloaded and checked: now put it in place
        for p, dst in staged:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(p, dst)
        for rel in set(local.get("files", {})) - set(remote["files"]):
            dst = safe(rel)
            if dst and os.path.isfile(dst):
                os.remove(dst)
        with open(os.path.join(APP_DIR, "version.json"), "w", encoding="utf-8") as f:
            json.dump(remote, f, ensure_ascii=False, indent=1)
        log("업데이트 완료: 버전 %s → %s (파일 %d개)" % (local.get("version"), remote.get("version"), len(staged)))
        with open(os.path.join(DATA, "update_note.json"), "w", encoding="utf-8") as f:
            json.dump({"from": local.get("version"), "to": remote.get("version"), "note": remote.get("note", ""), "at": time.time()}, f, ensure_ascii=False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    os.chdir(APP_DIR)
    if "--no-update" not in sys.argv:
        try:
            update()
        except Exception as ex:      # no internet, GitHub down, ...: start the version that is here
            log("업데이트 확인 실패(그대로 시작합니다): %s" % ex)
    sys.argv = [os.path.join(APP_DIR, "app.py")] + [a for a in sys.argv[1:] if a != "--no-update"]
    sys.path.insert(0, APP_DIR)
    runpy.run_path(sys.argv[0], run_name="__main__")
