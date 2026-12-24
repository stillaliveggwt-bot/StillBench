"""Tests of the plan and the report for N tasks with made-up tasks and made-up results. No container, no program of a provider and no network.

  python -X utf8 try_plan.py <new folder>
"""
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent.resolve()
SENTENCE = "ทั้งสองโมเดลถูกจำกัดให้ใช้เครื่องมือ `run` ตัวเดียว ผลจึงไม่ได้เทียบ Claude Code กับ Codex แบบใช้งานเต็ม"
SEED = 20261223


def tasks_of(n):
    """A made-up TASKS.json. The names are not in order and mix small and capital letters, as real ones do."""
    who = ["Zeta", "alpha", "Maker", "beta", "tox-dev"]
    tasks = [{"id": f"{who[i % 5]}__lib{i * 7 % 41}-{100 + i}", "folder": f"lib{i * 7 % 41}-{100 + i}", "gap_minutes": 3.5 + 40 * i, "gap_under_10_min": i == 0, "loop": 1 + i % 5, "image_id": "sha256:made-up", "sha256": {}} for i in range(n)]
    ids = sorted(t["id"] for t in tasks)
    return {"seed": SEED, "recipe": "made-up", "stability": random.Random(SEED).sample(ids, min(10, n)), "tasks": tasks}


def lay(base, t):
    for x in t["tasks"]:
        d = base / "tasks" / x["folder"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "task.json").write_text(json.dumps({"id": x["id"]}), encoding="utf-8")
    (base / "TASKS.json").write_text(json.dumps(t), encoding="utf-8")
    (base / "walk_log.jsonl").write_text("".join(json.dumps(x) + "\n" for x in walked(len(t["tasks"]))), encoding="utf-8")


def walked(n):
    """A made-up walk_log.jsonl: n + 2 bugs that pass everything, and every way to fall."""
    row = lambda event, pr, result, repo="a/lib": {"event": event, "at": 1.0, "repo": repo, "pr": pr, "result": result, **({} if event == "built" else {"accepted": result.endswith("pass: ")})}
    out = [{"event": "start", "at": 0.0}, {"event": "begin", "at": 0.0}]
    for i in range(n + 2):
        out += [row("first", i, "10 sonnet: pass: "), row("built", i, "PASS"), row("last", i, "10 neon: pass: ")]
    out += [row("first", 100 + i, "10 sonnet: fail: tests/a.py::b: not derivable") for i in range(7)] + [row("first", 110, "10 sonnet: unusable: limit: commands"), row("first", 111, "10 the PR adds or changes no test function")]
    for i, why in enumerate(["1 the project does not install", "1 no installable project around the changed code", "4 the full suite takes more than 10 minutes", "9 a name", "10 a target test is not one that the judges were shown"]):
        out += [row("first", 120 + i, "10 sonnet: pass: ", "b/env"), row("built", 120 + i, why, "b/env")]
    out += [{"event": "skipped", "at": 2.0, "place": 1, "repo": "b/env", "left_out": 3}, {"event": "pause", "at": 3.0, "until": 4.0}, {"event": "error", "at": 3.0, "repo": "a/lib", "pr": 130}]
    out += [row("first", 130, "10 sonnet: pass: "), row("built", 130, "ERROR"), row("built", 130, "PASS"), row("last", 130, "10 neon: fail: tests/a.py::b: contradicts"), row("first", 131, "10 sonnet: pass: "), row("built", 131, "PASS"), row("last", 131, "10 neon: tool gave data: read_resource")]
    return [*out, {"event": "end", "at": 5.0, "how": "FULL"}]


