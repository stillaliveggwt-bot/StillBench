"""Every bug that was used or tried before round 2, from the saved files of round 1 (read only). Writes used_before.json.

Sources: the 34 bugs of the bug hunt (2 of them were the rehearsal), every bug in a docker_log or rule9_log of round 1, and every task folder
that round 1 ever built. Results of the exam are not read. A bug counts as the same if the PR, the commit or the issue is the same.
"""
import json
import re
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent.resolve()
P = HERE.parent / "pilot"
rows = lambda f: [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
norm = lambda x: re.sub(r"[-_.]+", "-", x).lower()

pool = rows(P / "pool_log.jsonl")
key = {r["name"].lower(): r["repo"] for f in (P / "pool").glob("r[0-9][0-9][0-9].json") if (r := json.loads(f.read_text(encoding="utf-8"))).get("name")}
found = defaultdict(set)
for f in sorted(P.glob("*_log*.jsonl")) + sorted(P.glob("superseded/**/*_log*.jsonl")):
    if f.name.startswith(("docker_log", "rule9_log")):
        for x in rows(f):
            found[x["repo"].lower(), x["pr"]].add("tried in Docker")
short = defaultdict(set)
for x in pool:
    short[f"{norm(x['repo'].split('/')[1])}-{x['pr']}"].add((x["repo"].lower(), x["pr"]))
lost = []
for d in [P / "tasks", *P.glob("superseded/tasks_*"), P / "trial", P / "rehearsal"]:
    for f in d.glob("*-[0-9]*") if d.exists() else []:
        hit = short.get(re.sub(r"^(.*)-(\d+)$", lambda m: norm(m[1]) + "-" + m[2], f.name), set())
        if len(hit) == 1:
            found[next(iter(hit))].add("task folder built")
        else:
            lost.append((f.name, sorted(hit)))
commits = defaultdict(set)
for x in json.loads((P / "pool" / "used_before.json").read_text(encoding="utf-8")):
    for n in x["prs"]:
        found[x["repo"], n].add("bug hunt")
        commits[x["repo"], n].add(x["commit"])
issue = {(x["repo"].lower(), x["pr"]): x["issue"] for x in pool}
out = [{"repo": r, "key": key.get(r, r), "pr": n, "issue": issue.get((r, n)), "commits": sorted(commits[r, n]), "why": sorted(w)} for (r, n), w in sorted(found.items())]
(HERE / "used_before.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(len(out), "bugs:", {w: sum(w in x["why"] for x in out) for w in ("tried in Docker", "task folder built", "bug hunt")}, "| folders with no match:", lost)
