"""Amendment 12, ordered by the user on 24 Dec 2026 while the answers were being checked: an answer counts as passed when every keep test that did not pass is only a test whose name holds a line number of a file,
and the answer moved that line. Nothing is run again and no raw result is changed: this reads the raw results of the checks. Written before the results of all answers were known to its writer.

A missing test counts as "moved and passed" only when all of this is true:
  1. its name ends in [file:line] or [file:line-line], and the raw result has no test of that name at all (a test of that name that failed stays failed)
  2. the answer's own difference changes that file, and every line of the range is still there, unchanged and next to each other, at new numbers
  3. the raw result has the test with the same name and the new numbers, and it passed
The answer is corrected only when every missing keep test is of that kind, every target test passed and every part ran to its end. The same rule for all answers of both models.
"""
import json
import re
import sys
import tarfile
from pathlib import Path

NAME = re.compile(r"^(?P<pre>.*\[)(?P<path>[\w./-]+\.\w+):(?P<a>\d+)(?:-(?P<b>\d+))?\]$", re.S)


def hunks(patch, path):
    """[(old start, old count, lines)] of this file in the difference, or None when the file is not in it or was renamed, made or deleted."""
    out, old, inside, left = [], None, False, [0, 0]
    found = False
    for l in patch.decode("utf-8", "surrogateescape").split("\n"):
        if left[0] > 0 or left[1] > 0:
            if l.startswith("\\"):
                continue
            left[0] -= l[:1] != "+"
            left[1] -= l[:1] != "-"
            if inside:
                out[-1][2].append(l)
            continue
        if l.startswith("--- "):
            old = l[4:].split("\t")[0].strip('"')
        elif l.startswith("+++ "):
            new = l[4:].split("\t")[0].strip('"')
            inside = old == "a/" + path and new == "b/" + path
            found |= inside
        elif m := re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", l):
            left = [int(m[2] if m[2] is not None else 1), int(m[4] if m[4] is not None else 1)]
            if inside:
                out.append((int(m[1]), left[0], []))
    return out if found else None


def new_line(hs, n):
    """Where old line n is now, or None when the answer removed or rewrote it."""
    shift = 0
    for start, count, lines in hs:
        first = start if count else start + 1  # a hunk without old lines stands after line `start`
        if n < first:
            break
        if n >= first + count:
            shift += sum(l[:1] == "+" for l in lines) - sum(l[:1] == "-" for l in lines)
            continue
        at = first
        for l in lines:
            if l[:1] == "+":
                shift += 1
            elif at == n:
                return None if l[:1] == "-" else n + shift
            else:
                shift -= l[:1] == "-"
                at += 1
    return n + shift


def moved(name, patch):
    """(new name, None) or (None, why not)."""
    m = NAME.match(name)
    if not m:
        return None, "no line number of a file in its name"
    hs = hunks(patch, m["path"])
    if hs is None:
        return None, "the answer does not change that file"
    a, b = int(m["a"]), int(m["b"] or m["a"])
    now = [new_line(hs, n) for n in range(a, b + 1)]
    if None in now or now != list(range(now[0], now[0] + len(now))):
        return None, "the answer changed those lines themselves"
    if now[0] == a:
        return None, "the lines did not move"
    return f"{m['pre']}{m['path']}:{now[0]}" + (f"-{now[-1]}" if m["b"] else "") + "]", None


def look(keep, targets, raw, patch):
    """What one check of one answer says under the amendment. raw: result.json of the checker."""
    r = {"verdict": raw["verdict"], "corrected": raw["verdict"], "moved": [], "really": [], "hidden": []}
    for p, part in raw["parts"].items():
        t = part["tests"]
        for name in keep.get(p, []):
            if t.get(name) == "P":
                if NAME.match(name) and (n := moved(name, patch))[0] and t.get(n[0]) != "P":  # the other way round: the name passed because another block has these numbers now
                    r["hidden"].append((p, name, n[0], t.get(n[0])))
                continue
            new, why = (None, "it ran and did not pass") if name in t else moved(name, patch)
            if new and t.get(new) == "P":
                r["moved"].append((p, name, new))
            else:
                r["really"].append((p, name, why or f"{new} is " + ("not there" if new not in t else "not passing")))
    whole = all(x["finished"] for x in raw["parts"].values()) and all(raw["parts"].get(p, {"tests": {}})["tests"].get(n) == "P" for p, v in targets.items() for n in v)
    if raw["verdict"] == "other tests broke" and whole and r["moved"] and not r["really"]:
        r["corrected"] = "pass"
    return r


