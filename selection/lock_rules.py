"""Locks round 2's rules and the code that chooses the tasks: RULES.sha256 (refuses to overwrite). walk.py checks it at every start."""
import hashlib, sys
from pathlib import Path
HERE = Path(__file__).parent.resolve()
out = HERE / "RULES.sha256"
names = ["RULES.md", "build_tasks.py", "walk.py", "lock_tasks.py", "audit_inside.py", "audit_flagged.py", "count_pool.py", "pool_log.jsonl", "more.py", "select_repos.py", "repo_log.jsonl", "eligible.json", "ranking.json", "used_before.json", "simulate.py",
         "judge/judge.py", "judge/prompt.txt", "judge/system.txt", "judge/trial.py", "judge/trial_key.json", "judge/TRIAL.sha256", "judge/trial_log.jsonl", "judge/trial_score.json", "rule9/rule9.py", "bin/agy.exe",
         *(f"docker/{f.name}" for f in sorted((HERE / "docker").iterdir()))]
if __name__ == "__main__":
    assert not out.exists(), "already locked"
    assert "ยังไม่ล็อก" not in (HERE / "RULES.md").read_text(encoding="utf-8"), "RULES.md still says that it is not locked"
    out.write_text("".join(f"{hashlib.sha256((HERE / f).read_bytes()).hexdigest()} *{f}\n" for f in names), encoding="utf-8", newline="\n")
    print(out.read_text(encoding="utf-8"))
