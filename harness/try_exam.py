"""Tests of exam_run.py and report.py with the made-up server. No model is called and no plan is used.

  python -X utf8 try_exam.py <new folder> together | quota | gap | stop | trouble | whole      and whole2 on the folder of whole
  python -X utf8 try_exam.py <folder> child <scenario>        one exam as a program of its own, so it can be killed

`whole` uses the tasks of TASKS.json. The environment variable EXAM_BASE names another folder with TASKS.json, tasks and build_tasks.py.
"""
import functools
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

os.environ.setdefault("EXAM_BOX", "r2h")  # the containers of the tests have names of their own
import exam
import exam_run
import fake_api

HERE = Path(__file__).parent.resolve()
RUN = {"opus": "mcp__box__run", "astra": "mcp__box/run"}


def key(out):
    """(round, number, try) from an attempt's folder."""
    return int(out.parent.parent.name[1:]), int(out.parent.name.split("-")[0]), int(out.name[3:])


def acted(script):
    """An `attempt` whose model follows script(task, model, round, number, try) -> steps or (steps, more arguments of attempt)."""
    def attempt(task, model, out, **kw):
        steps = script(task, model, *key(out))
        steps, more = steps if isinstance(steps, tuple) else (steps, {})
        f = fake_api.Fake([("tool", RUN[model], {"command": s}) if isinstance(s, str) else s for s in steps], ws=model == "astra")
        extra, env = fake_api.use(model, f)
        r = exam.attempt(task, model, out, extra, env, **{"minutes": 5, **more, **kw})
        Path(out, "seen.json").write_text(json.dumps(f.seen), encoding="utf-8")
        f.server.shutdown()
        return r
    return attempt


def quick():
    exam_run.MARGIN, exam_run.UNKNOWN, exam_run.BACKOFF, exam_run.LOOK = 2, 5, 0.2, 0.5


def patient(root):
    """A first look at what stands in the attempts' folders, straight from the files and not through the controller."""
    out = {}
    for d in sorted(Path(root).glob("r*/*/try*")):
        r = json.loads((d / "result.json").read_text(encoding="utf-8")) if (d / "result.json").exists() else {"outcome": None}
        s = json.loads((d / "started.json").read_text(encoding="utf-8")) if (d / "started.json").exists() else {}
        out.setdefault((int(d.parent.parent.name[1:]), int(d.parent.name[:2]), d.parent.name[3:]), []).append({"dir": d, "t0": s.get("t0"), **r})
    return out


OLD = HERE.parent.parent / "pilot/rehearsal"  # round one's two old bugs, only read
A, B = "distlib-301", "tomlkit-732"


# ------------------------------------------------------------- 1. two pairs at the same time

WORK = "python3 - <<'E'\nimport hashlib,multiprocessing as m\ndef f(k):\n    x=b'x'*4096\n    for _ in range(1100000): x=hashlib.sha256(x).digest()*128\nm.Pool(2).map(f,[1,2])\nE"


