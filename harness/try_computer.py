"""Tests of computer.py and of its places in exam_run.py and report.py. No model is called and no program of the user is ended.

  python -X utf8 try_computer.py <new folder>                 made-up clocks, programs and Docker
  python -X utf8 try_computer.py <new folder> real            stops Docker Desktop itself while a made-up exam runs in real containers, twice
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("EXAM_BOX", "r2h")
import computer
import exam
import exam_run
import report
from computer import Guard, events, heavy, story

HERE = Path(__file__).parent.resolve()
GB = 1.0


class World:
    """A clock that only `sleep` moves, programs by a plan and a Docker by a plan."""
    def __init__(self, root, what="exam", plan=lambda t: {}, up=lambda t: True, opens=lambda w: None):
        self.t, self.cpu, self.opened, self.stops, self.plan, self.alive, self.opens = 1000.0, {}, [], [], plan, up, opens
        self.g = Guard(root, what, self.stops.append, lambda: self.alive(self.t - 1000), self.open, self.look, lambda: self.t, self.sleep, lambda pid: "job.py" if pid == 77 else None)

    def sleep(self, s):
        self.t += s

    def open(self):
        self.opened.append(self.t - 1000)
        self.opens(self)

    def look(self):
        """plan(t) -> {name: (cores, GB)} for the time that led to now."""
        x, dt = self.plan(self.t - 1000), self.t - getattr(self, "before", self.t)
        self.before = self.t
        out = {1: ("explorer.exe", 0, 1, 5.0, 0.1, 1)}
        for i, (name, (cores, gb)) in enumerate(x.items()):
            pid = 77 if name == "python.exe" else 80 + i
            self.cpu[name] = self.cpu.get(name, 0) + cores * dt
            out[pid] = (name, 1, 2, self.cpu[name], gb, 1)
        for name in x:
            pass
        return out


def counting():
    base = {10: ("cmd.exe", 1, 5, 0.0, 0.1, 1)}
    p = lambda *rows: {**base, **{r[0]: r[1:] for r in rows}}
    a = p((20, "a.exe", 1, 6, 10.0, 0.5, 1), (21, "a.exe", 1, 6, 0.0, 0.5, 1), (30, "me.exe", 10, 7, 0.0, 0.1, 1), (40, "old.exe", 1, 8, 500.0, 0.1, 1))
    b = p((20, "a.exe", 1, 6, 22.0, 0.5, 1), (21, "a.exe", 1, 6, 9.0, 0.5, 1), (30, "me.exe", 10, 7, 90.0, 9.0, 1), (31, "child.exe", 30, 9, 90.0, 9.0, 1), (32, "grandchild.exe", 31, 10, 90.0, 9.0, 1),
          (40, "new.exe", 1, 99, 30.0, 0.1, 1), (50, "big.exe", 1, 9, 0.0, 4.0, 1), (51, "small.exe", 1, 9, 0.0, 3.9, 1), (60, "service.exe", 1, 9, 900.0, 9.0, 0), (61, "vmmemWSL", 1, 9, 900.0, 15.0, 1), (62, "com.docker.backend.exe", 1, 9, 900.0, 9.0, 1),
          (63, "Docker Desktop.exe", 1, 9, 900.0, 9.0, 1), (64, "claude.exe", 1, 9, 900.0, 9.0, 1), (65, "", 0, 0, 900.0, 0.0, 1), (70, "orphan.exe", 30, 3, 90.0, 0.1, 1), (71, "wslish-tool.exe", 1, 9, 0.0, 0.1, 1),
          (80, "services.exe", 1, 1, 0.0, 0.1, 0), (81, "svchost.exe", 80, 9, 90.0, 9.0, 1), (82, "services.exe", 1, 1, 0.0, 0.1, 1), (83, "not-a-service.exe", 82, 9, 90.0, 0.1, 1), (84, "of-a-service.exe", 81, 10, 90.0, 0.1, 1), (85, "older.exe", 80, 0, 90.0, 0.1, 1))
    x = heavy(a, b, 10.0, me=30)
    return {"processes of one name are added up": x.get("a.exe", (0,))[0] == 2.1, "a pid that is used again starts from zero": x.get("new.exe", (0,))[0] == 3.0 and "old.exe" not in x, "reserved memory": x.get("big.exe", (0, 0))[1] == 4.0 and "small.exe" not in x,
            "what the exam started is not counted": not {"me.exe", "child.exe", "grandchild.exe"} & set(x), "older than its parent: not a child": "orphan.exe" in x, "Windows, Docker and the Claude app are not counted": set(x) == {"a.exe", "new.exe", "big.exe", "orphan.exe", "not-a-service.exe", "of-a-service.exe", "older.exe"},
            "a service of Windows in the user's session is not counted": "svchost.exe" not in x, "but what a service or a namesake of services.exe has started is": {"not-a-service.exe", "of-a-service.exe", "older.exe"} <= set(x),
            "just under two cores": not heavy(a, p((20, "a.exe", 1, 6, 20.0, 0.5, 1), (21, "a.exe", 1, 6, 9.9, 0.5, 1)), 10.0, me=30)}


def real_counting():
    """Three processes that calculate and one that reserves 4.2 GB, seen by the real call of Windows. They are ours, so they are looked at as if they were not."""
    burn = [subprocess.Popen([sys.executable, "-c", "import time\nt=time.time()\nwhile time.time()-t<14: pass"]) for _ in range(3)]
    hold = subprocess.Popen([sys.executable, "-c", "import ctypes,time\nk=ctypes.windll.kernel32\nk.VirtualAlloc.restype=ctypes.c_void_p\nassert k.VirtualAlloc(None,ctypes.c_size_t(int(4.2*2**30)),0x3000,4)\ntime.sleep(14)"])
    time.sleep(2)
    a, t = computer.programs(), time.time()
    time.sleep(8)
    b, s = computer.programs(), time.time() - t
    seen, not_seen = heavy(a, b, s, me=4), heavy(a, b, s)
    for p in (*burn, hold):
        p.wait()
    name = Path(sys.executable).name
    x = next((v for n, v in seen.items() if n.lower() == name.lower()), (0, 0, 0))
    return {"three calculating processes (cores)": x[0], "seen": 2.5 <= x[0] <= 6, "4.2 GB reserved, seen as": x[1], "memory seen": 4.1 <= x[1] <= 5 and x[2] == hold.pid, "as our own children they are not counted": name.lower() not in {n.lower() for n in not_seen}}


def waiting(root):
    quiet = World(root / "quiet")
    quiet.g.wait()
    busy = World(root / "busy", plan=lambda t: {"python.exe": (3, 8)} if t < 300 else {"python.exe": (0.1, 1)})
    busy.g.wait()
    e = events(root / "busy")
    gap = World(root / "gap", plan=lambda t: {"python.exe": (3, 1)} if t < 100 or 115 < t < 200 else {})
    gap.g.wait()
    def told(w):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            w.g.wait()
        return out.getvalue(), events(w.g.root)
    exam_ = World(root / "long", "exam", plan=lambda t: {"python.exe": (3, 8), "game.exe": (9, 1)})
    said, long = told(exam_)
    grading = World(root / "long_grading", "grading", plan=lambda t: {"python.exe": (3, 8), "game.exe": (9, 1)} if t < 7000 else {"game.exe": (9, 1)} if t < 20000 else {})
    said2, long2 = told(grading)
    line = "\n".join(computer.story(root / "long", [])) if not exam_.g.note("begin") else ""
    late = World(root / "late", plan=lambda t: {"python.exe": (3, 8)} if t < 1790 else {})
    late.g.wait()
    return {"nothing heavy: half a minute": quiet.t - 1000 == 30 and not events(root / "quiet"), "waits until it is gone": 315 <= busy.t - 1000 <= 330, "written down": len(e) == 1 and e[0]["event"] == "waited" and e[0]["programs"]["python.exe"] == [3.0, 8, "job.py"],
            "one quiet look is not enough": gap.t - 1000 >= 215, "the exam begins after 30 minutes, not before": 1800 <= exam_.t - 1000 <= 1830, "names the programs": all("30 นาที" in x and "`python.exe` (job.py)" in x and "`game.exe`" in x for x in (said, said2)) and "เริ่มสอบตามกติกา" in said and "เริ่มสอบ" not in said2,
            "written down as well": [e["event"] for e in long] == ["began anyway"] and long[0]["now"] == ["game.exe", "python.exe"], "in the report too": "30.0 นาที" in line and "ครั้งที่ 8" in line and "`python.exe` (job.py)" in line,
            "the checks never begin before the computer is free": 20015 <= grading.t - 1000 <= 20030 + 15, "but the 30 minutes are written down, once": [e["event"] for e in long2] == ["still waiting", "waited"] and 1800 <= long2[0]["seconds"] <= 1830 and long2[1]["seconds"] >= 20000, "gone just before the 30 minutes: goes on": 1800 <= late.t - 1000 <= 1830}


def docker(root):
    blip = World(root / "blip", up=lambda t: t > 4)
    blip.g.watch_docker()
    down = World(root / "down", up=lambda t: t < 1 or t > 100)
    down.t = 1010.0
    down.g.watch_docker()
    first = [e["event"] for e in events(root / "down")]
    held = down.g.down
    since = down.g.steady(down.t + 1), down.g.steady(1005.0)
    again = World(root / "down", "grading", up=lambda t: False)  # a new program, the same exam
    again.g.watch_docker()
    never = World(root / "never", up=lambda t: False)
    never.g.watch_docker()
    try:
        never.g.hold()
        kept = False
    except SystemExit:
        kept = True
    return {"a moment without an answer is no end": not events(root / "blip") and not blip.opened, "opened again once": len(down.opened) == 1 and first == ["docker down", "docker up"] and not down.stops and not held,
            "a check that ran over it is not steady": since == (True, False), "the second time: stop, not opened": len(again.stops) == 1 and "ครั้งที่ 2" in again.stops[0] and not again.opened and events(root / "down")[-1]["event"] == "stop",
            "does not open: stop after 5 minutes": len(never.stops) == 1 and "5 นาที" in never.stops[0] and 300 <= never.t - 1000 <= 330 and len(never.opened) == 1, "no check goes on after a stop": kept}


def programs(root):
    w = World(root / "p", plan=lambda t: {"python.exe": (4 if t < 100 else 6, 9)} if 20 < t <= 200 else {"game.exe": (5, 1)} if 300 < t <= 316 else {"late.exe": (2, 0)} if t > 400 else {})
    while w.t < 1500:
        w.g.watch_programs()
        w.sleep(computer.LOOK)
    for n in list(w.g.seen):
        w.g.gone(n, still=True)
    e = events(root / "p")
    a = [x for x in e if x.get("name") == "python.exe"]
    w.g.note("begin")
    w.g.note("docker down", number=1)
    w.sleep(60)
    w.g.note("docker up")
    lines = story(root / "p", [("opus", 1000, 1100), ("astra", 1000, 1010), ("astra", 1150, 1190), ("opus", 1600, 1700)])
    text = "\n".join(lines)
    return {"one line at the beginning, one at the end": [x["event"] for x in a] == ["program", "program gone"], "the times": 1020 < a[1]["since"] <= 1045 and 1185 < a[1]["until"] <= 1200, "the most it used": a[1]["cores"] == 6 and a[1]["gb"] == 9, "its script": a[1]["script"] == "job.py",
            "half a minute decides": not [x for x in e if x.get("name") == "game.exe"], "still there at the end": [x["still"] for x in e if x["event"] == "program gone" and x["name"] == "late.exe"] == [True],
            "report: how many": "- Docker ดับ 1 ครั้ง" in lines and any(l.startswith("- โปรแกรมหนักอื่นที่รันแทรก 2 ครั้ง") for l in lines), "report: which runs": "`python.exe` (job.py) สูงสุด 6 คอร์ 9 GB คาบเกี่ยวกับการสอบ 2 ครั้ง (Opus 1, Astra 1)" in text, "report: opened again": "เปิดกลับได้" in text,
            "report: nobody watched": story(root / "nothing", []) == ["- ไม่ได้เฝ้า Docker และโปรแกรมอื่นระหว่างรอบนี้"]}


# ------------------------------------------------------------- in its places

def exam_goes_on(root):
    """The real controller and guard, a made-up Docker and made-up attempts. Docker goes down twice."""
    import try_plan
    base = root / "base"
    t = try_plan.tasks_of(8)
    base.mkdir(parents=True)
    try_plan.lay(base, t)
    exam_run.BACKOFF, exam_run.LOOK, computer.LOOK = 0.01, 0.05, 0.05
    names, state, spans, opened = [x["folder"] for x in t["tasks"]], {"up": True}, [], []

    def attempt(task, model, d, used_up=None, may_start=None):
        d.mkdir(parents=True)
        t0, ok = time.time(), state["up"]
        for _ in range(12):
            time.sleep(0.05)
            ok = ok and state["up"]
        spans.append((t0, time.time(), ok, str(d.parent)))
        exam.write(d / "started.json", {"t0": t0})
        return {"task": task["id"], "model": model, "outcome": "answered" if ok else "system", "seconds": time.time() - t0, "tokens": None, "helper_calls": []}

    def open_():
        opened.append(time.time())
        threading.Timer(0.5, lambda: state.update(up=True)).start()
    real, computer.time.sleep = time.sleep, time.sleep
    guard = lambda: Guard(root / "exam", "exam", up=lambda: state["up"], open_=open_, look=lambda: {}, sleep=lambda s: real(min(s, 0.02)), name=lambda pid: None)
    ex = lambda: exam_run.Exam(root / "exam", [names, [], []], base / "tasks", attempt, ready=lambda: None if state["up"] else "Docker ยังไม่ทำงาน")
    threading.Timer(1.0, lambda: state.update(up=False)).start()
    one = ex()
    ended = exam_run.guarded(one, guard())
    e = events(root / "exam")
    a, b = next(x["at"] for x in e if x["event"] == "docker down"), next(x["at"] for x in e if x["event"] == "docker up")
    lost = [s for s in spans if not s[2]]
    # `docker up` is written down a moment after Docker is really back. A run that began in that moment had Docker from its first to its last second (s[2]); one that began while Docker was down cannot have
    res = {"went on to the end by itself": ended is True and one.stop is None and one.progress()["done"] == 16, "opened once": len(opened) == 1, "runs that were cut off": len(lost), "neither model started anything meanwhile": len(lost) >= 1 and not [s for s in spans if a < s[0] < b and not s[2]],
           "each of them ran again, counted as a system failure": all(sum(x[3] == s[3] for x in spans) == 2 for s in lost) and sum(r["outcome"] == "system" for s in one.slots for _, r in one.tries(s)) == len(lost), "no slot lost": one.progress()["system_failures"] == 0}
    ex2 = lambda: exam_run.Exam(root / "exam", [names, names, []], base / "tasks", attempt, ready=lambda: None if state["up"] else "Docker ยังไม่ทำงาน")
    threading.Timer(1.0, lambda: state.update(up=False)).start()
    two = ex2()
    ended = exam_run.guarded(two, guard())
    n = len(spans)
    res |= {"the second time: stops and says why": ended is False and two.stop is not None and "Docker ดับครั้งที่ 2" in two.stop, "not opened again": len(opened) == 1, "not all done": two.progress()["done"] < 32}
    state["up"] = True
    three = ex2()  # the user said: go on
    res["after the user's word it goes on to the end"] = exam_run.guarded(three, guard()) is True and len(spans) > n and three.progress()["done"] == 32
    res["the report counts them"] = "- Docker ดับ 2 ครั้ง" in story(root / "exam", [])
    return res


def checks_go_on(root):
    """The real `score` with made-up verdicts: what was checked while Docker went down is no result."""
    import try_plan
    base = Path(os.environ["EXAM_BASE"])
    t = try_plan.tasks_of(40)
    try_plan.lay(base, t)
    ex = exam_run.Exam(root / "exam", exam_run.order(), base / "tasks")
    for s in ex.slots:
        d = ex.dir(s) / "try1"
        d.mkdir(parents=True)
        (d / "patch.diff").write_bytes(b"diff")
        exam.write(d / "started.json", {"t0": 1000.0})
        exam.write(d / "result.json", {"task": json.loads((s.folder / "task.json").read_text(encoding="utf-8"))["id"], "model": s.model, "outcome": "answered", "seconds": 5.0, "commands": 1, "tokens": None, "cost": None, "reply": "x", "helper_calls": []})
    state, calls, opened, waits, lock, real = {"up": True}, [], [], [], threading.Lock(), time.sleep

    def grade(folder, patch, d):
        with lock:
            calls.append((str(d), state["up"]))
            if len(calls) == 50:
                state["up"] = False
        if not state["up"] and len(calls) % 2:
            raise RuntimeError("docker: no answer")
        real(0.01)
        v = {"verdict": "pass" if state["up"] else "target tests still fail"}  # a check that is cut off can look like a wrong answer
        report.write(d / "tests.json", v)
        return v

    def open_():
        opened.append(1)
        threading.Timer(0.4, lambda: state.update(up=True)).start()
    computer.LOOK = 0.05
    report.grade, report.quiet, report.time = grade, lambda: None, type("T", (), {"sleep": staticmethod(lambda s: real(0.02)), "time": staticmethod(time.time)})
    g = Guard(root / "exam", "grading", up=lambda: state["up"], open_=open_, look=lambda: {}, sleep=lambda s: real(min(s, 0.02)), name=lambda pid: None)
    wait = g.wait
    g.wait = lambda: (waits.append(len(calls)), wait())
    with g.watching():
        report.score(ex, guard=g)
    rows = json.loads((root / "exam/results.json").read_text(encoding="utf-8"))
    text = (root / "exam/report.md").read_text(encoding="utf-8")
    res = {"no verdict from the time without Docker": all(r["checks"] == ["pass", "pass"] for r in rows) and len(rows) == 120, "checks made while it was down": sum(not u for _, u in calls), "opened once": len(opened) == 1, "waited for other programs before each round": len(waits) == 2,
           "the report tells of it": "- Docker ดับ 1 ครั้ง" in text and "ระหว่างตรวจคะแนน" in text, "what happened before the exam is in the report": all(x in text for x in report.BEFORE), "no doubled line": text.count("- Docker ดับ") == 1}
    for f in (root / "exam").glob("**/tests.json"):
        f.unlink()
    state["up"], calls[:] = True, []
    g2 = Guard(root / "exam", "grading", up=lambda: state["up"], open_=open_, look=lambda: {}, sleep=lambda s: real(min(s, 0.02)), name=lambda pid: None)
    try:
        with g2.watching():
            report.score(ex, guard=g2)
        res["the second time: stops"] = False
    except SystemExit as x:
        res["the second time: stops"] = "Docker ดับครั้งที่ 2" in str(x.code) and len(opened) == 1
    res["no wrong verdict left behind"] = all(json.loads(f.read_text(encoding="utf-8"))["verdict"] == "pass" for f in (root / "exam").glob("**/tests.json"))
    return res


# ------------------------------------------------------------- the real Docker Desktop

def real(root):
    """`docker desktop stop` in the middle of a made-up exam in real containers: opened again by the guard; the second time everything stops."""
    import try_exam
    try_exam.quick()
    exam_run.BACKOFF = 20  # as in the real exam: Docker needs some seconds to go down, and three tries within a second would all fall into them
    script = lambda task, m, r, n, t: [f"echo try{t} >> /work/mark.txt", "sleep 12", "cat /work/mark.txt", ("text", "done")]
    A, B = try_exam.A, try_exam.B
    job = exam_run.die_together()
    first = exam_run.Exam(root / "exam", [[A, B, A, B, A, B], [], []], try_exam.OLD, try_exam.acted(script), exam_run.ready)
    out = lambda: subprocess.run([exam.DOCKER, "desktop", "stop"], capture_output=True, timeout=120)
    cut = []

    def in_the_middle(more):
        """Stops Docker when that many more models are in the middle of their task: the first command is over, the second one runs."""
        count = lambda: [d.parent for d in (root / "exam").glob("r*/*/try*/commands.jsonl")]
        n = len(count())

        def go():
            end = time.time() + 240
            while len(count()) < n + more and time.time() < end:
                time.sleep(0.05)
            cut.append(sum(not (d / "result.json").exists() for d in count()))
            out()
        threading.Thread(target=go, daemon=True).start()
    in_the_middle(3)
    ended = exam_run.guarded(first, Guard(root / "exam", "exam"))
    e = [x for x in events(root / "exam") if x["event"].startswith("docker")]
    x = try_exam.patient(root / "exam")
    tries = [v for t in x.values() for v in t]
    a, b = e[0]["at"], e[1]["at"] if len(e) > 1 else 0
    res = {"events": [v["event"] for v in e], "opened again after (s)": round(b - a), "ended": ended, "12 results": first.progress()["done"] == 12 and first.progress()["system_failures"] == 0, "cut off": sum(v["outcome"] == "system" for v in tries),
           "some were cut off and ran again": any([v["outcome"] for v in t][-2:] == ["system", "answered"] for t in x.values()), "neither model started anything meanwhile": not [v for v in tries if a < v["t0"] < b and v["outcome"] != "answered"],
           "from the beginning": all("+try1" not in (t[-1]["dir"] / "patch.diff").read_text() for t in x.values() if len(t) > 1)}
    second = exam_run.Exam(root / "exam", [[A, B, A, B, A, B], [A, B, A, B], []], try_exam.OLD, try_exam.acted(script), exam_run.ready)
    in_the_middle(3)
    ended = exam_run.guarded(second, Guard(root / "exam", "exam"))
    res |= {"the second time: stops and asks": ended is False and "Docker ดับครั้งที่ 2" in str(second.stop), "said": second.stop, "models in the middle of a task when Docker was stopped": cut, "both times in the middle": len(cut) == 2 and min(cut) >= 3, "left closed": not computer.docker_up()}
    computer.open_docker()
    end = time.time() + 120
    while not computer.docker_up() and time.time() < end:
        time.sleep(2)
    res["opened for the rest of the work"] = computer.docker_up()
    res["report"] = story(root / "exam", report.spans(second))
    return res


def show(name, res, root):
    (root / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [k for k, v in res.items() if v is False]
    print("OK  " if not bad else f"BAD {bad}", name, f"{sum(v is True for v in res.values())} right, {len(bad)} wrong", json.dumps({k: v for k, v in res.items() if not isinstance(v, bool)}, ensure_ascii=False), flush=True)
    return not bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1]).resolve()
    if sys.argv[2:] == ["real"]:
        root.mkdir(parents=True)
        sys.exit(not show("real", real(root), root))
    if sys.argv[2:] == ["checks"]:  # in a program of its own, with EXAM_BASE pointing at made-up tasks
        sys.exit(not show("checks", checks_go_on(root / "checks"), root))
    root.mkdir(parents=True)
    good = [show("counting", counting(), root), show("real_counting", real_counting(), root), show("waiting", waiting(root / "w"), root), show("docker", docker(root / "d"), root), show("programs", programs(root / "p"), root),
            show("exam", exam_goes_on(root / "e"), root)]
    (root / "base").mkdir()
    p = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "try_computer.py"), str(root), "checks"], env={**os.environ, "EXAM_BASE": str(root / "base")}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(p.stdout.decode("utf-8", "replace").strip(), flush=True)
    sys.exit(not (all(good) and p.returncode == 0))
