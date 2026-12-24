"""Round 2: audit the validated tasks, then lock their names and the 10 for the stability runs. No model is called.

  python -X utf8 lock_tasks.py audit   look inside every image for anything of the answer
  python -X utf8 lock_tasks.py lock    write TASKS.json and TASKS.sha256 (refuses to overwrite)
"""
import hashlib
import json
import random
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import build_tasks as b
import count_pool as cp
import walk as w

HERE = Path(__file__).parent.resolve()


def chosen():
    """The tasks as walk.py's log gives them: the first valid bugs in the locked order, at most 40, only what was finished in time."""
    walk = w.saved_walk(HERE / "walk_log.jsonl")
    out = [(t, walk.done["built", t["repo"], t["pr"]]) for t in walk.chosen()]
    last = [json.loads(x) for x in walk.log.read_text(encoding="utf-8").splitlines()][-1]
    assert last["event"] == "end" and last["how"] in ("FULL", "TIME, ENOUGH", "LIST AT ITS END"), "the walk has not ended"
    assert last["chosen"] == [[t["repo"], t["pr"]] for t, _ in out], "the log and the walk's last word differ"
    assert b.LEAST <= len(out) <= b.WANT, f"{len(out)} tasks"
    assert not last["unsettled_projects"] or walk.late(), f"unsettled: {last['unsettled_projects']}"
    return out


def added(diff):
    return {x[1:].strip() for x in diff.splitlines() if x.startswith("+") and not x.startswith("+++")}


def own_names(repo, d, base):
    """Names of the packages that are built from this project, as `-` and small letters."""
    p = b.sh(["git", "-C", d, "grep", "-hE", r"^\s*name\s*=", base, "--", "*pyproject.toml", "*setup.cfg", "*setup.py"], check=False)
    assert p.returncode in (0, 1), b.text(p.stderr)[-300:]  # 1: nothing found
    return {re.sub(r"[-_.]+", "-", x).lower() for x in [repo.split("/")[1], *re.findall(r"""name\s*=\s*["']?([\w.-]+)""", b.text(p.stdout))]}


def clear(t, found, lines, own):
    """audit_inside.py also flags compiled files in which everyday names of the fix happen to occur. A flagged file is cleared only if no new line of the fix or its tests is in it, and
    it is byte for byte the file of the base image, which knows no task, or the untouched file of a published package that is not built from this project."""
    job = json.dumps({"paths": [p for p in found if "!" not in p and not p.startswith("git:")], "lines": sorted(lines)}).encode()
    here, base = (json.loads(b.text(b.sh([b.DOCKER, "run", "--rm", "-i", "--network", "none", "--user", "root", "-v", f"{HERE / 'audit_flagged.py'}:/flagged.py:ro", image, "/usr/local/bin/python3", "/flagged.py"],
                                         input=job, timeout=600).stdout)) for image in (t["image_id"], f"pilot-base:{t['python']}"))
    out = {}
    for p, x in here.items():
        if not x["lines"]:
            if base.get(p, {}).get("sha256") == x["sha256"]:
                out[p] = "the base image's own file"
            elif x["as_published"] and re.sub(r"[-_.]+", "-", x["package"]).lower() not in own:
                out[p] = f"the untouched file of the package {x['package']}"
    return out


