"""Round 2: count bugs that pass every rule in RULES.md section 3 that can be checked without Docker. Read-only GitHub calls through `gh`.

Round 1's count_pool.py with four changes: at least 20 lines (rule 3), every bug used or tried before is out (rule 6),
one project under two names counts once, and at most 3 bugs per repo in the summary.

  python -X utf8 count_pool.py fetch --eligible <eligible.json>   list merged PRs, then details of those that close an issue
  python -X utf8 count_pool.py count                              apply the rules to the saved data, write pool_log.jsonl
"""
import argparse
import calendar
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
RAW = HERE / "pool"
FROM, TO = "2026-11-01T00:00:00Z", "2026-12-22T23:59:59Z"
TEST = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|_tests?\.py$|(^|/)(conftest|tests?)\.py$")

LIST = """query($o:String!,$n:String!,$c:String){repository(owner:$o,name:$n){nameWithOwner isArchived defaultBranchRef{name}
 pullRequests(states:MERGED,first:100,after:$c,orderBy:{field:CREATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor}
 nodes{number title createdAt mergedAt baseRefName closingIssuesReferences(first:1){totalCount}}}}}"""
FIELDS = """number title createdAt mergedAt mergeCommit{oid} labels(first:20){nodes{name}} commits(first:100){nodes{commit{oid}}}
 files(first:100){totalCount nodes{path additions deletions changeType}}
 closingIssuesReferences(first:10){totalCount nodes{number title body createdAt lastEditedAt repository{nameWithOwner}
 issueType{name} labels(first:20){nodes{name}}}}"""


def gh(args, tries=5):
    for i in range(tries):
        p = subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8", timeout=90)
        try:
            d = json.loads(p.stdout)
            if p.returncode == 0 and not (isinstance(d, dict) and d.get("errors")):
                return d
        except ValueError:
            pass
        if "NOT_FOUND" in p.stdout or "Could not resolve" in p.stderr or "HTTP 404" in p.stderr:
            return None
        time.sleep(3 * 2 ** i if "rate limit" in (p.stderr + p.stdout).lower() else 1 + 2 * i)
    raise RuntimeError(f"gh failed: {args[:3]} {p.stderr[-200:]}")


def gql(query, tries=5, **v):
    a = ["graphql", "-f", "query=" + query]
    for k, x in v.items():
        if x is not None:
            a += ["-F" if isinstance(x, int) else "-f", f"{k}={x}"]
    return gh(a, tries)


def saved(repo, number=None):
    """Files are named by the repo's place in repos.json, because full names pass the Windows path limit."""
    i = json.loads((RAW / "repos.json").read_text(encoding="utf-8")).index(repo)
    return RAW / (f"r{i:03}.json" if number is None else f"r{i:03}_{number}.json")