def round_one(name):
    """A file of round one as a module of its own, only read. What it imports are the files of this folder."""
    spec = importlib.util.spec_from_file_location("round_one_" + name, HERE.parent.parent / "pilot/harness" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------- lists that do not add up

def refusals(root):
    good = tasks_of(40)

    def changed(**kw):
        return {**json.loads(json.dumps(good)), **kw}
    twice, folder = changed(), changed()
    twice["tasks"][5]["id"] = twice["tasks"][4]["id"]
    folder["tasks"][5]["folder"] = folder["tasks"][4]["folder"].upper()
    others = [t["id"] for t in good["tasks"] if t["id"] not in good["stability"]]
    s = good["stability"]
    bad = {"20 tasks": tasks_of(20), "29 tasks": tasks_of(29), "41 tasks": tasks_of(41), "no task": changed(tasks=[]), "an id twice": twice, "a folder twice": folder, "5 for stability": changed(stability=s[:5]), "9 for stability": changed(stability=s[:9]),
           "11 for stability": changed(stability=[*s, others[0]]), "one of the 10 twice": changed(stability=[*s[:9], s[0]]), "one of the 10 unknown": changed(stability=[*s[:9], "x__y-1"]), "10 others than drawn": changed(stability=[*s[:9], others[0]]), "another seed": changed(seed=1)}
    fine = {f"{n} tasks": tasks_of(n) for n in range(30, 41)}
    res = {}
    code = "import sys;sys.path[:0]=[sys.argv[1]];import exam_run;print(2*sum(map(len,exam_run.order())))"
    for i, (name, t) in enumerate([*bad.items(), *fine.items()]):
        base = root / f"list{i}"
        base.mkdir(parents=True)
        (base / "TASKS.json").write_text(json.dumps(t), encoding="utf-8")
        p = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(HERE)], capture_output=True, env={**os.environ, "EXAM_BASE": str(base)})
        out, err = p.stdout.decode("utf-8").strip(), p.stderr.decode("utf-8").strip()
        if name in bad:
            res[f"refused: {name}"] = p.returncode == 1 and not out and err.startswith("ไม่เริ่ม: TASKS.json ไม่ถูกต้อง") and "Traceback" not in err
        else:
            res[f"accepted: {name}, {2 * len(t['tasks']) + 40} runs"] = p.returncode == 0 and out == str(2 * len(t["tasks"]) + 40)
    clean = {k: v for k, v in os.environ.items() if k not in ("EXAM_BASE", "EXAM_BOX")}
    go = lambda env, *a: subprocess.run([sys.executable, "-X", "utf8", str(HERE / "exam_run.py"), *a], capture_output=True, env={**clean, **env})
    for k, v in (("EXAM_BASE", str(base)), ("EXAM_BOX", "x")):
        for a in ("status", "check", "run", "score"):
            p = go({k: v}, a)
            res[f"`{a}` does not work with {k}"] = p.returncode == 1 and "ชุดทดสอบเท่านั้น" in p.stderr.decode("utf-8")
    for a in ([], ["yes"]):
        p = go({}, "run", *a)
        res[f"`run {' '.join(a)}` waits for the user's order"] = p.returncode == 1 and "ต้องรอผู้ใช้สั่งก่อน" in p.stderr.decode("utf-8")
    return res


# ------------------------------------------------------------- the whole way with made-up results

KINDS = {  # name: (outcome, patch, verdict of the tests, result, why)
    "pass": ("answered", b"diff", "pass", "ผ่าน", None), "target": ("answered", b"diff", "target tests still fail", "แก้ผิด", "เทสต์เป้าหมายยังพัง"), "apply": ("answered", b"diff", "patch does not apply", "แก้ผิด", "เทสต์เป้าหมายยังพัง"),
    "old": ("answered", b"diff", "keep tests broken", "แก้ผิด", "ทำของเดิมพัง"), "nothing": ("answered", b"", "target tests still fail", "แก้ผิด", "ไม่มีแพตช์"), "endless": ("answered", b"diff", "tests did not finish", "แก้ผิด", "เทสต์ไม่จบ"),
    "filter": ("filter", b"diff", None, "โดนตัวกรองหยุด", None), "late": ("limit", b"diff", "pass", "หมดเวลาหรืองบ", None), "late no": ("limit", b"diff", "target tests still fail", "หมดเวลาหรืองบ", None), "system": ("system", b"", None, "ระบบพัง", None)}
FIVE = ("ผ่าน", "แก้ผิด", "โดนตัวกรองหยุด", "หมดเวลาหรืองบ", "ระบบพัง")