def audit(item):
    """Looks for every changed file as it is after the fix, tests included, in every file of the image. See audit_inside.py for what counts as a copy."""
    _, r = item
    folder = HERE / "tasks" / r["folder"]
    t = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    d = b.fetch(t["repo"], t["merge"], 1)
    before = b.text(b.git(d, "archive", "--format=tar", t["base"], timeout=900))
    old_names, files = set(re.findall(r"[^\W\d]\w{5,}", before)), {}
    for f in (x for x in b.text(b.git(d, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=AM", t["base"], t["merge"])).split("\0") if x):
        after = b.text(b.git(d, "show", f"{t['merge']}:{f}"))
        lines = {x for x in map(str.strip, after.split("\n")) if len(x) >= 12 and re.search(r"\w{3}", x) and "\0" not in x}
        names = set(re.findall(r"[^\W\d]\w{5,}", after))
        files[f] = {"all_lines": sorted(lines), "new_lines": sorted(x for x in lines if x not in before), "all_names": sorted(names),
                    "new_names": sorted(x for x in names - old_names if "_" in x or re.search(r"[a-z][A-Z]", x))}
    p = b.sh([b.DOCKER, "run", "--rm", "-i", "--network", "none", "--user", "root", "-v", f"{HERE / 'audit_inside.py'}:/audit.py:ro", t["image_id"], "/usr/local/bin/python3", "/audit.py"],
             input=json.dumps({"files": files}).encode(), timeout=1800)
    got = json.loads(b.text(p.stdout))
    cleared = clear(t, got["found"], set().union(*(x["new_lines"] for x in files.values())), own_names(t["repo"], d, t["base"])) if got["found"] else {}
    env = lambda image: json.loads(b.text(b.sh([b.DOCKER, "image", "inspect", "-f", "{{json .Config.Env}}", image]).stdout))
    checks = {"one_commit": got["commits"] == 1, "no_remote": got["remotes"] == 0, "one_ref": got["stash_or_notes"] == 1, "every_file_read": not got["unread"],
              "something_to_look_for": any(x["new_lines"] or x["new_names"] for x in files.values()), "environment_as_base": env(t["image_id"]) == env(f"pilot-base:{t['python']}"),
              "no_copy_of_the_answer": not set(got["found"]) - set(cleared)}
    return t["id"], all(checks.values()), {"image_id": t["image_id"], "looked_for": {f: [len(x["new_lines"]), len(x["new_names"])] for f, x in files.items()}, "files_read": got["files"],
                                           "failed": [k for k, v in checks.items() if not v], "copies": {p: x for p, x in list(got["found"].items())[:40] if p not in cleared}, "cleared": cleared, "everyday_lines_elsewhere": got["everyday"], "unread": got["unread"][:5]}


def main(what):
    items = chosen()
    if what == "audit":
        with ThreadPoolExecutor(4) as p:
            rows = list(p.map(audit, items))
        for r in rows:
            print("ok " if r[1] else "BAD", r[0], json.dumps(r[2], ensure_ascii=False)[:1200])
        (HERE / "audit.json").write_text(json.dumps([{"id": i, "ok": k, **x} for i, k, x in rows], indent=1), encoding="utf-8")
        sys.exit(0 if all(r[1] for r in rows) else 1)
    out, sums = HERE / "TASKS.json", HERE / "TASKS.sha256"
    assert not out.exists(), "already locked"
    audited = {(x["id"], x["image_id"]) for x in json.loads((HERE / "audit.json").read_text(encoding="utf-8")) if x["ok"]}
    sha = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    tasks = []
    for bug, r in items:
        d = HERE / "tasks" / r["folder"]
        t = json.loads((d / "task.json").read_text(encoding="utf-8"))
        assert (t["id"], t["image_id"]) in audited, t["id"]
        tasks.append({k: t[k] for k in ("id", "repo", "pr", "issue", "title", "issue_opened", "pr_opened", "gap_minutes", "gap_under_10_min", "base", "merge", "python",
                                        "image", "image_id", "targets_only_in_files_not_loading_before")}
                     | {"loop": bug["loop"], "place": bug["place"], "recipe": b.recipe(), "lines": t["lines"], "folder": r["folder"], "targets": sum(map(len, t["targets"].values())), "keep": len(set().union(*t["keep"].values())),
                        "sha256": {f: sha(d / f) for f in ("task.json", "overlay.tar", "gold.patch")}})
    tasks.sort(key=lambda t: t["id"])
    ids = [t["id"] for t in tasks]
    assert len(set(ids)) == len(ids) and max(Counter(t["repo"] for t in tasks).values()) <= b.PER_REPO
    before = {(x["repo"].lower(), x["pr"]) for x in cp.used_before()}
    assert not [t["id"] for t in tasks if (t["repo"].lower(), t["pr"]) in before], "a bug that was used before"
    stability = random.Random(b.SEED).sample(ids, 10)
    out.write_text(json.dumps({"seed": b.SEED, "recipe": b.recipe(), "stability": stability, "tasks": tasks}, ensure_ascii=False, indent=1), encoding="utf-8")
    files = [out, HERE / "walk_log.jsonl", HERE / "judged_log.jsonl", HERE / "audit.json", HERE / "lock_tasks.py", HERE / "audit_inside.py", HERE / "audit_flagged.py", HERE / "RULES.md", HERE / "build_tasks.py", HERE / "walk.py", HERE / "count_pool.py", HERE / "pool_log.jsonl", HERE / "more.py", *sorted((HERE / "more").glob("*.*")), *sorted((HERE / "judge").glob("*.py")), *sorted((HERE / "judge").glob("*.txt")), *sorted((HERE / "rule9").glob("*.py")), *sorted((HERE / "docker").glob("*"))]
    sums.write_text("".join(f"{sha(f)} *{f.relative_to(HERE).as_posix()}\n" for f in files if f.is_file()), encoding="utf-8", newline="\n")
    print("locked", len(ids), "tasks; stability:", stability)


if __name__ == "__main__":
    main(sys.argv[1])
