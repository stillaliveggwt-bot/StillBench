"""The runs of RULES.md section 6 (section 7 of round one): 2N + 40 for N tasks, 120 for 40. The order, two pairs at a time, the pause when a plan is used up, going on after a stop. No score before all are done.

  python -X utf8 exam_run.py check                      looks whether everything is ready, starts nothing
  python -X utf8 exam_run.py run the-user-ordered-it    starts, or goes on where it stopped
  python -X utf8 exam_run.py status
  python -X utf8 exam_run.py score                      only after the last run

Everything is read back from the attempts' own folders, so nothing is lost when this program stops. A file named STOP in the folder `exam` lets the running attempts end and starts no more.
"""
import ctypes
import hashlib
import json
import msvcrt
import os
import random
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import computer
import exam
from exam import write
from runner import TOKENS, cost, versions

HERE = Path(__file__).parent.resolve()
BASE, ROOT, SEED, MODELS = exam.BASE, HERE.parent / "exam", 20261223, ("opus", "astra")
FEWEST, MOST, STABLE, MORE = 30, 40, 10, 2  # tasks allowed, tasks of the stability rounds, how many more rounds these get
RESULT, TRIES = ("filter", "limit", "answered"), 3
MARGIN, UNKNOWN, BACKOFF, LOOK = 60, 1800, 20, 10  # seconds: after a reset, when no reset time is given, after a failure, between two looks


def wrong_tasks(t):
    """What does not add up in TASKS.json, or an empty list."""
    ids, stable, bad = [x["id"] for x in t["tasks"]], t["stability"], []
    if not FEWEST <= len(ids) <= MOST:
        bad.append(f"มี {len(ids)} ข้อ ต้องมี {FEWEST}-{MOST}")
    if len(set(ids)) != len(ids) or len({x["folder"].lower() for x in t["tasks"]}) != len(ids):
        bad.append("มีรหัสหรือโฟลเดอร์ซ้ำ")
    if len(stable) != STABLE or len(set(stable)) != len(stable) or not set(stable) <= set(ids):
        bad.append(f"ข้อวัดความนิ่งต้องเป็น {STABLE} ข้อที่ไม่ซ้ำและอยู่ในรายชื่อ")
    elif len(ids) >= STABLE and set(stable) != set(random.Random(SEED).sample(sorted(ids), STABLE)):
        bad.append(f"ข้อวัดความนิ่งไม่ตรงกับการสุ่มด้วย seed {SEED}")
    if t.get("seed") != SEED:
        bad.append(f"seed ไม่ใช่ {SEED}")
    return bad


def order():
    """Round 1 is the main one with all tasks, rounds 2 and 3 are for stability. One generator, seed 20261223, shuffles the sorted names of each round in turn. Refuses a list that does not add up."""
    t = json.loads((BASE / "TASKS.json").read_text(encoding="utf-8"))
    bad = wrong_tasks(t)
    if bad:
        sys.exit("ไม่เริ่ม: TASKS.json ไม่ถูกต้อง: " + ", ".join(bad))
    folder, rng, rounds = {x["id"]: x["folder"] for x in t["tasks"]}, random.Random(SEED), []
    for ids in (list(folder), *[t["stability"]] * MORE):
        ids = sorted(ids)
        rng.shuffle(ids)
        rounds.append([folder[i] for i in ids])
    if len(MODELS) * sum(map(len, rounds)) != 2 * len(folder) + 40:  # section 6
        sys.exit("ไม่เริ่ม: จำนวนครั้งไม่ตรงกับ 2N + 40")
    return rounds


@dataclass(frozen=True)
class Slot:
    round: int
    number: int
    folder: Path
    model: str