def list_repo(repo):
    f = saved(repo)
    if f.exists():
        return
    o, n = repo.split("/")
    prs, cursor, meta = [], None, {}
    while True:
        d = gql(LIST, o=o, n=n, c=cursor)
        if d is None:
            meta = {"missing": True}
            break
        r = d["data"]["repository"]
        meta = {"name": r["nameWithOwner"], "default": (r["defaultBranchRef"] or {}).get("name"), "archived": r["isArchived"]}
        page = r["pullRequests"]
        prs += [x for x in page["nodes"] if x["createdAt"] >= FROM]
        if not page["pageInfo"]["hasNextPage"] or not page["nodes"] or page["nodes"][-1]["createdAt"] < FROM:
            break
        cursor = page["pageInfo"]["endCursor"]
    f.write_text(json.dumps({"repo": repo, **meta, "fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "prs": prs}), encoding="utf-8")


def rest_files(name, number):
    files, page = [], 1
    while True:
        got = gh([f"repos/{name}/pulls/{number}/files?per_page=100&page={page}"])
        files += [{k: x.get(k) for k in ("filename", "status", "additions", "deletions", "patch")} for x in got]
        if len(got) < 100 or page >= 30:
            return files
        page += 1


def detail(job):
    """Read up to 20 PRs of one repo in one call. Splits the batch if GitHub gives up on it."""
    repo, name, numbers = job
    numbers = [n for n in numbers if not saved(repo, n).exists()]
    if not numbers:
        return
    o, n = name.split("/")
    q = "query($o:String!,$n:String!){repository(owner:$o,name:$n){" + " ".join(f"p{x}:pullRequest(number:{x}){{{FIELDS}}}" for x in numbers) + "}}"
    try:
        d = gql(q, o=o, n=n, tries=2 if len(numbers) > 1 else 5)["data"]["repository"]
    except RuntimeError:
        if len(numbers) == 1:
            raise
        half = len(numbers) // 2
        detail((repo, name, numbers[:half]))
        return detail((repo, name, numbers[half:]))
    for x in numbers:
        pr = d[f"p{x}"]
        if pr["files"]["totalCount"] > 100:
            files, patched = rest_files(name, x), True
        else:
            files, patched = [{"filename": f["path"], "status": f["changeType"].lower().replace("deleted", "removed"),
                               "additions": f["additions"], "deletions": f["deletions"]} for f in pr["files"]["nodes"]], False
        saved(repo, x).write_text(json.dumps({"repo": repo, "name": name, "pr": pr, "files": files, "patched": patched}), encoding="utf-8")


def add_patches(job):
    """The diff text is only needed for PRs that pass every other rule."""
    repo, number, used = job
    f = saved(repo, number)
    d = json.loads(f.read_text(encoding="utf-8"))
    if not d["patched"] and not judge(d, used)[1]:
        d["files"], d["patched"] = rest_files(d["name"], number), True
        f.write_text(json.dumps(d), encoding="utf-8")


def used_before():
    """Bugs used or tried before round 2 (used_before.py)."""
    return json.loads((HERE / "used_before.json").read_text(encoding="utf-8"))


def fetch(eligible, workers):
    RAW.mkdir(exist_ok=True)
    repos = [x["repo"] for x in json.loads(Path(eligible).read_text(encoding="utf-8"))]
    (RAW / "repos.json").write_text(json.dumps(repos), encoding="utf-8")
    with ThreadPoolExecutor(workers) as p:
        list(p.map(list_repo, repos))
    print(len(repos), "repos listed", flush=True)
    jobs = []
    for r in repos:
        d = json.loads(saved(r).read_text(encoding="utf-8"))
        jobs += [(r, d["name"], x["number"]) for x in d["prs"]
                 if x["closingIssuesReferences"]["totalCount"] and x["mergedAt"] <= TO and x["baseRefName"] == d["default"]]
    print(len(jobs), "merged PRs close an issue; reading them", flush=True)
    groups = defaultdict(list)
    for r, name, x in jobs:
        groups[r, name].append(x)
    batches = [(r, name, xs[i:i + 20]) for (r, name), xs in groups.items() for i in range(0, len(xs), 20)]
    with ThreadPoolExecutor(workers) as p:
        list(p.map(detail, batches))
    used = used_before()
    print("details read; fetching diffs of those that pass the other rules", flush=True)
    with ThreadPoolExecutor(workers) as p:
        list(p.map(add_patches, [(r, x, used) for r, _, x in jobs]))
    print("done", flush=True)


def visible(body):
    return re.sub(r"<!--.*?-->", "", body or "", flags=re.S).strip()


def judge(d, used):
    """Every rule the PR fails, in the order of RULES.md."""
    pr, bad = d["pr"], []
    issue = min(pr["closingIssuesReferences"]["nodes"], key=lambda i: i["number"], default=None)
    py = [f for f in d["files"] if f["filename"].endswith(".py")]
    src = [f for f in py if not TEST.search(f["filename"])]
    tests = [f for f in py if TEST.search(f["filename"]) and f["status"] != "removed"]
    size = sum(f["additions"] + f["deletions"] for f in src)
    if not 1 <= len(src) <= 10:
        bad.append("3a source files not 1-10")
    if size > 400:
        bad.append("3b over 400 lines")
    if size < 20:
        bad.append("3d under 20 lines")
    if not tests:
        bad.append("3c no test change")
    if issue is None:
        return None, bad + ["2 issue not readable"], {}
    body = visible(issue["body"])
    if len(body) < 200:
        bad.append("4a issue under 200 characters")
    if issue["lastEditedAt"] and issue["lastEditedAt"] > pr["createdAt"]:
        bad.append("4b issue edited after the PR opened")
    shas = {c["commit"]["oid"] for c in pr["commits"]["nodes"]} | {(pr["mergeCommit"] or {}).get("oid") or "-"}
    hexes = re.findall(r"\b[0-9a-f]{7,40}\b", issue["body"] or "")
    if re.search(rf"(/pull/|#){pr['number']}\b", issue["body"] or "") or any(s.startswith(h) for h in hexes for s in shas):
        bad.append("5a issue links to the fix")
    lines = {x.strip() for x in (issue["body"] or "").splitlines()}
    where = {("test" if TEST.search(f["filename"]) else "source") for f in py for x in (f.get("patch") or "").splitlines()
             if x.startswith("+") and not x.startswith("+++") and len(x[1:].strip()) >= 25 and any(x[1:].strip() in y for y in lines)}
    if where:
        bad.append("5b issue contains a line the PR adds")
    if any({u["repo"], u["key"]} & {d["repo"].lower(), d["name"].lower()} and (pr["number"] == u["pr"] or issue["number"] == u["issue"] or shas & set(u["commits"])) for u in used):
        bad.append("6 used or tried before")
    labels = [x["name"].lower() for x in issue["labels"]["nodes"] + pr["labels"]["nodes"]]
    kind = ((issue["issueType"] or {}).get("name") or "").lower()
    feature = any(re.search(r"feature|enhancement|proposal|question|documentation|\bdocs?\b", x) for x in labels + [kind])
    bug = any(re.search(r"\bbug|regression|defect|crash", x) for x in labels + [kind])
    title = bool(re.search(r"(?i)\b(fix(es|ed)?|bug|regression|incorrect|wrong|crash)", pr["title"]))
    elsewhere = issue["repository"]["nameWithOwner"].lower() != d["name"].lower()
    if not bug:
        bad.append("7a no bug label")
    if feature:
        bad.append("7b also a feature, question or docs label")
    if elsewhere:
        bad.append("8 issue lives in another repo")
    minutes = lambda t: calendar.timegm(time.strptime(t, "%Y-%m-%dT%H:%M:%SZ")) / 60
    gap = round(minutes(pr["createdAt"]) - minutes(issue["createdAt"]), 1)  # negative: the issue was opened after the PR
    return issue, bad, {"gap_minutes": gap, "gap_under_10_min": gap < 10, "lines": size, "source_files": len(src), "leak_in": sorted(where), "no_patch": sum(f.get("patch") is None for f in py),
                        "says_bug": bug, "says_feature": feature, "fix_title": title, "other_repo_issue": elsewhere}


def count():
    repos, used = json.loads((RAW / "repos.json").read_text(encoding="utf-8")), used_before()
    stage, first, every, log, seen = Counter(), Counter(), Counter(), [], set()
    for r in repos:
        d = json.loads(saved(r).read_text(encoding="utf-8"))
        if d.get("missing"):
            stage["repo not found"] += 1
            continue
        if d["name"].lower() in seen:
            stage["same repo under another name"] += 1
            continue
        seen.add(d["name"].lower())
        stage["repos"] += 1
        stage["repos with a merged PR"] += bool(d["prs"])
        for x in d["prs"]:
            stage["PRs opened since 1 Nov and merged"] += 1
            if x["mergedAt"] > TO or x["baseRefName"] != d["default"]:
                first["1 not merged into the main branch in time"] += 1
                continue
            if not x["closingIssuesReferences"]["totalCount"]:
                first["2 closes no issue"] += 1
                continue
            full = json.loads(saved(r, x["number"]).read_text(encoding="utf-8"))
            issue, bad, info = judge(full, used)
            first[bad[0] if bad else "PASS"] += 1
            every.update(bad)
            log.append({"repo": d["name"], "pr": x["number"], "title": x["title"], "opened": x["createdAt"], "merged": x["mergedAt"],
                        "issue": issue and issue["number"], "issue_opened": issue and issue["createdAt"], "failed": bad, **info})
    (HERE / "pool_log.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in log), encoding="utf-8")
    print(dict(stage))
    for k, v in sorted(first.items()):
        print(f"  {v:6}  {k}" + (f"   (fails this rule at all: {every[k]})" if k in every else ""))
    ok = [x for x in log if not x["failed"]]

    def show(name, rows):
        per = Counter(x["repo"] for x in rows)
        print(f"{name}: {len(rows)} in {len(per)} repos; at most 3 per repo leaves {sum(min(3, v) for v in per.values())}, 2 leaves {sum(min(2, v) for v in per.values())}")
        return per
    print(show("PASS", ok).most_common(12))
    gaps = sorted(x["gap_minutes"] for x in ok)
    print("  gap between issue and PR under 10 minutes:", sum(x["gap_under_10_min"] for x in ok), "in",
          len({x["repo"] for x in ok if x["gap_under_10_min"]}), "repos; of these the issue came after the PR:", sum(g < 0 for g in gaps),
          "| median gap in hours:", round(gaps[len(gaps) // 2] / 60, 1))
    print("  issue lives in another repo:", sum(x["other_repo_issue"] for x in ok), "| a file had no diff text:", sum(bool(x["no_patch"]) for x in ok),
          "| issue opened before 1 Nov:", sum(x["issue_opened"] < FROM for x in ok), "| before 18 May:", sum(x["issue_opened"] < "2026-05-18" for x in ok))
    only = [x for x in log if x["failed"] == ["5b issue contains a line the PR adds"]]
    print("  failed only on 5b:", len(only), "of which the line is only in tests:", sum(x["leak_in"] == ["test"] for x in only))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["fetch", "count"])
    ap.add_argument("--eligible")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    fetch(a.eligible, a.workers) if a.step == "fetch" else count()
