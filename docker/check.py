"""Runs inside a fresh container of a task image. Applies a patch, puts the real test files in place, runs the tests.

job.json: overlay_re, overlay_files, parts [{name, seconds, runs: [{cwd, args}]}], targets/keep (ids by part) or null, stop_early, messages
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tarfile
from pathlib import Path
import time

G, OUT = "/grade/", "/tmp/_pilot_out/"
os.makedirs(OUT)
job = json.load(open(G + "job.json"))
res = {"parts": {}}


def git(*a):
    return subprocess.run(["git", *a], cwd="/work", capture_output=True, text=True)


def finish(verdict=None):
    res["verdict"] = verdict
    json.dump(res, open(OUT + "result.json", "w"))
    raise SystemExit(0)


named = set()  # every file the patch names: .gitignore cannot hide these
if os.path.getsize(G + "patch.diff"):
    named = {x.split("\t")[-1] for x in git("apply", "--numstat", "-z", G + "patch.diff").stdout.split("\0")}
    p = git("apply", "--binary", "--whitespace=nowarn", G + "patch.diff")
    if p.returncode:
        res["patch_error"] = p.stderr[-2000:]
        finish("patch does not apply")
want = set(job["overlay_files"])
for f in named.union(git("ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout.split("\0")):
    if f and f not in want and re.search(job["overlay_re"], f) and os.path.lexists("/work/" + f):
        os.remove("/work/" + f)
with tarfile.open(G + "overlay.tar") as t:
    for m in t:
        there = "/work/" + m.name
        for up in list(Path(m.name).parents)[:-1]:  # a folder of the tests that a patch turned into a file
            if os.path.lexists(f"/work/{up}") and not os.path.isdir(f"/work/{up}"):
                os.remove(f"/work/{up}")
        if os.path.isdir(there) and not os.path.islink(there) and not m.isdir():
            shutil.rmtree(there)
        elif os.path.lexists(there) and not m.isdir():
            os.remove(there)
        t.extract(m, "/work", filter="fully_trusted")


def pytest_once(name, run, i, seconds, plain):
    raw = f"{OUT}{name}{i}{'p' if plain else ''}"
    cmd = ["/opt/venv/bin/python", G + "run_tests.py", raw + ".jsonl", "1" if job.get("messages") else "0", "-q", "--maxfail=0", "--continue-on-collection-errors",
           *(["-o", "addopts="] if plain else []), *(["--tb=long"] if job.get("messages") else []), *run["args"]]
    with open(raw + ".log", "w") as log:
        p = subprocess.Popen(cmd, cwd="/work/" + run["cwd"], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            p.wait(seconds)
            late = False
        except subprocess.TimeoutExpired:
            late = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    lines = [json.loads(x) for x in open(raw + ".jsonl")] if os.path.exists(raw + ".jsonl") else []
    return lines, late, p.returncode


def part(p):
    start, tests, broken, done, late, started, killed = time.time(), {}, [], True, False, False, False
    codes = []
    for i, run in enumerate(p["runs"]):
        left = p["seconds"] - (time.time() - start)
        lines, late, code = pytest_once(p["name"], run, i, max(left, 1), False)
        if not any("id" in x or "collect" in x for x in lines) and not (code == 5 or late):  # pytest did not start with the project's own options
            lines, late, code = pytest_once(p["name"], run, i, max(p["seconds"] - (time.time() - start), 1), True)
        codes.append(code)
        killed = killed or (code == -signal.SIGKILL and not late)
        started = started or code == 5 or any("id" in x or "collect" in x for x in lines)
        pre = run["cwd"] + "::" if run["cwd"] else ""
        for x in lines:
            if "collect" in x:
                broken.append(pre + x["collect"])
            elif "id" in x and x["outcome"] != "rerun":
                k = pre + re.sub(r"\bat 0x[0-9a-fA-F]+", "at 0x", x["id"])  # an object's address differs in every run
                old = tests.get(k)
                now = "F" if x["outcome"] == "failed" else "P" if x["outcome"] == "passed" and x["when"] == "call" and not x["x"] else "S" if x["outcome"] == "skipped" or x["x"] else None
                if now and old != "F" and not (old == "S" and now == "P"):
                    tests[k] = now
        done = done and any(x.get("done") in (0, 1, 5) and not x.get("stopped") for x in lines)  # pytest also says "done" after pytest.exit() or its own crash
        if late:
            break
    return {"tests": tests, "broken_files": broken, "finished": done and not late, "started": started, "killed": killed, "timeout": late, "codes": codes, "seconds": round(time.time() - start, 1)}


for p in job["parts"]:
    r = res["parts"][p["name"]] = part(p)
    if job.get("targets") is not None:
        bad = [t for t in job["targets"].get(p["name"], []) if r["tests"].get(t) != "P"]
        lost = [t for t in job["keep"].get(p["name"], []) if r["tests"].get(t) != "P"]
        r["targets_not_passing"], r["keep_not_passing"] = bad, lost
        if (bad or lost or not r["finished"]) and job.get("stop_early"):
            finish("target tests still fail" if bad else "other tests broke" if lost else "tests did not finish")
if job.get("targets") is None:
    finish()
parts = res["parts"].values()
finish("target tests still fail" if any(r["targets_not_passing"] for r in parts) else "other tests broke" if any(r["keep_not_passing"] for r in parts)
       else "tests did not finish" if not all(r["finished"] for r in parts) else "pass")