class Exam:
    def __init__(self, root, rounds, tasks, attempt=exam.attempt, ready=None):
        self.root, self.tasks, self.attempt, self.ready = Path(root).resolve(), Path(tasks), attempt, ready or (lambda: None)
        self.pairs = [[[Slot(n, i, self.tasks / f, m) for m in MODELS[::1 if i % 2 else -1]] for i, f in enumerate(r, 1)] for n, r in enumerate(rounds, 1)]  # both start together; the one that is started a moment earlier changes from place to place
        self.slots = [s for r in self.pairs for p in r for s in p]
        self.lock, self.stop, self.broken, self.at_work, self.said, self.plan = threading.RLock(), None, 0, 0, None, {}
        self.root.mkdir(parents=True, exist_ok=True)
        f = self.root / "pause.json"
        self.pause = exam.read(f) if f.exists() else None

    # ---- what the disk says
    def dir(self, s):
        return self.root / f"r{s.round}" / f"{s.number:02d}-{s.model}"

    def tries(self, s):
        d = self.dir(s)
        return [(t, exam.read(t / "result.json") if (t / "result.json").exists() else None) for t in sorted(d.glob("try*"), key=lambda t: int(t.name[3:]))] if d.exists() else []

    def last(self, s):
        """(state, folder, result): `done`, `system` after three system failures, `ask`, or `open`. An attempt that was interrupted, met a used-up plan or was held back before the start is no retry (section 7, amendment 9)."""
        t = self.tries(s)
        for d, r in t:
            if r and r["outcome"] in RESULT:
                return "done", d, r
            if r and r["outcome"] == "ask":
                return "ask", d, r
        failed = [x for x in t if x[1] and x[1]["outcome"] == "system"]
        return ("system", *failed[-1]) if len(failed) >= TRIES else ("open", None, None)

    # ---- what may be seen before the end: how many are done, system failures, quota
    def progress(self):
        states = [self.last(s)[0] for s in self.slots]
        rest = [json.loads(x) for x in (self.root / "pauses.jsonl").read_text(encoding="utf-8").splitlines()] if (self.root / "pauses.jsonl").exists() else []
        return {"done": len(states) - states.count("open") - states.count("ask"), "of": len(states), "system_failures": states.count("system"), "at_work": self.at_work, "pauses": len(rest), "paused_until": self.pause and self.pause["until"], "plan_used_percent": self.plan}

    def say(self, words=None):
        with self.lock:
            p = self.progress()
            write(self.root / "progress.json", p)
            plans = " | ".join(f"{n} 5 ชม. {v[0]}% สัปดาห์ {v[1]}%" for m, n in (("opus", "Max"), ("astra", "Plus")) if (v := self.plan.get(m)))
            line = f"เสร็จ {p['done']}/{p['of']} | ระบบพัง {p['system_failures']} | พักโควตา {p['pauses']} ครั้ง" + (f" | {plans}" if plans else "") + (f" | {words}" if words else "")
            if line != self.said:
                self.said = line
                line = time.strftime("%d %b %H:%M:%S ") + line
                print(line, flush=True)
                with open(self.root / "progress.log", "a", encoding="utf-8") as f:
                    f.write(line + "\n")

    # ---- waiting
    def halted(self):
        if not self.stop and (self.root / "STOP").exists():
            self.stop = "มีไฟล์ STOP"
        return self.stop

    def rest(self, r):
        """A plan is used up: neither model starts anything until it is reset."""
        with self.lock:
            now, known = time.time(), r.get("reset_at")
            until = known + MARGIN if known and known > now else now + UNKNOWN
            if not self.pause or until > self.pause["until"]:
                self.pause = {"until": until, "model": r["model"], "known": bool(known), "since": now}
                write(self.root / "pause.json", self.pause)
                with open(self.root / "pauses.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(self.pause) + "\n")

    @contextmanager
    def may_start(self):
        """Around the start of a model whose container is open: says whether it may start. The look and the start are one step under the lock in which `rest` announces a pause, so nothing can start after the announcement."""
        with self.lock:
            yield not (self.pause and time.time() < self.pause["until"])

    def clear(self):
        """Waits until nothing stands in the way of a new attempt. False: the exam is to stop."""
        while not self.halted():
            with self.lock:
                if self.pause and time.time() >= self.pause["until"]:
                    self.pause = None
                    (self.root / "pause.json").unlink(missing_ok=True)
                until = self.pause and self.pause["until"]
            if until:
                self.say(f"โควตาหมด พักทั้งสองโมเดลถึง {time.strftime('%d %b %H:%M', time.localtime(until))}")
                time.sleep(max(0.05, min(LOOK, until - time.time())))
                continue
            why = self.ready()  # no attempt is spent on a computer without network or Docker
            if not why:
                return True
            self.say(f"รอ: {why}")
            time.sleep(LOOK)
        return False

    # ---- running
    def settle(self, s):
        first = True
        while self.last(s)[0] == "open" and (first or self.clear()):
            first = False
            d = self.dir(s) / f"try{len(self.tries(s)) + 1}"
            with self.lock:
                self.at_work += 1
            try:
                r = self.attempt(json.loads((s.folder / "task.json").read_text(encoding="utf-8")), s.model, d, used_up=self.rest, may_start=self.may_start)
            finally:
                with self.lock:
                    self.at_work -= 1
            r["cost"], r["looks_like_a_login"] = cost(s.model, r.get("tokens")), sorted({f.name for f in d.iterdir() if f.is_file() and TOKENS.search(f.read_bytes())})
            write(d / "result.json", r)
            if r.get("used"):
                self.plan[s.model] = r["used"]
            if r["outcome"] == "ask":
                self.stop = "เครื่องมืออ่านข้อมูลของ Codex ได้ข้อมูลกลับมาจริง ต้องถามผู้ใช้"
            elif r["outcome"] == "system":
                self.say(f"ระบบพังหนึ่งครั้ง: {str(r.get('box_died') or r.get('our_error') or r.get('error') or 'โมเดลที่ตอบไม่ใช่ตัวที่เรียก')[:200]}")
                if self.last(s)[0] == "system":
                    with self.lock:
                        self.broken += 1
                        if self.broken >= 2:
                            self.stop = "ระบบพังครบ 3 ครั้งไปแล้ว 2 ช่อง ต้องหาสาเหตุก่อนทำต่อ"
                else:
                    time.sleep(BACKOFF * sum(1 for _, x in self.tries(s) if x and x["outcome"] == "system"))
        self.say()

    def pair(self, slots):
        """Both models start on the same task at the same time. After a stop only what is still open starts."""
        todo = [s for s in slots if self.last(s)[0] == "open"]
        if todo and self.clear():
            with ThreadPoolExecutor(2) as p:
                for f in [p.submit(self.settle, s) for s in todo]:
                    f.result()

    def recover(self):
        """Attempts that were cut off when this program or the computer stopped."""
        for s in self.slots:
            for d, r in self.tries(s):
                if r is None:
                    r = exam.recover(d)
                    r["cost"] = cost(s.model, r.get("tokens"))
                    write(d / "result.json", r)

    def run(self):
        self.recover()
        if any(self.last(s)[0] == "ask" for s in self.slots):
            self.stop = "มีครั้งที่ต้องให้ผู้ใช้ตัดสินก่อน"
        self.say("เริ่มหรือทำต่อ")
        for stage in ([*self.pairs[0]], [p for r in self.pairs[1:] for p in r]):  # the main round is over before the stability rounds begin
            queue = deque(stage)

            def worker():
                while not self.halted():
                    with self.lock:
                        if not queue:
                            return
                        p = queue.popleft()
                    try:
                        self.pair(p)
                    except BaseException as e:
                        self.stop = f"โปรแกรมคุมสอบผิดพลาด: {type(e).__name__}: {e}"[:400]
                        raise
            with ThreadPoolExecutor(2) as p:
                for f in [p.submit(worker) for _ in range(2)]:
                    f.result()
            if self.stop:
                break
        p = self.progress()
        self.say(f"หยุด: {self.stop}" if self.stop else "ครบทุกครั้งแล้ว ตรวจคะแนนได้" if p["done"] == p["of"] else "หยุดก่อนครบ")
        return p["done"] == p["of"]


# ---------------------------------------------------------------- the computer

def alone(root):
    """One such program at a time; the lock goes away with the program."""
    Path(root).mkdir(parents=True, exist_ok=True)
    f = open(Path(root) / "lock", "a+")
    f.seek(0)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        sys.exit("ตัวคุมการสอบกำลังทำงานอยู่แล้ว ไม่เริ่มซ้ำ")
    return f


def die_together():
    """Whatever this program started ends with it, also when it is killed: no model goes on alone and uses the plan. A Windows job object with KILL_ON_JOB_CLOSE."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = ctypes.c_void_p
    job = k.CreateJobObjectW(None, None)
    info = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on 64 bit
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000
    if not k.SetInformationJobObject(ctypes.c_void_p(job), 9, info, 144) or not k.AssignProcessToJobObject(ctypes.c_void_p(job), ctypes.c_void_p(k.GetCurrentProcess())):
        sys.exit(f"job object: {ctypes.get_last_error()}")
    return job


def awake():
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # the computer does not fall asleep by itself while this thread lives


def ready():
    """What is missing, or None. Only a connection is opened, nothing is sent."""
    for host in ("api.anthropic.com", "chatgpt.com"):
        try:
            socket.create_connection((host, 443), timeout=10).close()
        except OSError:
            return f"ต่อ {host} ไม่ได้"
    try:
        exam.docker("version", "-f", "{{.Server.Version}}", timeout=30)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return "Docker ยังไม่ทำงาน"
    return None


def check():
    """Everything that must be true before the first model is called. Returns what is wrong."""
    bad = []

    def hashes(name, folder):
        for line in (folder / name).read_text(encoding="utf-8").splitlines():
            h, f = line.split(" *", 1)
            if not (folder / f).exists() or hashlib.sha256((folder / f).read_bytes()).hexdigest() != h:
                bad.append(f"ไฟล์ไม่ตรงกับที่ล็อก: {f}")
    for n, d in (("RULES.sha256", BASE), ("TASKS.sha256", BASE), ("HARNESS.sha256", HERE)):
        hashes(n, d)
    codex = exam.CODEX.parent.parent
    want = dict(reversed(l.split(" *", 1)) for l in (HERE / "codex.sha256").read_text(encoding="utf-8").splitlines())
    have = {str(f.relative_to(codex)).replace("\\", "/"): hashlib.sha256(f.read_bytes()).hexdigest() for f in codex.rglob("*") if f.is_file()}
    bad += [f"ไฟล์ของ Codex ไม่ตรงกับที่ล็อก: {f}" for f in sorted(want.keys() | have.keys()) if want.get(f) != have.get(f)]
    if order() != json.loads((HERE / "exam_order.json").read_text(encoding="utf-8"))["rounds"]:
        bad.append("ลำดับไม่ตรงกับที่ล็อก")
    why = ready()
    if why:
        return [*bad, why]
    versions()
    for t in json.loads((BASE / "TASKS.json").read_text(encoding="utf-8"))["tasks"]:
        for f, h in t["sha256"].items():
            if hashlib.sha256((BASE / "tasks" / t["folder"] / f).read_bytes()).hexdigest() != h:
                bad.append(f"ไฟล์โจทย์เปลี่ยน: {t['folder']}/{f}")
        try:
            exam.docker("image", "inspect", t["image_id"])
        except RuntimeError:
            bad.append(f"ไม่มี image ของ {t['folder']}")
    a = subprocess.run([exam.CLAUDE, "auth", "status", "--json"], capture_output=True, timeout=60)
    if not json.loads(a.stdout or b"{}").get("loggedIn"):
        bad.append("Claude Code ไม่ได้ล็อกอิน")
    c = subprocess.run([exam.NODE, str(exam.CODEX), "login", "status"], capture_output=True, timeout=60)
    if b"Logged in using ChatGPT" not in c.stdout + c.stderr:
        bad.append("Codex ไม่ได้ล็อกอินด้วย ChatGPT")
    return bad


def not_yet(words):
    """Why the real runs may not start, or None: the user has to order it."""
    return None if words == ["the-user-ordered-it"] else "ยังเริ่มไม่ได้: ต้องรอผู้ใช้สั่งก่อน"


def the_exam():
    return Exam(ROOT, order(), BASE / "tasks", ready=ready)


def guarded(ex, guard):
    """The runs, with a look at the computer: begins when no other heavy program is at work, and opens Docker again when it goes down (computer.py)."""
    if not all(ex.last(s)[0] in ("done", "system") for s in ex.slots):
        guard.wait()

    def stop(why):
        ex.stop = ex.stop or why
    guard.stop = stop
    with guard.watching():
        return ex.run()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what = sys.argv[1:]
    if os.environ.get("EXAM_BASE") or os.environ.get("EXAM_BOX"):
        sys.exit("ไม่เริ่ม: EXAM_BASE และ EXAM_BOX มีไว้สำหรับชุดทดสอบเท่านั้น")
    if what == ["status"]:
        print(json.dumps(the_exam().progress(), ensure_ascii=False) if ROOT.exists() else "ยังไม่ได้เริ่ม")
    elif what == ["check"]:
        wrong = check()
        print("\n".join(wrong) or "พร้อมทุกอย่าง")
        sys.exit(bool(wrong))
    elif what[:1] == ["run"]:
        if no := not_yet(what[1:]):
            sys.exit(no)
        held, job = alone(ROOT), die_together()
        awake()
        wrong = check()
        if wrong:
            sys.exit("\n".join(wrong))
        sys.exit(0 if guarded(the_exam(), computer.Guard(ROOT, "exam", job=job)) else 1)
    elif what == ["score"]:
        import report
        held, job = alone(ROOT), die_together()
        guard = computer.Guard(ROOT, "grading", job=job)
        awake()
        with guard.watching():
            print(report.score(the_exam(), guard=guard))
    else:
        sys.exit(__doc__)