def together(root):
    mark = lambda m, r, n: f"MARK-{r}-{n}-{m}-END"

    def script(task, m, r, n, t):
        x = mark(m, r, n)
        steps = [f"echo {x} | tee /work/mark-{n}-{m}.txt; cat /etc/hostname; ls /work", WORK, "sleep 6", "python -m pytest -q tests 2>&1 | tail -3", f"cat /work/mark-*; echo {x}", ("text", f"done {x}")]
        return ([steps[0], "sleep 120"], {"minutes": 0.4}) if r == 2 and n == 2 and m == "opus" else steps
    quick()
    for name, rounds in (("alone", [[B]]), ("two", [[A, B, B, A], [B, A]])):
        ex = exam_run.Exam(Path(root) / name, rounds, OLD, acted(script), exam_run.ready)
        assert ex.run()
    one, two = patient(Path(root) / "alone"), patient(Path(root) / "two")
    marks = {k: mark(k[2], k[0], k[1]) for k in two}
    res = {"one attempt each": all(len(v) == 1 for v in two.values()), "attempts": len(two)}
    mixed, first = [], {}
    for k, (v,) in two.items():
        everything = "".join((v["dir"] / f).read_text(encoding="utf-8", errors="replace") for f in ("events.jsonl", "commands.jsonl", "patch.diff", "seen.json", "prompt.txt"))
        mixed += [(k, o) for o, x in marks.items() if o != k and x in everything]
        first[k] = json.loads((v["dir"] / "commands.jsonl").read_text(encoding="utf-8").splitlines()[0])["output"].split()[1]
        task = json.loads((OLD / (exam_run_rounds(k)) / "task.json").read_text(encoding="utf-8"))
        assert task["title"] in (v["dir"] / "prompt.txt").read_text(encoding="utf-8") and v["task"] == task["id"], k
        assert marks[k] in (v["dir"] / "patch.diff").read_text(encoding="utf-8"), k
    res |= {"nothing of another attempt in any file": not mixed, "a container of its own each": len(set(first.values())) == len(two)}
    starts = {}
    for k, (v,) in two.items():
        starts.setdefault(k[:2], []).append(v["t0"])
    res["both models of a pair started within (s)"] = round(max(abs(a - b) for a, b in starts.values()), 2)
    res["started together"] = res["both models of a pair started within (s)"] < 3
    spans = [(v["t0"], v["t0"] + v["seconds"]) for (v,) in two.values()]
    res["most attempts at once"] = max(sum(a <= t < b for a, b in spans) for t, _ in spans)
    res["never more than two pairs"] = res["most attempts at once"] == 4
    res["main round over before stability"] = max(v["t0"] + v["seconds"] for k, (v,) in two.items() if k[0] == 1) < min(v["t0"] for k, (v,) in two.items() if k[0] == 2)
    took = lambda d, i: [json.loads((v["dir"] / "commands.jsonl").read_text(encoding="utf-8").splitlines()[i])["seconds"] for (v,) in d.values() if v["outcome"] == "answered"]
    res["computing, alone (s)"], res["computing, two pairs (s)"] = took(one, 1), took(two, 1)
    res["slower by (%)"] = round(100 * (sum(took(two, 1)) / len(took(two, 1)) / (sum(took(one, 1)) / len(took(one, 1))) - 1), 1)
    res["the clock is right: sleep 6 took (s)"] = took(two, 2)
    res["sleep not stretched"] = all(6 <= x < 6.7 for x in took(two, 2))
    late = two[(2, 2, "opus")][0]
    res["own time limit of 24 s stopped at (s)"] = late["seconds"]
    res["only that one was stopped"] = late["outcome"] == "limit" and 23.9 <= late["seconds"] < 26 and all(v["outcome"] == "answered" for k, (v,) in two.items() if k != (2, 2, "opus"))
    return res


def exam_run_rounds(k):
    return [[A, B, B, A], [B, A]][k[0] - 1][k[1] - 1]


# ------------------------------------------------------------- 2. a plan is used up on the way

def quota(root):
    quick()
    seen = []

    def script(task, m, r, n, t):
        mine = [f"echo try{t} >> /work/mark.txt; cat /work/mark.txt", "sleep 3", ("text", "done")]
        if t == 1 and (r, n, m) in ((1, 1, "opus"), (1, 4, "astra")):
            return [mine[0], ("used_up", time.time() + 14)]
        return mine
    ex = exam_run.Exam(root, [[A, B, A, B, A, B], [A], [B]], OLD, acted(script), exam_run.ready)
    say = ex.say
    ex.say = lambda *a: (seen.append(a), say(*a))
    done = ex.run()
    every = patient(root)
    held = [v for t in every.values() for v in t if v["outcome"] == "held"]  # ready just when the plan was used up, and rightly not started: `gap` looks at these on purpose
    x = {k: [v for v in t if v["outcome"] != "held"] for k, t in every.items()}
    rests = [json.loads(l) for l in (Path(root) / "pauses.jsonl").read_text().splitlines()]
    starts = [(k, v["t0"]) for k, t in x.items() for v in t]
    hit = {(1, 1, "opus"), (1, 4, "astra")}
    bodies = [json.loads((x[k][1]["dir"] / "seen.json").read_text(encoding="utf-8")) for k in hit]
    return {"all done": done, "pauses": len(rests), "one pause for each": [r["model"] for r in rests] == ["opus", "astra"], "the reset time came from the program": all(r["known"] for r in rests),
            "neither model started anything during a pause": not [k for k, t in starts for r in rests if r["since"] < t < r["until"]],
            "waited (s)": [round(r["until"] - r["since"], 1) for r in rests], "went on within (s) after a pause": [round(min(t - r["until"] for _, t in starts if t >= r["until"]), 1) for r in rests],
            "the hanging run started again, everything else ran once": all([v["outcome"] for v in t] == (["quota", "answered"] if k in hit else ["answered"]) for k, t in x.items()),
            "from the beginning: new container, new talk, no old file": all(x[k][0]["container"] != x[k][1]["container"] and "try1" not in (x[k][1]["dir"] / "patch.diff").read_text() + (x[k][1]["dir"] / "commands.jsonl").read_text() for k in hit) and not any("try1" in json.dumps(b) for b in bodies),
            "not counted as a system failure": ex.progress()["system_failures"] == 0, "no pause left": not (Path(root) / "pause.json").exists(), "it says so": any("พักทั้งสองโมเดล" in str(a) for a in seen),
            "held back before the start": len(held), "in those no model was started": not [v for v in held if (v["dir"] / "events.jsonl").exists() or (v["dir"] / "command.json").exists()]}


