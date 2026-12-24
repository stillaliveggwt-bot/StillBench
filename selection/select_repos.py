"""Round 2: the first round's rule for choosing repos (bughunt_setup/select_repos.py), walked further down the same ranking.

Same rule: walk PyPI's most-downloaded packages in order; keep a package if its newest release was uploaded on or after 2026-11-01,
ships only a pure-Python wheel, and links to a GitHub repo not already kept.
Changed: the 233 repos of round 1 stay as they are, in their order; the walk goes on from place 901 until --want repos are kept.

  python -X utf8 round2/select_repos.py rank                 save the ranking and compare its first 900 places with round 1
  python -X utf8 round2/select_repos.py walk --want 800      write eligible.json and repo_log.jsonl
"""
import argparse
import json
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent.resolve()
ROUND1 = HERE.parent / "pilot" / "eligible.json"
FIRST = 900  # places that round 1 walked


def get(u, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "bughunt-builder"}), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except (OSError, ValueError):
            pass
        time.sleep(1 + 2 * i)
    raise RuntimeError("no answer: " + u)


def look(job):
    place, name = job
    d = get(f"https://pypi.org/pypi/{name}/json")
    row = {"place": place, "package": name, "repo": None}
    if d is None:
        return {**row, "why": "not on PyPI"}
    files, info = d["urls"], d["info"]
    if not files:
        return {**row, "why": "no files"}
    when = max(f["upload_time"] for f in files)[:10]
    wheels = [f["filename"] for f in files if f["filename"].endswith(".whl")]
    urls = [info.get("home_page") or ""] + list((info.get("project_urls") or {}).values())
    repo = next((m[1].removesuffix(".git").lower() for u in urls if (m := re.search(r"github\.com/([\w.-]+/[\w.-]+)", u or ""))
                 and not m[1].lower().startswith("sponsors/")), None)
    row["released"] = when
    if when < "2026-11-01":
        return {**row, "why": "old release"}
    if not wheels or any("none-any" not in w for w in wheels):
        return {**row, "why": "not pure Python"}
    if not repo:
        return {**row, "why": "no GitHub link"}
    return {**row, "repo": repo, "why": "kept"}


def rank():
    d = get("https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json")
    (HERE / "ranking.json").write_text(json.dumps({"last_update": d.get("last_update"), "packages": [r["project"] for r in d["rows"]]}), encoding="utf-8")
    names, old = [r["project"] for r in d["rows"]], json.loads(ROUND1.read_text(encoding="utf-8"))
    place = {n: i + 1 for i, n in enumerate(names)}
    at = [place.get(x["package"]) for x in old]
    print("ranking of", d.get("last_update"), len(names), "packages; round 1 repos:", len(old), "| not in the ranking:", at.count(None),
          "| in the same order:", at == sorted(at, key=lambda x: x or 0), "| lowest place:", max(x or 0 for x in at))


def walk(want):
    names = json.loads((HERE / "ranking.json").read_text(encoding="utf-8"))["packages"]
    old = json.loads(ROUND1.read_text(encoding="utf-8"))
    keep, seen, log, i = [{**x, "round1": True} for x in old], {x["repo"] for x in old}, [], FIRST
    with ThreadPoolExecutor(24) as p:
        while len(keep) < want and i < len(names):
            for r in p.map(look, [(i + k + 1, n) for k, n in enumerate(names[i:i + 480])]):
                if len(keep) == want:
                    break
                if r["repo"] in seen:
                    r["why"] = "repo already kept"
                elif r["repo"]:
                    seen.add(r["repo"])
                    keep.append({"package": r["package"], "repo": r["repo"], "released": r["released"], "place": r["place"], "round1": False})
                log.append(r)
            i += 480
            print("place", log[-1]["place"], "repos", len(keep), flush=True)
    (HERE / "repo_log.jsonl").write_text("".join(json.dumps(x) + "\n" for x in log), encoding="utf-8")
    (HERE / "eligible.json").write_text(json.dumps(keep, indent=1), encoding="utf-8")
    print(len(keep), "repos;", len(log), "more packages looked at, down to place", log[-1]["place"], dict(Counter(x["why"] for x in log)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["rank", "walk"])
    ap.add_argument("--want", type=int, default=800)
    a = ap.parse_args()
    rank() if a.step == "rank" else walk(a.want)
