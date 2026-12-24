"""Locks the exam's code: writes the order of all runs, then fingerprints of every file in this folder, files read-only. TASKS.json has to be final.   python -X utf8 lock_harness.py"""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import exam_run

HERE = Path(__file__).parent.resolve()
CLAUDE = "../../pilot/bin/claude.exe"  # round one's copy: only its fingerprint is taken, it is read-only already
if os.environ.get("EXAM_BASE") or os.environ.get("EXAM_BOX"):
    sys.exit("EXAM_BASE and EXAM_BOX are for the tests only")
rounds, order = exam_run.order(), HERE / "exam_order.json"  # refuses a list that does not add up
if order.exists():
    if json.loads(order.read_text(encoding="utf-8"))["rounds"] != rounds:
        sys.exit("exam_order.json is there already and says something else")
else:
    order.write_text(json.dumps({"seed": exam_run.SEED, "rounds": rounds}, indent=1) + "\n", encoding="utf-8", newline="\n")
names = sorted(f.name for f in HERE.iterdir() if f.is_file() and f.name != "HARNESS.sha256")
if (HERE / "HARNESS.sha256").exists():
    os.chmod(HERE / "HARNESS.sha256", stat.S_IWRITE | stat.S_IREAD)
(HERE / "HARNESS.sha256").write_text("".join(f"{hashlib.sha256((HERE / n).read_bytes()).hexdigest()} *{n}\n" for n in [*names, CLAUDE]), encoding="utf-8", newline="\n")
for n in [*names, "HARNESS.sha256"]:
    os.chmod(HERE / n, stat.S_IREAD)
print(len(names) + 1, "files,", 2 * sum(map(len, rounds)), "runs, HARNESS.sha256 is", hashlib.sha256((HERE / "HARNESS.sha256").read_bytes()).hexdigest())