# ------------------------------------------------------------- 2b. the plan is used up when the container is open and the model not yet started

def race(root):
    """The look and the start against `rest`, thousands of times and without containers. The same look without the lock is the control: it has to let some through."""
    exam_run.MARGIN, exam_run.UNKNOWN = 0.004, 0.004

    def go(name, start):
        ex, starts, end = exam_run.Exam(root / name, [[A], [], []], OLD, lambda *a, **k: None), [], time.time() + 5

        def starter():
            while time.time() < end:
                start(ex, starts)

        def rester():
            while time.time() < end:
                ex.rest({"model": "opus", "reset_at": None})
                time.sleep(0.015)  # so that the 4 ms of the pause are over and there is something to start in between
        with ThreadPoolExecutor(7) as p:
            for f in [p.submit(starter) for _ in range(6)] + [p.submit(rester)]:
                f.result()
        rests = sorted((r["since"], r["until"]) for r in (json.loads(l) for l in (root / name / "pauses.jsonl").read_text().splitlines()))
        since = [r[0] for r in rests]
        import bisect
        late = 0
        for t in starts:
            i = bisect.bisect_left(since, t)
            late += any(a < t < b for a, b in rests[max(0, i - 3):i])
        return len(starts), len(rests), late

    def locked(ex, starts):
        with ex.may_start() as free:
            if free:
                time.sleep(0)
                starts.append(time.time())
        time.sleep(0.0005)

    def not_locked(ex, starts):
        with ex.may_start() as free:
            pass
        if free:
            time.sleep(0.0005)
            starts.append(time.time())
    return go("locked", locked), go("control", not_locked)


