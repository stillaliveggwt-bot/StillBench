"""Applies recheck.py to every check of every answer of both models. Reads raw results only; writes findings.json here and nothing else."""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent.resolve()
BASE = HERE.parent
sys.path.insert(0, str(HERE))
import recheck

assert hashlib.sha256((HERE / "recheck.py").read_bytes()).hexdigest() == "f6b0c171697fb6c3b34fc338ee13a3c7101bf59d3cb99af5b5b3f0abeff680f6", "recheck.py is not the one that was fixed before the results were known"
assert all(recheck.selftest().values())
rows = json.loads((HERE / "original" / "results.json").read_text(encoding="utf-8"))
out = []
for x in rows:
    task = json.loads((BASE / "tasks" / x["folder"] / "task.json").read_text(encoding="utf-8"))
    d = BASE / "exam" / f"r{x['round']}" / f"{x['number']:02d}-{x['model']}" / x["try"]
    patch = (d / "patch.diff").read_bytes()
    for k, was in enumerate(x["checks"], 1):
        raw = recheck.raw_of(d / f"g{k}")
        short = json.loads((d / f"g{k}" / "tests.json").read_text(encoding="utf-8"))
        r = recheck.look(task["keep"], task["targets"], raw, patch) if raw.get("parts") else {"verdict": raw["verdict"], "corrected": raw["verdict"], "moved": [], "really": [], "hidden": []}
        assert r["verdict"] == was == short["verdict"], (x["folder"], x["model"], k, r["verdict"], was, short["verdict"])
        out.append({"round": x["round"], "number": x["number"], "folder": x["folder"], "model": x["model"], "check": k, "raw_tests": sum(len(p["tests"]) for p in raw["parts"].values()), **r})
(HERE / "findings.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(rows), "answers,", len(out), "checks;", sum(r["corrected"] != r["verdict"] for r in out), "checks corrected;", sum(bool(r["hidden"]) for r in out), "with a hidden block")
for r in out:
    if r["verdict"] != "pass" or r["moved"] or r["hidden"]:
        print(r["round"], r["number"], r["folder"], r["model"], f"g{r['check']}", "|", r["verdict"], "->", r["corrected"], "| moved", len(r["moved"]), "really", len(r["really"]), "hidden", len(r["hidden"]))