def one(root, n):
    """In a program of its own, with EXAM_BASE pointing at the made-up tasks."""
    import exam_run
    import report
    base = Path(os.environ["EXAM_BASE"])
    lay(base, tasks_of(n))
    exam_run.MARGIN, exam_run.UNKNOWN, exam_run.BACKOFF, exam_run.LOOK = 0.2, 1, 0.01, 0.05
    t, res = json.loads((base / "TASKS.json").read_text(encoding="utf-8")), {}
    total, rounds = 2 * n + 40, exam_run.order()

    # ---- the plan
    first = round_one("exam_run")
    first.PILOT = base
    res["order as round one's own code makes it"] = rounds == first.order()
    ex = exam_run.Exam(root / "exam", rounds, base / "tasks")
    folder = {x["id"]: x["folder"] for x in t["tasks"]}
    count = lambda r, m: sorted(s.folder.name for s in ex.slots if s.round == r and s.model == m)
    res["runs"], res["2N + 40"] = len(ex.slots), len(ex.slots) == total == ex.progress()["of"]
    res["every task once for both in the main round"] = count(1, "opus") == count(1, "astra") == sorted(folder.values())
    res["the 10 once more for both in each of two rounds"] = all(count(r, m) == sorted(folder[i] for i in t["stability"]) for r in (2, 3) for m in ("opus", "astra")) and len(set(t["stability"])) == 10 and len(ex.pairs) == 3
    res["the model that is started first changes from place to place"] = all([p[0].model for p in r] == [("opus", "astra")[i % 2] for i in range(len(r))] and all({s.model for s in p} == {"opus", "astra"} for p in r) for r in ex.pairs)

    # ---- running, with a stop on the way, a used-up plan and a failure that stays
    rng = random.Random(n)
    kinds = [k for k in KINDS if k != "system"]
    fate = {(s.round, s.number, s.model): rng.choices(kinds, [8, 2, 1, 1, 1, 1, 2, 1, 1])[0] for s in sorted(ex.slots, key=lambda s: (s.round, s.number, s.model))}
    fate[1, 7, "astra"] = "system"
    money = {k: {"input": rng.randrange(1, 9) * 100_000, "cache_read": rng.randrange(1, 9) * 1_000_000, "cache_write": rng.randrange(0, 9) * 10_000, "output": rng.randrange(1, 90) * 1000} for k in fate}
    place = {(s.round, s.folder.name, s.model): (s.round, s.number, s.model) for s in ex.slots}
    lock, spans, busy, most, rests, crash = threading.Lock(), [], 0, 0, [], {(1, n // 2, "opus")}
    together = {}

    def attempt(task, model, d, used_up=None, may_start=None):
        nonlocal busy, most
        k = place[int(d.parent.parent.name[1:]), next(x["folder"] for x in t["tasks"] if x["id"] == task["id"]), model]
        assert k[1] == int(d.parent.name[:2]) and d.parent.name[3:] == model
        try_ = int(d.name[3:])
        d.mkdir(parents=True)
        with may_start() as free:
            at = time.time()
        if not free:
            return {"task": task["id"], "model": model, "outcome": "held", "held": True, "seconds": 0.0, "t0": at, "tokens": None, "helper_calls": []}
        with lock:
            busy += 1
            most = max(most, busy)
            spans.append([k, try_, at, None])
            mine = spans[-1]
            gate = together.setdefault(k[:2], threading.Barrier(2))
        try:
            if try_ == 1 and k[:2] != (1, n // 2):
                gate.wait(10)  # goes on only when the other model of the pair is at work as well
            time.sleep(0.8 if k[:2] == (1, n) else 0.03)  # the last pair of the main round is slow: nothing may overtake it
            if k in crash:
                crash.clear()
                raise RuntimeError("made-up crash")
            r = {"task": task["id"], "model": model, "t0": at, "seconds": 60.0 * k[1], "commands": k[1], "tokens": money[k], "helper_calls": [], "reply": "x", "signal": None, "limit": None}
            if k == (1, 4, "opus") and try_ == 1:
                r |= {"outcome": "quota", "reset_at": time.time() + 0.5}
                used_up(r)
                rests.append((time.time(), r["reset_at"]))
                return r
            outcome, patch, *_ = KINDS[fate[k]]
            if outcome != "system":
                (d / "patch.diff").write_bytes(patch)
            r |= {"outcome": outcome, "signal": "refusal" if outcome == "filter" else None, "limit": "time" if outcome == "limit" else None}
            return r
        finally:
            with lock:
                busy -= 1
                mine[3] = time.time()

    # the checks of an answer: the planned verdict each time, but for the answers in `odd`
    T, A, K, E, P = "target tests still fail", "patch does not apply", "keep tests broken", "tests did not finish", "pass"
    plans = {"yes no yes": ([P, K, P], P), "yes no no": ([P, T, E], T), "no yes yes": ([K, P, P], P), "no yes no": ([E, P, K], E), "two reasons": ([K, T], K), "two reasons, other way": ([T, A], T)}
    free = sorted(k for k in fate if KINDS[fate[k]][0] == "answered" and KINDS[fate[k]][1].strip())
    rng.shuffle(free)
    odd = {}
    for i, name in enumerate([*plans, *plans, "yes no yes", "no yes no"]):  # each for either model, and two more
        k = next(k for k in free if k not in odd and k[2] == ("opus", "astra")[i // len(plans) % 2])
        odd[k] = plans[name]
    slow = {"yes": ([P, T, P], P), "no": ([T, P, T], T)}  # out of time or money: checked as well, the result stays
    for name, k in zip(slow, sorted(k for k in fate if fate[k].startswith("late"))):
        odd[k] = slow[name]
    calls, quiets, fail_once, stop_at, busy_from = [], [], {free[-1]}, [], []

    def grade(folder, patch, d):
        a, g = d.parent, int(d.name[1:])
        k = place[int(a.parent.parent.name[1:]), Path(folder).name, a.parent.name[3:]]
        with lock:
            calls.append((k, g, time.time(), patch == KINDS[fate[k]][1]))
            if stop_at and len(calls) > stop_at[0]:
                raise KeyboardInterrupt
            if k in fail_once:
                fail_once.clear()
                raise RuntimeError("made-up trouble with Docker")
        time.sleep(0.002)
        v = {"verdict": odd[k][0][g - 1] if k in odd else KINDS[fate[k]][2]}
        report.write(d / "tests.json", v)
        with lock:
            calls.append((k, -g, time.time(), True))
        return v
    real_docker, names = report.exam.docker, []

    def docker(*a, **kw):
        assert a[0] == "ps"
        quiets.append(time.time())
        return "\n".join(names).encode()
    report.grade, report.exam.docker = grade, docker

    def refused():
        try:
            report.score(exam_run.Exam(root / "exam", rounds, base / "tasks"))
        except SystemExit as e:
            return bool(re.fullmatch(rf"ยังไม่ตรวจคะแนน: เสร็จ \d+/{total}", str(e.code))) and not list((root / "exam").glob("**/tests.json")) and not (root / "exam/report.md").exists()
        return False
    res["no score before the start"] = refused()
    ex = exam_run.Exam(root / "exam", rounds, base / "tasks", attempt)
    try:
        ex.run()
        res["the crash stopped the exam"] = False
    except RuntimeError:
        res["the crash stopped the exam"] = ex.stop is not None
    done = {f: f.stat().st_mtime_ns for f in (root / "exam").glob("r*/*/try*/result.json")}
    res["done before the crash"], res["no score in the middle"] = ex.progress()["done"], refused() and 0 < ex.progress()["done"] < total
    ex = exam_run.Exam(root / "exam", rounds, base / "tasks", attempt)
    res["went on to the end"] = ex.run() is True and ex.progress()["done"] == total
    res["what was done before the crash stayed"] = all(f.stat().st_mtime_ns == x for f, x in done.items())
    tries = {k: sum(x[0] == k for x in spans) for k in fate}
    more = {(1, 4, "opus"): 2, (1, 7, "astra"): 3, (1, n // 2, "opus"): 2}
    res["every other place ran once"] = all(c == more.get(k, 1) for k, c in tries.items())
    res["most attempts at once"], res["two pairs at once and never more"] = most, most == 4
    res["the main round was over before the stability rounds"] = max(x[3] for x in spans if x[0][0] == 1) <= min(x[2] for x in spans if x[0][0] > 1)
    res["nothing started during the pause"] = len(rests) == 1 and not [x for x in spans if rests[0][0] < x[2] < rests[0][1]]

    # ---- the report against numbers worked out here
    names.append("someone-elses")
    try:
        report.score(ex, workers=6)
        res["no check while another container is at work"] = False
    except SystemExit as e:
        res["no check while another container is at work"] = "someone-elses" in str(e.code) and not calls and not list((root / "exam").glob("**/tests.json")) and not (root / "exam/report.md").exists()
    names.clear()
    answers = {k for k in fate if KINDS[fate[k]][0] in ("answered", "limit")}
    report.time = type("T", (), {"sleep": staticmethod(lambda x: None), "time": staticmethod(time.time)})  # no 20 seconds after the made-up trouble; the clock itself is the real one
    stop_at.append(2 * len(answers) + 40)  # in the middle of round 2: every check is written down twice in `calls`
    try:
        report.score(ex, workers=6)
        res["stopped in the middle of the checks"] = False
    except KeyboardInterrupt:
        res["stopped in the middle of the checks"] = not (root / "exam/report.md").exists() and not (root / "exam/results.json").exists()
    stop_at.clear()
    kept = {f: f.stat().st_mtime_ns for f in (root / "exam").glob("**/tests.json")}
    report.score(ex, workers=6)
    res["what was checked before the stop stayed"] = len(answers) < len(kept) < 2 * len(answers) and all(f.stat().st_mtime_ns == x for f, x in kept.items())
    ended = [(k, -g, at) for k, g, at, _ in calls if g < 0]
    third = {k for k, (v, _) in odd.items() if len(v) == 3}
    res["every answer checked twice, a third time only when the two disagree"] = sorted((k, g) for k, g, _ in ended) == sorted([(k, g) for k in answers for g in (1, 2)] + [(k, 3) for k in third])
    res["the answers of both models are checked alike"] = all({(g, k[2]) for k, g, _ in ended} >= {(g, m) for g in (1, 2, 3)} for m in ("opus", "astra")) and all(ok for *_, ok in calls)
    begun = [(g, at) for _, g, at, _ in calls if g > 0]
    res["a round starts when the one before is over"] = all(max(at for _, g, at in ended if g == i) <= min(at for g, at in begun if g == i + 1) for i in (1, 2))
    res["looked for other containers before each round"] = len(quiets) == 5 and all(any(q <= min(at for g, at in begun if g == i) for q in quiets) for i in (1, 2, 3))
    before = len(calls)
    report.score(ex, workers=6)
    res["asked again: nothing is checked again"] = len(calls) == before and len(quiets) == 5
    report.exam.docker = real_docker
    text, rows = (root / "exam/report.md").read_text(encoding="utf-8"), json.loads((root / "exam/results.json").read_text(encoding="utf-8"))
    lines = text.splitlines()
    named = {P: ("ผ่าน", None), T: ("แก้ผิด", "เทสต์เป้าหมายยังพัง"), A: ("แก้ผิด", "เทสต์เป้าหมายยังพัง"), K: ("แก้ผิด", "ทำของเดิมพัง"), E: ("แก้ผิด", "เทสต์ไม่จบ")}
    due = {k: named[odd[k][1]] if k in odd and KINDS[f][0] == "answered" else KINDS[f][3:] for k, f in fate.items()}
    res["every result as planned"] = len(rows) == total and all((r["result"], r["why"]) == due[r["round"], r["number"], r["model"]] for r in rows)
    res["the majority of three counts"] = all(next(r for r in rows if (r["round"], r["number"], r["model"]) == k)["tests"] == v and next(r for r in rows if (r["round"], r["number"], r["model"]) == k)["checks"] == c for k, (c, v) in odd.items())
    part = lines[lines.index("## การตรวจซ้ำ (ทุกรอบสอบ)"):lines.index("## การคัดโจทย์")]
    id_of = {(r["round"], r["number"], r["model"]): r["task"].replace("__", "/") for r in rows}
    want = []
    for m, name in (("opus", "Opus 5.6"), ("astra", "Astra 6.3")):
        x = [k for k in third if k[2] == m]
        want.append(f"| {name} | {sum(k[2] == m for k in answers)} | {len(x)} | {sum(odd[k][1] == P for k in x)} | {sum(odd[k][1] != P for k in x)} |")
    for t_ in {id_of[k] for k in third}:
        want.append(f"| {t_} | " + " | ".join(f"{sum(id_of[k] == t_ and k[2] == m for k in third)} จาก {sum(id_of[k] == t_ and k[2] == m for k in answers)}" for m in ("opus", "astra")) + " |")
    res["disagreements by model and by task"] = all(part.count(w) == 1 for w in want)
    short = {P: "ผ่าน", T: "ไม่ผ่าน: เทสต์เป้าหมายยังพัง", K: "ไม่ผ่าน: ทำของเดิมพัง", E: "ไม่ผ่าน: เทสต์ไม่จบ"}
    shown = [f"| {id_of[k]} | {'Opus 5.6' if k[2] == 'opus' else 'Astra 6.3'} | {k[0]} | {' | '.join(short[v] for v in odd[k][0])} | {due[k][0]} |" for k in third]
    res["each disagreement has its line"] = all(part.count(w) == 1 for w in shown) and sum(l.startswith("| ") for l in part) == 3 + 1 + len({id_of[k] for k in third}) + 1 + len(third)
    how = lines[lines.index("## การคัดโจทย์"):lines.index("## เรื่องที่เกิดระหว่างรัน")]
    res["the table of the choosing"] = [l for l in how if l.startswith("| ") or not l.startswith("|") and l][1:] == [
        "| ขั้น | บั๊กที่ตรวจ | ผ่าน | ตก | เหตุที่ตก |", f"| กรรมการ 1 Sonnet 5.6 | {n + 18} | {n + 9} | 9 | เห็นว่าไม่แฟร์ 7, ไม่มีคำตัดสินที่ใช้ได้ 1, PR ไม่ได้เพิ่มหรือแก้ฟังก์ชันเทสต์ 1 |", f"| Docker และเกณฑ์ข้อ 9 | {n + 9} | {n + 4} | 5 | ดูตารางถัดไป |",
        f"| กรรมการ 2 Gemini 4 Neon | {n + 4} | {n + 2} | 2 | เห็นว่าไม่แฟร์ 1, เครื่องมือที่ปิดไม่ได้ให้ข้อมูลจริง 1 |", f"ผ่านครบทุกขั้น {n + 2} ข้อ ใช้ {n} ข้อแรกตามลำดับที่ล็อกไว้ เป็นโจทย์จากรายชื่อ repo เดิม {n - len([i for i in range(n) if i % 5 > 2])} ข้อ จากรายชื่อที่เพิ่มทีหลัง {len([i for i in range(n) if i % 5 > 2])} ข้อ", "| รหัสที่ตกใน Docker | ความหมาย | จำนวน |", "| 1 | ติดตั้งไม่ได้ | 2 |",
        "| 4 | เกินเวลา เกินหน่วยความจำ หรือรันไม่จบ | 1 |", "| 9 | ชื่อที่เทสต์ต้องใช้ไม่อยู่ใน issue | 1 |", "| 10 | มีเทสต์เป้าหมายที่ไม่อยู่ในรายชื่อของกรรมการ | 1 |", "repo ที่ถูกข้ามเพราะสภาพแวดล้อมล้มเหลว 2 บั๊กติดกัน: 1 (b/env)"]
    res["the task about Claude is not named when it is not in the list"] = "agent-framework" not in text
    t["tasks"][0]["id"], was = report.CLAUDE_TASK, t["tasks"][0]["id"]
    (base / "TASKS.json").write_text(json.dumps(t), encoding="utf-8")
    about = report.page([{**r, "task": report.CLAUDE_TASK} if r["task"] == was else r for r in rows], ex).splitlines()
    res["the task about Claude is named among the limits"] = sum(l.startswith("- โจทย์ agent-framework 10003 เกี่ยวกับ Claude โดยตรง และมีโปรแกรม Claude อยู่ใน image แต่ไม่มีเน็ต") for l in about[about.index("## ข้อจำกัด"):]) == 1
    t["tasks"][0]["id"] = was
    (base / "TASKS.json").write_text(json.dumps(t), encoding="utf-8")
    res["no fingerprint without rules"] = "RULES.md" not in text
    (base / "RULES.md").write_bytes(b"made-up rules")
    res["the fingerprint of the rules is named"] = f"กติกาที่ใช้: `RULES.md` SHA-256 `{__import__('hashlib').sha256(b'made-up rules').hexdigest()}`" in report.page(rows, ex)
    (base / "RULES.md").unlink()
    calm = report.page([{**r, "checks": r["checks"][:1] * 2} for r in rows], ex)
    res["no disagreement: the report says so"] = "ไม่มีข้อใดที่สองรอบไม่ตรงกัน" in calm and "ไม่มีข้อใดที่สองรอบไม่ตรงกัน" not in text
    pair = {i: (due[1, i, "opus"][0], due[1, i, "astra"][0]) for i in range(1, n + 1)}
    ok = [p for p in pair.values() if "ระบบพัง" not in p]
    old = round_one("report")

    def bounds(use):
        """The bootstrap written a second time."""
        r, got = random.Random(SEED), ([], [], [])
        for _ in range(10_000):
            draw = [use[r.randrange(len(use))] for _ in use]
            a, b = (100 * sum(p[k] == "ผ่าน" for p in draw) / len(use) for k in (0, 1))
            for g, v in zip(got, (a, b, a - b)):
                g.append(v)
        return [(sorted(g)[250], sorted(g)[9749]) for g in got]

    def says(name, use):
        i, m = bounds(use), len(use)
        a, b = (sum(p[k] == "ผ่าน" for p in use) for k in (0, 1))
        want = f"| {name} | {m} | {a}/{m} = {100 * a / m:.0f}% ({i[0][0]:.0f} ถึง {i[0][1]:.0f}) | {b}/{m} = {100 * b / m:.0f}% ({i[1][0]:.0f} ถึง {i[1][1]:.0f}) | {100 * (a - b) / m:+.0f} จุด ({i[2][0]:+.0f} ถึง {i[2][1]:+.0f}) |"
        passed = [(p[0] == "ผ่าน", p[1] == "ผ่าน") for p in use]
        return lines.count(want) == 1 and old.interval(passed) == i == report.interval(passed)
    res["main score, without the pair that has a system failure"] = says("**คะแนนรวม**", ok) and len(ok) == n - 1
    res["system failures as not passed: out of N"] = says("นับระบบพังเป็นไม่ผ่าน", list(pair.values()))
    res["both answered"] = says("เฉพาะข้อที่ทั้งคู่ได้ตอบ", [p for p in pair.values() if not {"ระบบพัง", "โดนตัวกรองหยุด"} & set(p)])
    table = lines[lines.index("## คะแนน"):lines.index("## ผลห้าแบบ (รอบหลัก)")]
    res["three scores and no other"] = sum(l.startswith("| ") for l in table) == 4
    five = [next(l for l in lines if l.startswith(f"| {w} |")).split("|")[2:4] for w in FIVE]
    res["five kinds, N in all for each model"] = [[int(c.split()[0]) for c in x] for x in five] == [[sum(p[k] == w for p in pair.values()) for k in (0, 1)] for w in FIVE] and all(sum(int(x[k].split()[0]) for x in five) == n for k in (0, 1))
    where = {(r, i): f for r, names in enumerate(rounds, 1) for i, f in enumerate(names, 1)}
    three = {m: {f: [due[r, i, m][0] for (r, i), g in sorted(where.items()) if g == f] for f in rounds[1]} for m in ("opus", "astra")}
    want = [f"| {name} | " + " | ".join(str(sum(v.count("ผ่าน") == k for v in three[m].values())) for k in (3, 2, 1, 0)) + f" | {sum(len(set(v)) == 1 for v in three[m].values())}/10 |" for m, name in (("opus", "Opus 5.6"), ("astra", "Astra 6.3"))]
    res["stability of the 10"] = all(len(v) == 3 for m in three.values() for v in m.values()) and all(lines.count(w) == 1 for w in want) and "## ความนิ่ง (10 ข้อ ข้อละ 3 ครั้ง)" in lines and "10 ข้อบอกได้แค่คร่าว ๆ" in text
    price = {"opus": (4, 0.20, 8, 20), "astra": (8, 0.40, 10, 40)}
    spent = lambda m: sum(sum(p * money[k][x] for p, x in zip(price[m], ("input", "cache_read", "cache_write", "output"))) / 1e6 for k in fate if k[2] == m)
    sums = next((l for l in lines if l.startswith(f"| ยอดรวมทั้ง {total} ครั้ง ($) |")), "| | 0 | 0 |").split("|")[2:4]
    res["what all runs used"] = all(abs(float(x) - spent(m)) < 0.02 for x, m in zip(sums, ("opus", "astra")))
    each = lines[lines.index("## ผลรายข้อ (รอบหลัก)"):lines.index("## การตรวจซ้ำ (ทุกรอบสอบ)")]
    res["every task has its line"] = all(sum(l.startswith(f"| {i.replace('__', '/')} |") for l in each) == 1 for i in folder) and sum(l.startswith("| ") for l in each) == n + 1
    res["the user's sentence near the top, word for word"] = any(l.endswith(SENTENCE) for l in lines[:4]) and text.count(SENTENCE) == 1
    res["N in the title and the limits"] = lines[0] == f"# ผลรอบสอง {n} ข้อ: Opus 5.6 กับ Astra 6.3" and f"- มี {n} ข้อและเป็น Python ทั้งหมด" in text
    res["nothing of the extra score or of 20 tasks"] = not re.search(r"คะแนนเสริม|◆|slack|python-sdk|นำร่อง|(?<!\d)20 ข้อ|(?<!\d)5 ข้อ|(?<!\d)60 ครั้ง", text)

    # ---- who leads
    def lead(results):
        """The report with these main results: {(place, model): passed}"""
        new = [{**r, "result": "ผ่าน" if results[r["number"], r["model"]] else "แก้ผิด", "why": None} if r["round"] == 1 else r for r in rows]
        said = [l for l in report.page(new, ex).splitlines() if l.startswith("**สรุป: ")][0]
        i = bounds([("ผ่าน" if results[k, "opus"] else "x", "ผ่าน" if results[k, "astra"] else "x") for k in range(1, n + 1)])[2]
        return said.split("**")[1][len("สรุป: "):], [round(x, 1) for x in i]

    def case(only_opus, only_astra):
        """So many tasks that only one of them passes; half of the rest both pass."""
        return {(k, m): m == "opus" if k <= only_opus else m == "astra" if k <= only_opus + only_astra else k % 2 == 0 for k in range(1, n + 1) for m in ("opus", "astra")}
    shown = {}
    for name, (a, b) in {"opus far ahead": (12, 1), "astra far ahead": (1, 12), "the same": (4, 4), "opus a little ahead": (5, 3), "opus only two better": (2, 0), "astra only two better": (0, 2), "no difference at all": (0, 0)}.items():
        shown[name] = lead(case(a, b))
    named = {"opus far ahead": "Opus 5.6 นำ", "astra far ahead": "Astra 6.3 นำ"}
    res["a winner only when the interval leaves out zero"] = all(s == named.get(k, "ยังตัดสินไม่ได้") and (k in named) == (i[0] > 0 or i[1] < 0) for k, (s, i) in shown.items()) and shown["opus only two better"][1][0] == 0 and shown["astra only two better"][1][1] == 0
    res["leads"] = shown
    broken = [{**r, "result": "ระบบพัง"} if r["round"] == 1 and r["model"] == "opus" else r for r in rows]
    res["no pair left: no winner"] = "**สรุป: ยังตัดสินไม่ได้**" in report.page(broken, ex)
    try:
        report.page(rows[1:], ex)
        res["no report with a result missing"] = False
    except SystemExit:
        res["no report with a result missing"] = True
    return res


def show(name, res, root):
    (root / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [k for k, v in res.items() if v is False]
    print("OK  " if not bad else f"BAD {bad}", name, f"{sum(v is True for v in res.values())} right, {len(bad)} wrong", json.dumps({k: v for k, v in res.items() if not isinstance(v, bool)}, ensure_ascii=False), flush=True)
    return not bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1]).resolve()
    if sys.argv[2:3] == ["n"]:
        sys.exit(not show(f"n{sys.argv[3]}", one(root / f"n{sys.argv[3]}", int(sys.argv[3])), root))
    root.mkdir(parents=True)
    good = show("lists", refusals(root / "lists"), root)
    for n in (40, 33):
        (root / f"base{n}").mkdir()
        p = subprocess.run([sys.executable, "-X", "utf8", str(HERE / "try_plan.py"), str(root), "n", str(n)], env={**os.environ, "EXAM_BASE": str(root / f"base{n}")}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        said = p.stdout.decode("utf-8", "replace")
        print("\n".join(l for l in said.splitlines() if l[:4] in ("OK  ", "BAD ")) if p.returncode == 0 else said, flush=True)
        good = good and p.returncode == 0
    sys.exit(not good)