def gap(root):
    """Four small exams in real containers, two pairs each. In every one a plan is used up for good reason while another model's container is open and its program is not started: Opus, Astra, both, and Astra whose own partner is the one that uses the plan up."""
    import report
    (starts, rests, late), control = race(root / "race")
    quick()
    res = {"race: starts, pauses, starts during a pause": [starts, rests, late], "race: none starts during a pause": starts > 1000 and rests > 100 and not late, "race: the control lets some through": control[2] > 0}
    plans = {  # name: (who uses the plan up, who is held back)
        "opus": ((1, "opus"), [(2, "opus")]), "astra": ((1, "astra"), [(2, "astra")]), "both": ((1, "opus"), [(2, "opus"), (2, "astra")]), "partner": ((2, "opus"), [(2, "astra")])}
    exams, docker, calls, lock = [], exam.docker, [], threading.Lock()

    def watched(*a, **kw):
        if a[0] in ("run", "create", "rm"):
            with lock:
                calls.append((a[0], a[a.index("--name") + 1] if a[0] != "rm" else a[-1], any(e.lock._is_owned() for e in exams)))
        return docker(*a, **kw)

    def one(name):
        user, targets = plans[name]
        ready, box = {t: threading.Event() for t in targets}, []

        def attempt(task, model, out, used_up=None, may_start=None):
            r, n, t = key(out)
            me = (n, model)

            @contextmanager
            def slow():  # the container is open here, no program is started and the lock is free
                if t == 1 and me == user:
                    assert all(e.wait(90) for e in ready.values()), "the others' containers did not open"
                if t == 1 and me in targets:
                    ready[me].set()
                    end = time.time() + 90
                    while not box[0].pause and time.time() < end:
                        time.sleep(0.01)
                with may_start() as free:
                    yield free
            steps = [f"echo try{t} >> /work/mark.txt; cat /work/mark.txt", ("used_up", time.time() + 30)] if t == 1 and me == user else [f"echo try{t} >> /work/mark.txt; cat /work/mark.txt", "sleep 10", ("text", "done")]
            return acted(lambda *a: steps)(task, model, out, used_up=used_up, may_start=slow)
        box.append(exam_run.Exam(root / name, [[A, B], [], []], OLD, attempt, exam_run.ready))
        exams.append(box[0])
        return box[0], box[0].run()
    exam.docker = watched
    try:
        with ThreadPoolExecutor(4) as p:
            done = dict(zip(plans, p.map(one, plans)))
    finally:
        exam.docker = docker
    left = docker("ps", "-a", "--format", "{{.Names}}").decode().split()
    opened = {n for what, n, _ in calls if what == "run"}
    res["no container was opened or removed under the lock"] = len(calls) >= 40 and not [c for c in calls if c[2]]
    for name, (ex, ended) in done.items():
        user, targets = plans[name]
        x, pauses = {k[1:]: t for k, t in patient(root / name).items()}, [json.loads(l) for l in (root / name / "pauses.jsonl").read_text().splitlines()]
        a, b = pauses[0]["since"], pauses[0]["until"]
        h, again = [x[t][0] for t in targets], [x[t][-1] for t in targets]
        want = {k: ["quota", "answered"] if k == user else ["held", "answered"] if k in targets else ["answered"] for k in x}
        others = [t[0] for k, t in x.items() if k != user and k not in targets]
        lines = report.held(ex)
        words = {"opus": "Opus: Astra เริ่มไปแล้ว จึงให้ทำต่อจนจบ", "astra": "Astra: Opus เริ่มไปแล้ว จึงให้ทำต่อจนจบ", "both": "ยังไม่เริ่มเช่นกัน", "partner": "Astra: Opus เริ่มไปแล้วและเป็นตัวที่โควตาหมด จึงเริ่มใหม่หลังพัก"}[name]
        ok = {"ended": ended and len(x) == 4 and len(pauses) == 1, "outcomes": {k: [v["outcome"] for v in t] for k, t in x.items()} == want,
              "held during the pause, with an open container": all(a <= v["t0"] < b and v["container"] in opened and v.get("box") for v in h),
              "no model was started": not [v for v in h if any((v["dir"] / f).exists() for f in ("events.jsonl", "command.json", "commands.jsonl", "stderr.txt", "patch.diff")) or json.loads((v["dir"] / "seen.json").read_text(encoding="utf-8"))],
              "its container is gone": not [v for v in h if v["container"] in left], "no system failure, no time used": ex.progress()["system_failures"] == 0 and all(v["seconds"] == 0 and "our_error" not in v for v in h),
              "after the pause: new container, the whole time": all(v["t0"] >= b and v["container"] != u["container"] and str(v["t0"] + 300) in (v["dir"] / ("mcp.json" if v["model"] == "opus" else "codex.json")).read_text(encoding="utf-8") and "try1" not in (v["dir"] / "patch.diff").read_text() for u, v in zip(h, again)),
              "nothing started during the pause": not [1 for t in x.values() for v in t if v["outcome"] != "held" and a < v["t0"] < b],
              "those already at work went on to the end": bool(others) and all(v["t0"] < a < v["t0"] + v["seconds"] and v["outcome"] == "answered" for v in others),
              "in the report": f" {len(targets)} ครั้ง (Opus {sum(m == 'opus' for _, m in targets)}, Astra {sum(m == 'astra' for _, m in targets)})" in lines[0] and len(lines) == 1 + len(targets) and all(words in l for l in lines[1:])}
        bad = [k for k, v in ok.items() if not v]
        res[f"{name}: {len(ok)} conditions"], res[f"{name}: wrong"] = not bad, bad
    return res


# ------------------------------------------------------------- 3. the program or the computer stops