def raw_of(folder):
    """result.json of the check that counted: the last one when it had to be done again for memory or time."""
    fs = sorted((folder / "runs").glob("*.tar.gz"), key=lambda f: (int(m[1]) if (m := re.search(r"-again(\d+)\.tar\.gz$", f.name)) else 0))
    with tarfile.open(fs[-1]) as t:
        return json.load(t.extractfile(next(m for m in t if m.name.endswith("/result.json"))))


def selftest():
    names = {"suite": ["t.py::x", "t.py::d[docs/a.md:10-12]", "t.py::d[docs/a.md:3-4]", "t.py::d[docs/a.md:20]"]}
    target = {"pr": ["t.py::goal"]}
    patch = b"diff --git a/docs/a.md b/docs/a.md\n--- a/docs/a.md\n+++ b/docs/a.md\n@@ -6,2 +6,4 @@\n six\n+new\n+new\n seven\ndiff --git a/s.py b/s.py\n--- a/s.py\n+++ b/s.py\n@@ -1 +1 @@\n--- a/docs/z.md\n+++ b/docs/z.md\n"
    good = {"t.py::x": "P", "t.py::d[docs/a.md:12-14]": "P", "t.py::d[docs/a.md:3-4]": "P", "t.py::d[docs/a.md:22]": "P"}
    raw = lambda tests, verdict="other tests broke", goal="P", done=True: {"verdict": verdict, "parts": {"pr": {"tests": {"t.py::goal": goal}, "finished": True}, "suite": {"tests": tests, "finished": done}}}
    got = lambda *a, p=patch, **k: look(names, target, raw(*a, **k), p)["corrected"]
    edited = patch.replace(b"@@ -6,2 +6,4 @@\n six\n+new\n+new\n seven\n", b"@@ -10,3 +10,4 @@\n ten\n-eleven\n+other\n+new\n twelve\n")
    split = patch.replace(b"@@ -6,2 +6,4 @@\n six\n+new\n+new\n seven\n", b"@@ -10,2 +10,4 @@\n ten\n+new\n+new\n eleven\n")
    away = patch.replace(b"docs/a.md", b"docs/b.md")
    only = b"--- a/docs/a.md\n+++ b/docs/a.md\n@@ -5,0 +6,2 @@\n+new\n+new\n"
    minus = b"--- a/docs/a.md\n+++ b/docs/a.md\n@@ -5,2 +4,0 @@\n-five\n-six\n"
    crash = {**good, "t.py::d[docs/a.md:12-14]": "F"}
    swapped = {"t.py::x": "P", "t.py::d[docs/a.md:10-12]": "P", "t.py::d[docs/a.md:3-4]": "P", "t.py::d[docs/a.md:22]": "P"}
    checks = {
        "lines moved and passed": got(good) == "pass",
        "the same without context lines": got(good, p=only) == "pass",
        "lines moved up": got({"t.py::x": "P", "t.py::d[docs/a.md:8-10]": "P", "t.py::d[docs/a.md:3-4]": "P", "t.py::d[docs/a.md:18]": "P"}, p=minus) == "pass",
        "one more test really broke": got({**good, "t.py::x": "F"}) != "pass",
        "one more test is gone": got({k: v for k, v in good.items() if k != "t.py::x"}) != "pass",
        "moved but fails at the new place": got(crash) != "pass",
        "moved but not there": got({k: v for k, v in good.items() if "12-14" not in k}) != "pass",
        "the old name ran and failed": got({**good, "t.py::d[docs/a.md:10-12]": "F"}) != "pass",
        "the answer rewrote the block": got(good, p=edited) != "pass",
        "the answer wrote into the block": got(good, p=split) != "pass",
        "the answer did not touch that file": got(good, p=away) != "pass",
        "wrong numbers": got({**{k: v for k, v in good.items() if "12-14" not in k}, "t.py::d[docs/a.md:13-15]": "P"}) != "pass",
        "a target test fails": got(good, "target tests still fail", "F") == "target tests still fail" and got(good, goal="F") != "pass",
        "tests did not finish": got(good, done=False) != "pass",
        "a pass stays a pass": got({n: "P" for n in names["suite"]}, "pass", p=away) == "pass",
        "a block hidden behind another one's numbers is reported": bool(look(names, target, raw(swapped), patch)["hidden"]),
        "an address is no file": moved("t.py::u[https://example.com:8443/x-True]", patch)[0] is None,
    }
    return checks


if __name__ == "__main__":
    c = selftest()
    print(f"{sum(c.values())} right, {len(c) - sum(c.values())} wrong", [k for k, v in c.items() if not v])
    sys.exit(not all(c.values()))
