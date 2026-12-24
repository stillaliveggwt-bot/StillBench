"""Tests that the exam goes on when the Claude app is closed, goes on from where it was when it is stopped itself, and does not take its own programs for heavy ones. Made-up models, real programs, real containers.

  python -X utf8 try_start.py <new folder>

The app is imitated by a program in a Windows job that closes everything in it when it ends, as Windows does with the app's own job at an update.
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("EXAM_BOX", "r2h")
import computer
import exam
import exam_run
import start
import try_exam

HERE = Path(__file__).parent.resolve()
A, B = try_exam.A, try_exam.B
ROUNDS = [[A, B, A, B, A, B], [A, B], [B, A]]


def child(root):
    """The made-up exam, put together like the real one in exam_run.py. Notes every two seconds what counts as another program and what as its own, down to the smallest."""
    held, job = exam_run.alone(root), exam_run.die_together()
    exam_run.awake()
    (Path(root) / "versions.json").write_text(json.dumps([exam_run.versions(), exam.VERSIONS]), encoding="utf-8")  # ends here when a program is not the one of the rules
    try_exam.quick()
    computer.LOOK = 3
    script = lambda task, m, r, n, t: [f"echo try{t}-{r}-{n}-{m} >> /work/mark.txt; cat /work/mark.txt", try_exam.WORK, "sleep 3", f"echo end{t} >> /work/mark.txt", ("text", "done")]
    ex = exam_run.Exam(root, ROUNDS, try_exam.OLD, try_exam.acted(script), exam_run.ready)

    def sample():
        a, t = computer.programs(), time.time()
        while True:
            time.sleep(2)
            b, s = computer.programs(), time.time()
            mine, use = start.members(job), lambda p: b[p][3] - (a[p][3] if p in a and a[p][2] == b[p][2] else 0)
            row = {"at": s, "ours": sorted({b[p][0].lower() for p in mine if p in b}), "our_pids": sorted(mine), "our_cores": round(sum(use(p) for p in mine if p in b) / (s - t), 2), "docker_cores": round(sum(use(p) for p, x in b.items() if x[0].lower().startswith("vmmem")) / (s - t), 2),
                   "others": {n: [round(c, 2), round(g, 2), p] for n, (c, g, p) in computer.others(a, b, s - t, job=job).items()}, "heavy": list(computer.heavy(a, b, s - t, job=job))}
            with open(Path(root) / "own.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            a, t = b, s
    threading.Thread(target=sample, daemon=True).start()
    sys.exit(0 if exam_run.guarded(ex, computer.Guard(root, "exam", job=job)) else 1)


def app(root, name):
    """The imitated app: itself and a plain child in a job that kills on close; then the exam is started as start.py does it."""
    exam_run.die_together()
    plain = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    pid = start.launch(name, [str(HERE / "try_start.py"), str(root / "exam"), "child"], root / "start", env={"EXAM_BOX": os.environ["EXAM_BOX"]})
    (root / f"{name}.json").write_text(json.dumps({"plain": plain.pid, "exam": pid, "in the app's job": pid in start.members()}), encoding="utf-8")
    time.sleep(600)


def alive(pid):
    return pid in computer.programs()


def until(what, seconds, why):
    end = time.time() + seconds
    while not (x := what()):
        if time.time() > end:
            raise RuntimeError(f"waited too long: {why}")
        time.sleep(0.2)
    return x


def main(root):
    root.mkdir(parents=True)
    e, res = root / "exam", {}
    finished = lambda: {str(v["dir"]): ((v["dir"] / "result.json").stat().st_mtime_ns, (v["dir"] / "patch.diff").read_bytes()) for t in try_exam.patient(e).values() for v in t if v["outcome"] == "answered"}

    def begin(name):
        p = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "try_start.py"), str(root), "app", name], stdout=open(root / f"{name}.txt", "wb"), stderr=subprocess.STDOUT)
        j = until(lambda: json.loads(f.read_text(encoding="utf-8")) if (f := root / f"{name}.json").exists() and f.stat().st_size else None, 60, name)
        return p, j
    a, one = begin("first")
    res["the exam is not in the app's group"] = not one["in the app's job"]
    res["not started by the Claude app"], res["started by"] = start.apart(one["exam"]), start.above(one["exam"])[:2]
    res["a plain child is in the app's group (control)"] = not start.apart(one["plain"])
    until(lambda: len(list(e.glob("r1/*/try1/commands.jsonl"))) >= 4, 90, "four models at work")
    before = len(finished())
    a.kill()
    a.wait()
    time.sleep(1.5)
    res["the app is closed: its plain child is gone (control)"], res["the exam goes on"] = not alive(one["plain"]), alive(one["exam"])
    until(lambda: len(finished()) >= before + 4, 90, "more results after the app was closed")
    res["results after the app was closed"] = len(finished()) - before
    res["none of them interrupted"] = not [v for t in try_exam.patient(e).values() for v in t if v["outcome"] not in ("answered", None)]
    start.launch("again", [str(HERE / "try_start.py"), str(e), "child"], root / "start", env={"EXAM_BOX": os.environ["EXAM_BOX"]})
    until(lambda: "exit" in (root / "start/again.log").read_text(encoding="utf-8", errors="replace"), 30, "the second start")
    res["a second start is refused"] = "กำลังทำงานอยู่แล้ว" in (root / "start/again.log").read_text(encoding="utf-8", errors="replace") and alive(one["exam"])
    until(lambda: any(v["outcome"] is None and (v["dir"] / "commands.jsonl").exists() for t in try_exam.patient(e).values() for v in t), 60, "a model at work")
    seen, rules = json.loads((e / "versions.json").read_text(encoding="utf-8"))
    res["the program versions of the rules, seen from where the exam runs"] = seen == rules and exam.CODEX.exists() and str(exam.CODEX).lower().endswith("round2\\bin\\codex\\bin\\codex.js")
    kept = finished()
    subprocess.run(["taskkill", "/F", "/PID", str(one["exam"])], capture_output=True)  # now the controller itself, the hard way
    time.sleep(2)
    left, _ = try_exam.ours(e)
    res["the controller is stopped: no model goes on alone"] = not left
    n = {str(v["dir"]) for t in try_exam.patient(e).values() for v in t}
    b, two = begin("next")
    time.sleep(4)
    b.kill()
    log = root / "start/next.log"
    until(lambda: re.search(r"^exit", log.read_text(encoding="utf-8", errors="replace"), re.M), 170, "the end")
    res["started again it gets to the end by itself"] = "exit 0" in log.read_text(encoding="utf-8", errors="replace")
    x = try_exam.patient(e)
    now = finished()
    res["one result for each of the 20 places"] = len(x) == 20 and all([v["outcome"] for v in t].count("answered") == 1 for t in x.values())
    res["finished before the stop"], res["finished ones never touched or run again"] = len(kept), len(kept) >= 4 and all(now.get(d) == v and max(Path(d).parent.glob("try*"), key=lambda t: int(t.name[3:])) == Path(d) for d, v in kept.items())
    res["outcomes of the others"] = sorted({" ".join(str(v["outcome"]) for v in t) for t in x.values() if len(t) > 1})
    res["nothing counted as a failure"] = not [v for t in x.values() for v in t if v["outcome"] == "system"]
    rows = [json.loads(l) for l in (e / "own.jsonl").read_text(encoding="utf-8").splitlines()]
    ours = set().union(*(r["ours"] for r in rows))
    res["looks"], res["our own programs"] = len(rows), sorted(ours)
    res["the exam's own programs were there to be mistaken"] = {"claude.exe", "node.exe", "codex.exe", "python.exe", "docker.exe"} <= ours
    res["most cores of our own programs and of Docker's machine"] = max(r["our_cores"] for r in rows), max(r["docker_cores"] for r in rows)
    res["Docker was at work"] = max(r["docker_cores"] for r in rows) > computer.CORES
    res["not one of ours among the others, however small"] = not [1 for r in rows for *_, p in r["others"].values() if p in r["our_pids"]]
    res["no Docker, WSL or Claude among the others"] = not [n for r in rows for n in r["others"] if re.search(r"docker|wsl|vmmem|vmwp|claude", n, re.I)]
    res["other Codex programs, such as the ChatGPT app's own, are told apart from the exam's"] = not [1 for r in rows for n, (*_, q) in r["others"].items() if n.lower() == "codex.exe" and q in r["our_pids"]]
    res["heavy programs of others meanwhile"] = sorted({n for r in rows for n in r["heavy"]})
    ev = computer.events(e)
    res["waited before the start (s)"] = [v["seconds"] for v in ev if v["event"].startswith("waited")]
    res["watched all the time"] = sum(v["event"] == "begin" for v in ev) == 2 and not [v for v in ev if v["event"] in ("error", "docker down")]
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1]).resolve()
    if sys.argv[2:3] == ["child"]:
        child(root)
    elif sys.argv[2:3] == ["app"]:
        app(root, sys.argv[3])
    else:
        t, res = time.time(), main(root)
        (root / "start.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        bad = [k for k, v in res.items() if v is False]
        print("OK  " if not bad else f"BAD {bad}", "start", json.dumps(res, ensure_ascii=False), f"{time.time() - t:.0f} s")
        sys.exit(bool(bad))