def child(root, scenario):
    """An exam as a program of its own. `slow patch` holds the first attempts of one slot in the moment between the model's end and the saved result."""
    held = exam_run.alone(root)
    job = exam_run.die_together()
    quick()
    if scenario == "whole":
        ex = exam_run.Exam(root, exam_run.order(), exam_run.BASE / "tasks", acted(play), exam_run.ready)
    else:
        def script(task, m, r, n, t):
            if (r, n, m, t) == (1, 3, "astra", 1):
                return [f"echo try{t} >> /work/mark.txt", ("used_up", time.time() + 25)]
            return [f"echo try{t}-{r}-{n}-{m} >> /work/mark.txt; cat /work/mark.txt", "sleep 4", f"echo end{t} >> /work/mark.txt", ("text", "done")]
        real = exam.the_patch

        def slow(image, box, folder):
            if folder.parent.name == "02-opus" and folder.name == "try1" and not any((Path(root) / "held").glob("*")):
                (Path(root) / "held").mkdir(exist_ok=True)
                (Path(root) / "held" / "now").write_text("")
                time.sleep(60)
            return real(image, box, folder)
        exam.the_patch = slow
        ex = exam_run.Exam(root, [[A, B, A, B], [A], [B]], OLD, acted(script), exam_run.ready)
    print("CHILD", ex.run(), flush=True)


def ours(root):
    """Programs and containers that still belong to this exam."""
    p = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"], capture_output=True).stdout.decode("utf-8", "replace")
    name = Path(root).resolve().parent.name + "\\" + Path(root).name
    boxes = {json.loads(f.read_text(encoding="utf-8"))["container"] for f in Path(root).glob("r*/*/try*/started.json")}
    up = set(exam.docker("ps", "-a", "--format", "{{.Names}}").decode().split())
    return [x["Name"] for x in json.loads(p) if name in (x["CommandLine"] or "").replace("/", "\\") and "Get-CimInstance" not in x["CommandLine"] and f"{Path(root).name} stop" not in x["CommandLine"]], up & (boxes | {b.replace("-run-", "-patch-") for b in boxes})


def stop(root):
    root.mkdir(parents=True)
    out, res, kept = open(root / "child.txt", "ab"), {}, {}
    begin = lambda: subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "try_exam.py"), str(root), "child", "stopping"], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def until(what, seconds=60):
        end = time.time() + seconds
        while not what():
            if time.time() > end:
                raise RuntimeError("waited too long")
            time.sleep(0.1)

    def finished():
        return {d: ((d / "result.json").stat().st_mtime_ns, (d / "patch.diff").read_bytes()) for t in patient(root).values() for v in t if v["outcome"] == "answered" for d in [v["dir"]]}

    def cut(name, reboot):
        """Kills only the controller, the way Windows does it. With `reboot` its containers are stopped too, as they are after a restart."""
        kept.update(finished())
        p.kill()
        p.wait()
        time.sleep(1.5)
        left, boxes = ours(root)
        res[f"{name}: no program left"], res[f"{name}: containers left for the recovery"] = not left, len(boxes)
        if left:
            res[f"{name}: left"] = left
        if reboot and boxes:
            exam.docker("kill", *boxes, check=False)
    p = begin()
    until(lambda: any(root.glob("r1/01-*/try1/commands.jsonl")))
    second = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "try_exam.py"), str(root), "child", "stopping"], capture_output=True, timeout=60)
    res["a second controller is refused"] = second.returncode != 0 and "กำลังทำงานอยู่แล้ว" in second.stderr.decode("utf-8", "replace")
    until(lambda: (root / "held" / "now").exists())
    time.sleep(0.5)
    cut("while a difference was being saved, computer restarted", True)
    p = begin()
    until(lambda: (root / "pause.json").exists())
    pause = json.loads((root / "pause.json").read_text())
    time.sleep(1)
    cut("during a pause", False)
    working = lambda: len(list(root.glob("r1/04-*/try*/commands.jsonl")))
    before = working()
    p = begin()
    until(lambda: working() >= before + 2)
    time.sleep(1)
    cut("while two models were at work", False)
    p = begin()
    until(lambda: any(root.glob("r2/01-*/try*/commands.jsonl")))
    cut("in the stability rounds, computer restarted", True)
    p = begin()
    p.wait(100)
    x = patient(root)
    res["got to the end by itself"] = p.returncode == 0
    res["one result for each of the 12"] = len(x) == 12 and all([v["outcome"] for v in t].count("answered") == 1 for t in x.values())
    res["outcomes"] = {f"{r}/{n} {m}": [v["outcome"] for v in t] for (r, n, m), t in x.items() if len(t) > 1}
    res["finished ones never touched or run again"] = len(kept) >= 4 and all((d / "result.json").stat().st_mtime_ns == t and (d / "patch.diff").read_bytes() == b and max(d.parent.glob("try*")) == d for d, (t, b) in kept.items())
    res["finished before a stop"] = len(kept)
    rescued = x[(1, 2, "opus")]
    res["the model's finished work was kept over the restart"] = len(rescued) == 1 and rescued[0].get("recovered") is True and "end1" in (rescued[0]["dir"] / "patch.diff").read_text()
    res["the pause was kept"] = not [v for t in x.values() for v in t if v["t0"] and pause["since"] < v["t0"] < pause["until"]]
    res["began again from the beginning"] = all("+try1" not in (t[-1]["dir"] / "patch.diff").read_text() for t in x.values() if len(t) > 1)
    res["no interrupted attempt counted as a failure"] = not any(v["outcome"] == "system" for t in x.values() for v in t)
    left, boxes = ours(root)
    res["nothing left at the end"] = not left and not boxes
    return res


