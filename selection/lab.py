"""Drives the real attempt()/validate()/check() on made-up repositories. Only the GitHub parts are replaced."""
import json, os, shutil, subprocess, sys, time
from pathlib import Path
import build_tasks as b
import count_pool as cp
LAB = b.WORK / f"lab{int(time.time())}"  # a new folder every time
G = {**os.environ, "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@x", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x",
     "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z"}
def git(d, *a, inp=None, date=None):
    p = subprocess.run(["git", "-C", str(d), "-c", "core.autocrlf=false", "-c", "core.quotepath=false", *a], capture_output=True, env={**G, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else G, input=inp)
    if p.returncode: raise RuntimeError(p.stderr.decode())
    return p.stdout
def put(d, tree):
    for f, c in tree.items():
        p = d / f
        if c is None:
            p.unlink()
            if p.parent != d and not any(p.parent.iterdir()): p.parent.rmdir()
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(c if isinstance(c, bytes) else c.encode())
def make(name, old, fix, date=None):
    d = LAB / name / "repo"; d.mkdir(parents=True)
    git(d, "init", "-q"); put(d, old); git(d, "add", "-A", "-f"); git(d, "commit", "-qm", "old", date=date); base = git(d, "rev-parse", "HEAD").decode().strip()
    put(d, fix); git(d, "add", "-A", "-f"); git(d, "commit", "-qm", "fix"); merge = git(d, "rev-parse", "HEAD").decode().strip()
    files = [x for x in git(d, "diff", "--name-only", "-z", "-M", base, merge).decode().split("\0") if x]
    issue = {"number": 1, "title": "t", "body": "b", "createdAt": "2026-12-01T00:00:00Z"}
    (LAB / name / "pr.json").write_text(json.dumps({"pr": {"mergeCommit": {"oid": merge}, "commits": {"nodes": [1]}, "files": {"totalCount": -1}, "createdAt": "2026-12-01T00:00:00Z",
        "closingIssuesReferences": {"nodes": [issue]}}, "files": [{"filename": f, "additions": 0, "deletions": 0} for f in files]}))
    return d, base, merge
cp.saved = lambda key, n=None: LAB / key / "pr.json"
b.fetch = lambda name, merge, commits: LAB / name.split("/")[1] / "repo"
b.released = lambda *a: "1.0.0"
def attempt(name, old, fix, date=None):
    make(name, old, fix, date)
    r = b.attempt({"repo": "lab/" + name, "pr": 1, "key": name, "no_patch": 0, "gap_minutes": 0, "gap_under_10_min": False, "lines": 1}, LAB / "out")
    return r
def patch(name, tree, extra=()):
    """What a model's answer looks like: git diff of the old commit against its edited tree."""
    d = LAB / name / "repo"; git(d, "checkout", "-q", "-f", "HEAD~1"); put(d, tree); git(d, "add", "-A", "-f")
    out = git(d, "diff", "--cached", "--binary", *extra); git(d, "reset", "-q", "--hard"); git(d, "checkout", "-q", "-f", "-"); return out
def score(name, label, p):
    folder = LAB / "out" / f"{name[:24]}-1"
    t = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    job = {"dir": folder, "work": b.WORK / "t" / f"{folder.name}-{label}", "image": t["image"], "overlay_files": t["overlay_files"]}
    try:
        r = b.check(job, label, p, t["parts"], t["targets"], t["keep"], False)
        return r["verdict"]
    except Exception as e:
        return f"{type(e).__name__} {str(e)[-300:]!r}"