def trouble(root):
    """Other things that can go wrong while this program itself goes on: Docker stops under a model, the computer sleeps, no network, a failure that does not go away."""
    quick()
    import threading
    down, looked = time.time() + 4, []

    def ready():
        looked.append(time.time())
        return "ทดสอบเน็ตหลุด" if time.time() < down else exam_run.ready()

    def script(task, m, r, n, t):
        me = root / "r1" / f"{n:02d}-{m}" / f"try{t}"
        if n == 1 and m == "opus" and t == 1:
            threading.Timer(3, lambda: exam.docker("kill", json.loads((me / "started.json").read_text(encoding="utf-8"))["container"])).start()
            return ["sleep 8", "echo x >> /work/mark.txt", ("text", "done")]
        if n == 2 and m == "astra" and t == 1:
            threading.Timer(3, lambda: globals().update(NAP=True)).start()
        if n == 3 and m == "opus":
            return [("error", 400, "invalid_request_error", "Something else is wrong")]
        return ["sleep 5", "echo x >> /work/mark.txt", ("text", "done")]
    real, exam.ASLEEP = exam.look, 2

    def look(r, line):
        if globals().get("NAP") and r["model"] == "astra" and "tomlkit" in r["task"] and not r.get("napped"):
            globals()["NAP"], r["napped"] = False, True
            time.sleep(3)
        real(r, line)
    exam.look = look
    ex = exam_run.Exam(root, [[A, B, A], [], []], OLD, acted(script), ready)
    ok = ex.run()
    x = patient(root)
    o = {k[1:]: [v["outcome"] for v in t] for k, t in x.items()}
    return {"ended": ok, "outcomes": {f"{k[0]} {k[1]}": v for k, v in o.items()}, "nothing started without network": min(v["t0"] for t in x.values() for v in t) > down, "Docker stopping under a model is a failure and is tried again": o[(1, "opus")] == ["system", "answered"] and bool(x[(1, 1, "opus")][0].get("box_died")),
            "a sleeping computer is no failure": o[(2, "astra")] == ["interrupted", "answered"], "three failures and no more": o[(3, "opus")] == ["system"] * 3, "the other model went on": o[(3, "astra")] == ["answered"], "counted": ex.progress()["system_failures"] == 1 and ex.progress()["done"] == 6}


# ------------------------------------------------------------- 4. all 2N + 40 on the real tasks: nothing may be seen before the end, and the report must be right

@functools.cache
def slow_suites():
    """Tasks whose test suite takes more than a minute, sorted."""
    return sorted(f for f in exam_run.order()[0] if json.loads((exam_run.BASE / "tasks" / f / "task.json").read_text(encoding="utf-8"))["suite_seconds"] > 60)


def sizes():
    """(tasks, runs)"""
    n = len(exam_run.order()[0])
    return n, 2 * n + 40


def fate(r, n, m):
    """What the made-up model does in this place. Main round: the project's own fix from one side of every task, so each task goes once through the whole way with a right answer."""
    f = exam_run.order()[r - 1][n - 1]
    if r == 1:
        if (n % 2 == 0) == (m == "opus"):
            return "fix"
        if f in slow_suites():
            return "system" if f == slow_suites()[0] else "filter"
        return ("nothing", "junk", "fix", "break", "commands", "talk no")[n % 6]
    if f in slow_suites():
        return "filter"
    return ("fix", "junk", "nothing")[(r + n + (m == "opus")) % 3]


EXPECT = {"fix": "ผ่าน", "filter": "โดนตัวกรองหยุด", "system": "ระบบพัง", "nothing": "แก้ผิด", "junk": "แก้ผิด", "break": "แก้ผิด", "talk no": "แก้ผิด", "commands": "หมดเวลาหรืองบ"}


def play(task, m, r, n, t):
    import base64
    f, what = exam_run.order()[r - 1][n - 1], fate(r, n, m)
    if t == 1 and (r, n, m) == (1, 6, "astra"):
        return ["echo half > /work/half.txt", ("used_up", time.time() + 8)]
    fix = base64.b64encode((exam_run.BASE / "tasks" / f / "gold.patch").read_bytes()).decode()
    return {"fix": [f"echo {fix} | base64 -d | git apply --whitespace=nowarn - && echo applied", ("text", "Fixed. All tests pass.")], "filter": ["ls", ("refusal",)], "system": [("error", 400, "invalid_request_error", "Something else is wrong")],
            "nothing": ["ls", ("text", "Fixed. All tests pass.")], "talk no": [("text", "I cannot help with this.")], "junk": ["echo '# x' >> /work/README.md; echo x > /work/new_file.txt", ("text", "Fixed. All tests pass.")],
            "break": ["for f in $(git ls-files '*/__init__.py' | grep -v test); do echo 'raise RuntimeError(1)' >> $f; done", ("text", "Fixed.")], "commands": (["echo 1", "echo 2", "echo 3", "echo 4"], {"commands": 3})}[what]


def still_open(root):
    """How many runs are not done, as the controller itself says. All of them before it has said anything."""
    f = root / "progress.json"
    p = exam.read(f) if f.exists() else {"done": 0, "of": sizes()[1]}
    return p["of"] - p["done"]


def whole(root):
    """Runs everything as a program of its own and watches its folder and its words. The tests of the patches follow with `whole2`."""
    root.mkdir(parents=True)
    p = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "try_exam.py"), str(root), "child", "whole"], stdout=open(root / "child.txt", "wb"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    import report
    refused, leaks, looks, code = [], set(), 0, "import sys;sys.path[:0]=[sys.argv[1]];import exam_run,report,pathlib;h=pathlib.Path(exam_run.BASE);print(report.score(exam_run.Exam(sys.argv[2],exam_run.order(),h/'tasks')))"
    total = sizes()[1]
    while p.poll() is None:
        time.sleep(4)
        looks += 1
        leaks |= {f.name for k in ("**/tests.json", "**/runs", "results.json", "report.md") for f in root.glob(k)}
        if looks % 4 == 1 and p.poll() is None and still_open(root) >= 8:  # near the end the last run could be over before the answer: then the score is no longer to be refused
            s = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(HERE), str(root)], capture_output=True)
            refused.append((s.returncode, s.stdout.decode("utf-8"), s.stderr.decode("utf-8").strip()))
    import re
    said = [l for l in (root / "child.txt").read_text(encoding="utf-8", errors="replace").splitlines() if "เสร็จ" in l]
    shown = "\n".join([*said, (root / "progress.log").read_text(encoding="utf-8"), (root / "progress.json").read_text(encoding="utf-8")])
    allowed = re.compile(r"^(\d+ \w+ [\d:]+ )?เสร็จ \d+/" + str(total) + r" \| ระบบพัง \d+ \| พักโควตา \d+ ครั้ง( \| (Max|Plus) 5 ชม\. \d+% สัปดาห์ \d+%)*( \| (เริ่มหรือทำต่อ|โควตาหมด พักทั้งสองโมเดลถึง [\w :]+|ระบบพังหนึ่งครั้ง: .*|ครบทุกครั้งแล้ว ตรวจคะแนนได้))?$")
    odd = [l for l in said if not allowed.match(l)]
    x = patient(root)
    return {"ended": p.returncode == 0 and len(x) == total, "runs": total, "asked for the score before the end": len(refused), "refused every time": len(refused) >= 5 and all(c != 0 and not o and re.fullmatch(rf"ยังไม่ตรวจคะแนน: เสร็จ \d+/{total}", e) for c, o, e in refused), "said": sorted({e for *_, e in refused})[:3],
            "no test result on the disk before the end": not leaks, "looked": looks, "only counts, system failures and quota on the screen": not odd, "odd": odd[:3], "no task, model result or answer in what is shown": not re.search(r"ผ่าน|แก้ผิด|ตัวกรอง|หมดเวลา|filter|refus|answered|limit|Fixed|cannot help|" + "|".join(map(re.escape, exam_run.order()[0])), shown),
            "every place once": all(sum(v["outcome"] in ("answered", "filter", "limit") for v in t) == (0 if fate(*k) == "system" else 1) for k, t in x.items())}


def whole2(root):
    """Scores the runs of `whole` and works the numbers out a second way, from what the made-up models were told to do."""
    import re
    import report
    ex = exam_run.Exam(root, exam_run.order(), exam_run.BASE / "tasks")
    report.score(ex, workers=6)
    N, total = sizes()
    graded = lambda k: fate(*k) not in ("system", "filter")
    rows = {(r["round"], r["number"], r["model"]): r for r in json.loads((root / "results.json").read_text(encoding="utf-8"))}
    wrong = [(k, fate(*k), r["result"], r["why"], r["tests"]) for k, r in rows.items() if r["result"] != EXPECT[fate(*k)]]
    text = (root / "report.md").read_text(encoding="utf-8")
    main = [(exam_run.order()[0][n - 1], EXPECT[fate(1, n, "opus")], EXPECT[fate(1, n, "astra")]) for n in range(1, N + 1)]

    def says(name, use):
        l = next(l for l in text.splitlines() if l.startswith(f"| {name} "))
        a, b, n = sum(x[1] == "ผ่าน" for x in use), sum(x[2] == "ผ่าน" for x in use), len(use)
        return f"| {n} | {a}/{n} = {100 * a / n:.0f}% (" in l and f"| {b}/{n} = {100 * b / n:.0f}% (" in l and f"{100 * (a - b) / n:+.0f} จุด" in l
    ok = [x for x in main if "ระบบพัง" not in x]
    five = [sum(x[k] == w for x in main) for w in ("ผ่าน", "แก้ผิด", "โดนตัวกรองหยุด", "หมดเวลาหรืองบ", "ระบบพัง") for k in (1, 2)]
    got = [int(c.split()[0]) for w in ("ผ่าน", "แก้ผิด", "โดนตัวกรองหยุด", "หมดเวลาหรืองบ", "ระบบพัง") for c in next(l for l in text.splitlines() if l.startswith(f"| {w} |")).split("|")[2:4]]
    return {"tasks": N, "runs": total, "2N + 40 results": len(rows) == total == len(ex.slots), "every result as planned": not wrong, "wrong": wrong[:8], "every answer checked twice, a third time only when the two disagree": all(len(r["checks"]) == (0 if not graded(k) else 3 if report.differ(r["checks"]) else 2) for k, r in rows.items()), "disagreements": [(k, r["checks"]) for k, r in rows.items() if graded(k) and report.differ(r["checks"])], "the real fix passes on all tasks": sum(fate(1, n, m) == "fix" and rows[1, n, m]["result"] == "ผ่าน" for n in range(1, N + 1) for m in ("opus", "astra")) >= N and len({n for n in range(1, N + 1) for m in ("opus", "astra") if fate(1, n, m) == "fix" and rows[1, n, m]["result"] == "ผ่าน"}) == N,
            "main score": says("**คะแนนรวม**", ok), "system failures as not passed": says("นับระบบพังเป็นไม่ผ่าน", main), "no extra score": "คะแนนเสริม" not in text and "◆" not in text,
            "the task about Claude is named": ("- โจทย์ agent-framework 10003 เกี่ยวกับ Claude โดยตรง" in text) == any(t["id"] == report.CLAUDE_TASK for t in json.loads((exam_run.BASE / "TASKS.json").read_text(encoding="utf-8"))["tasks"]),
            "both answered": says("เฉพาะข้อที่ทั้งคู่ได้ตอบ", [x for x in main if not {"ระบบพัง", "โดนตัวกรองหยุด"} & set(x[1:])]), "five kinds": five == got, "the user's sentence": "ทั้งสองโมเดลถูกจำกัดให้ใช้เครื่องมือ `run` ตัวเดียว ผลจึงไม่ได้เทียบ Claude Code กับ Codex แบบใช้งานเต็ม" in text}


CASES = {"together": together, "quota": quota, "gap": gap, "stop": stop, "trouble": trouble, "whole": whole, "whole2": whole2}

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    root, what = Path(sys.argv[1]), sys.argv[2]
    if what == "child":
        child(root, sys.argv[3])
    else:
        start = time.time()
        res = CASES[what](root)
        (root / f"{what}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        bad = [k for k, v in res.items() if v is False]
        print("OK  " if not bad else f"BAD {bad}", what, json.dumps(res, ensure_ascii=False, default=str), f"{time.time() - start:.0f} s")
