"""Round 2: go through the locked random order until 40 tasks are found (RULES.md section 3, longer list and time by amendment 3). Sonnet, then Docker with rule 9, then Neon. Decided by code.

  python -X utf8 walk.py run      start, or go on after a stop: every settled bug is kept in walk_log.jsonl
  python -X utf8 walk.py show     where it stands
"""
import ctypes
import hashlib
import json
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent.resolve()
sys.path[:0] = [str(HERE), str(HERE / "judge"), str(HERE / "rule9")]
import build_tasks as b  # noqa: E402
import more  # noqa: E402

TESTS, BUILDS, GITS = 5, 2, 2  # at work at once: 5 test containers of 2 threads each, 2 builds and 2 reads of a project's files, so about 14 of the 16 threads
WAITING, MEMORY = 10, 3.0  # Sonnet begins no bug while more than this many wait for Docker; nothing new begins while less than this many GB can still be reserved
LONGEST = 14  # hours: with fewer than 30 tasks after 8 hours the walk goes on until there are 30, but not longer than this
ENVIRONMENT = ("1", "3", "4", "6")  # the first word of a reason that means: this project does not work here


def environment(result):
    return result.split(" ")[0] in ENVIRONMENT


def version():
    h = hashlib.sha256(b.recipe().encode())
    for f in ("walk.py", "count_pool.py", "judge/judge.py", "judge/prompt.txt", "judge/system.txt", "rule9/rule9.py", "pool_log.jsonl", "more.py"):
        h.update((HERE / f).read_bytes())
    return h.hexdigest()[:16]


class Memory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *((k, ctypes.c_ulonglong) for k in ("ram", "ram_free", "all", "free", "v", "v_free", "x"))]


def can_reserve():
    """GB that programs can still reserve on this computer."""
    m = Memory(size=ctypes.sizeof(Memory))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise OSError("the computer does not say how much memory is left")
    return m.free / 2 ** 30


class Room:
    """Called right before any new work. Waits while too little memory can be reserved."""

    def __init__(self, say, least=MEMORY, free=can_reserve, look=5):
        self.say, self.least, self.free, self.look, self.low, self.lock = say, least, free, look, False, threading.Lock()

    def __call__(self, stop=lambda: False):
        """False when the work was stopped first."""
        while (left := self.free()) < self.least:
            self.tell(True, left)
            if stop():
                return False
            time.sleep(self.look)
        self.tell(False, left)
        return True

    def tell(self, low, left):
        with self.lock:
            if low != self.low:
                self.low = low
                self.say(f"LOW MEMORY: {left:.1f} GB can be reserved, nothing new begins" if low else f"MEMORY IS BACK: {left:.1f} GB can be reserved")


class Gate:
    """`with gate:` at most n at once, and only when there is memory for new work."""

    def __init__(self, n, room):
        self.slots, self.room = threading.Semaphore(n), room

    def __enter__(self):
        self.slots.acquire()
        self.room()

    def __exit__(self, *a):
        self.slots.release()


def patient(ready, waiting, room, most=WAITING, look=2):
    """judge.py's `ready`, asked right before every call: Sonnet waits as well while too many bugs wait for Docker, both judges while memory is short."""
    def go(which, stop):
        while which == "sonnet" and waiting() > most:
            if stop():
                return False
            time.sleep(look)
        return ready(which, stop) and room(stop)
    return go


class Walk:
    """order: [[bug, ...] per project]. first(bug, order), last(bug, order) -> (accepted, reason) or None when stopped. build(bug, order) -> row with `result`: PASS, a reason, or ERROR.
    A bug is out at the first judge, out in Docker, out at the last judge, or valid. Within a project the bugs go one after another; projects run side by side.
    more() -> the locked order of the projects added by amendment 3, or None while it is not locked. They get the loops after the last one of `order`."""

    def __init__(self, order, first, build, last, log, say, want=b.WANT, least=b.LEAST, per=b.PER_REPO, hours=b.HOURS, side_by_side=None, clock=time.time, tries=3, docker=None, more=lambda: [], longest=LONGEST):
        self.more, self.longest, self.old = more, longest, len(order)
        added = more()
        self.whole, order = added is not None, [*order, *(added or [])]  # whole: the added projects are known
        self.order, self.first, self.build, self.last, self.log, self.say, self.clock, self.tries = order, first, build, last, Path(log), say, clock, tries
        self.places, self.line, self.inside = docker or 10 ** 9, [], 0  # places for bugs in Docker, who waits for one, how many are taken
        self.want, self.least, self.per, self.hours, self.side = want, least, per, hours, side_by_side or want
        self.c, self.done, self.begun, self.pauses, self.yes = threading.Condition(), {}, None, [], []  # yes: the valid bugs as they were finished
        self.passed, self.state, self.halted = {}, {}, None  # passed: {(loop, place): bug}; state: {(loop, place): "running" | "PASS" | "none" | "ERROR"}
        self.look = 5  # seconds between two looks for the added projects
        self.where = [{"next": 0, "bad": 0, "skipped": False} for _ in order]
        if self.log.exists():
            for r in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()):
                if r["event"] == "begin":
                    self.begun = r["at"]
                elif r["event"] == "pause":
                    self.pauses.append((r["at"], r["until"]))
                elif r["event"] in ("first", "built", "last") and r.get("result") != "ERROR":
                    self.done[r["event"], r["repo"], r["pr"]] = r
        self.yes = [(repo, pr) for (e, repo, pr), r in self.done.items() if e == "last" and r["accepted"]]
        self.replay = True  # what an earlier start has settled, in the same order
        for loop, place in [*self.turns(False), *self.turns(True)]:
            if self.first_time(loop) or self.state.get((loop - 1, place)) == "PASS":
                s = self.one(loop, place)
                if s in ("PASS", "none"):
                    self.state[loop, place] = s
        self.replay = False

    def turns(self, added):
        """(loop, place) in the locked order: three loops over the first list, then three over the added one."""
        places = range(self.old, len(self.order)) if added else range(self.old)
        return [(loop, place) for loop in range(1 + self.per * added, 1 + self.per * (1 + added)) for place in places]

    def first_time(self, loop):
        return loop in (1, self.per + 1)

    def note(self, event, **r):
        r = {"event": event, "at": self.clock(), **r}
        with self.c, self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return r

    def begin(self):
        """The hours start with the first call of a judge and go on through every restart. Only the waits for Neon's 5-hour limit do not count."""
        with self.c:
            if self.begun is None:
                self.begun = self.note("begin")["at"]

    def pause(self, until):
        """Neon's 5-hour limit is used up from now to `until`. Everything else goes on meanwhile."""
        with self.c:
            if until > max([self.clock(), *(z for _, z in self.pauses)]):
                self.pauses.append((self.note("pause", until=until)["at"], until))

    def used(self, at):
        """Seconds of the 8 (or 14) hours that were used at this time: all of them since the first call, without the waits for Neon's 5-hour limit."""
        waits, end = 0, self.begun
        for a, z in sorted(self.pauses):
            a, z = max(a, end), min(z, at)
            if z > a:
                waits, end = waits + z - a, z
        return at - self.begun - waits

    def late(self):
        """Time is up after 8 hours with at least 30 tasks; with fewer, as soon as there are 30; and in any case after 14 hours."""
        if self.begun is None:
            return False
        used = self.used(self.clock())
        return used >= self.longest * 3600 or used >= self.hours * 3600 and len(self.yes) >= self.least

    def in_time(self, z):
        """Whether a valid bug (the last judge's row) was finished in time: within the 8 hours, or later as one of the first 30."""
        used = self.used(z["at"])
        return used < self.hours * 3600 or used < self.longest * 3600 and self.yes.index((z["repo"], z["pr"])) < self.least

    def full(self):
        return len(self.passed) >= self.want

    def stopped(self):
        """No new bug is started."""
        return bool(self.halted) or self.full() or self.late()

    def enter(self, order):
        """Waits for a place in Docker: the earlier in the locked order goes first. False when the work was stopped first."""
        with self.c:
            self.line.append(order)
            self.c.wait_for(lambda: self.halted or self.late() or self.inside < self.places and min(self.line) == order)
            self.line.remove(order)
            go = not self.halted and not self.late()
            self.inside += go
            self.c.notify_all()
        return go

    def leave(self):
        with self.c:
            self.inside -= 1
            self.c.notify_all()

    def waiting(self):
        """How many bugs have passed Sonnet and wait for a place in Docker."""
        return len(self.line)

    def one(self, loop, place):
        """The next valid bug of this project, or `none`."""
        w, bugs = self.where[place], self.order[place]
        while w["next"] < len(bugs) and not w["skipped"]:
            bug = bugs[w["next"]]
            key = bug["repo"], bug["pr"]
            a = self.ask("first", self.first, bug, key, loop, place)
            if isinstance(a, str):
                return a
            if not a["accepted"]:
                w["next"] += 1
                continue
            d = self.done.get(("built", *key))
            if d is None:  # a bug that has begun is finished, also after the 40th
                if self.replay or not self.enter((loop, place)):
                    return "stopped"
                try:
                    for n in range(self.tries):
                        d = self.build(bug, (loop, place))
                        d = self.note("built", loop=loop, place=place, **d)
                        if d["result"] != "ERROR":
                            break
                        self.say("ERROR", n + 1, *key, str(d.get("details"))[-300:])
                finally:
                    self.leave()
                self.say("built", place, *key, d["result"], f"{d.get('seconds')}s", str(d.get("details") or "")[:160])
                if d["result"] == "ERROR":
                    return "ERROR"
                self.done["built", *key] = d
            if d["result"] == "PASS":
                w["bad"] = 0  # the project works here, whatever the last judge says
                z = self.ask("last", self.last, bug, key, loop, place)
                if isinstance(z, str):
                    return z
                w["next"] += 1
                if not z["accepted"]:
                    continue
                if not self.in_time(z):  # only what was finished in time counts
                    return "stopped"
                with self.c:
                    self.passed[loop, place] = {"loop": loop, "place": place, **bug, "at": z["at"]}
                return "PASS"
            w["next"] += 1
            w["bad"] = w["bad"] + 1 if environment(d["result"]) else 0
            if w["bad"] == 2 and w["next"] < len(bugs):
                w["skipped"] = True
                if not self.replay:
                    self.say("SKIP", place, bug["repo"], f"two environment failures in a row; {len(bugs) - w['next']} bugs left out")
                    self.note("skipped", place=place, repo=bug["repo"], left_out=len(bugs) - w["next"])
        return "none"

    def ask(self, which, judge, bug, key, loop, place):
        """The row of a judge's ruling, or `stopped` or `ERROR`. The first judge begins a bug, so it is not asked once no new bug may begin; the last one finishes it."""
        got = self.done.get((which, *key))
        if got is None:
            if self.replay or (self.stopped() if which == "first" else self.halted or self.late()):
                return "stopped"
            if which == "first":
                self.begin()
            said = self.settle(lambda: judge(bug, (loop, place)), "judge", bug)
            if said is None:
                return "stopped"
            if said == "ERROR":
                return "ERROR"
            with self.c:
                got = self.done[which, *key] = self.note(which, loop=loop, place=place, repo=key[0], pr=key[1], accepted=said[0], result=said[1])
                if which == "last" and said[0]:
                    self.yes.append(key)
            self.say(which, place, *key, "ACCEPTED" if said[0] else said[1][:160])
        return got

    def settle(self, work, what, bug):
        for n in range(self.tries):
            try:
                return work()
            except Exception as e:
                if type(e).__name__ == "Halt":
                    self.halt(f"{e}")
                    return None
                self.say("ERROR", n + 1, what, bug["repo"], bug["pr"], repr(e)[-300:])
                last = repr(e)
                if what == "judge" and "failed" in last:  # judge.py has already tried three times
                    break
        self.note("error", what=what, repo=bug["repo"], pr=bug["pr"], details=last[-1000:])
        return "ERROR"

    def halt(self, why):
        with self.c:
            if not self.halted:
                self.halted = why
                self.note("halt", why=why)
                self.say("HALT:", why)
            self.c.notify_all()

    def run(self):
        """Starts projects in the locked order: first every project's first task, then second ones, then third ones. When all of this is finished, the same with the added projects. Returns how it ended."""
        def work(loop, place):
            try:
                s = self.one(loop, place)
            except Exception as e:
                self.halt(f"walk.py failed on {self.order[place][0]['repo']}: {e!r}")
                s = "ERROR"
            with self.c:
                self.state[loop, place] = s
                self.c.notify_all()

        def tick():
            while not over.wait(5):
                with self.c:
                    self.c.notify_all()

        def through(p, turns):
            for loop, place in turns:
                if (loop, place) in self.state:
                    continue
                if not self.first_time(loop):
                    with self.c:
                        self.c.wait_for(lambda: self.state[loop - 1, place] != "running" or self.stopped())
                    if self.stopped():
                        return
                    if self.state[loop - 1, place] != "PASS":
                        self.state[loop, place] = "none"
                        continue
                with self.c:
                    self.c.wait_for(lambda: self.stopped() or running() < min(self.side, max(12, 2 * (self.want - len(self.passed)))))
                    if self.stopped():
                        return
                    self.state[loop, place] = "running"
                p.submit(work, loop, place)
        running = lambda: sum(s == "running" for s in self.state.values())
        over = threading.Event()
        threading.Thread(target=tick, daemon=True).start()
        with ThreadPoolExecutor(self.side) as p:
            through(p, self.turns(False))
            with self.c:
                self.c.wait_for(lambda: self.stopped() or not running())
            if not self.stopped() and self.known():
                through(p, self.turns(True))
        over.set()
        return self.end()

    def known(self):
        """Waits until the added projects are locked, if they are not yet. False when the work was stopped first."""
        if not self.whole:
            self.say("WAITING for the added projects to be locked")
        while not self.whole:
            try:
                added = self.more()
            except Exception as e:
                self.halt(f"the added projects cannot be read: {e!r}")
                return False
            if added is None:
                with self.c:
                    self.c.wait(self.look)
                if self.stopped():
                    return False
                continue
            with self.c:
                self.order = [*self.order, *added]
                self.where += [{"next": 0, "bad": 0, "skipped": False} for _ in added]
                self.whole = True
        if len(self.order) > self.old:
            self.say("ADDED", len(self.order) - self.old, "projects,", sum(map(len, self.order[self.old:])), "bugs")
        return True

    def chosen(self):
        """The first 40 valid bugs in the locked order: by loop, then by place."""
        return [self.passed[k] for k in sorted(self.passed)][:self.want]

    def end(self):
        n, errors = len(self.passed), [self.order[pl][0]["repo"] for (_, pl), s in self.state.items() if s == "ERROR"]
        how = "HALTED" if self.halted else "FULL" if n >= self.want else "TIME, ENOUGH" if self.late() and n >= self.least else "TIME, TOO FEW" if self.late() else "LIST AT ITS END"
        row = self.note("end", how=how, tasks=n, chosen=[[t["repo"], t["pr"]] for t in self.chosen()], unsettled_projects=errors, why=self.halted)
        self.say("END", how, n, "tasks; unsettled projects:", errors or "none", self.halted or "")
        return row


# ---------------------------------------------------------------- the real thing

class Light(dict):
    """What the judges see of one bug, without the files of the whole project: those are read from git each time a judge's container needs them. Kept for every bug they filled the memory of the computer."""

    def __init__(self, item, files):
        super().__init__((k, v) for k, v in item.items() if k != "repo_tar")
        self.files = files

    def __missing__(self, key):
        if key != "repo_tar":
            raise KeyError(key)
        return self.files()


def real(order=None, out=HERE, no_judges=False):
    """The arguments are only for selftest_real.py, which walks through bugs that were used before, into a folder of its own."""
    import judge as j
    import rule9
    lines = threading.Lock()

    def say(*a):
        line = time.strftime("%H:%M:%S ") + " ".join(map(str, a))
        with lines:
            print(line, flush=True)
            with open(out / "walk.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
    for line in (HERE / "RULES.sha256").read_text(encoding="utf-8").splitlines() if order is None else []:
        h, f = line.split(" *")
        assert hashlib.sha256((HERE / f).read_bytes()).hexdigest() == h, f"{f} is not what was locked"
    j.check_programs()
    judges = j.Judges(out / "judged", say, lambda: walk.stopped())
    items, root, fetching = {}, out / "tasks", threading.Semaphore(GITS)
    root.mkdir(exist_ok=True)

    def item(bug):
        """What the judges see. Raises Reject when the bug fails before anyone is asked."""
        with fetching:
            s = b.settle_source(bug, {})
            return Light(j.prepare(s["d"], s["base"], s["merge"], s["issue"]["title"], s["issue"]["body"]), lambda: files(bug))

    def files(bug):
        with fetching:
            s = b.settle_source(bug, {})
            return b.git(s["d"], "archive", "--format=tar", s["base"], timeout=900)

    def ask(which, bug, order, stop=None):
        r = judges.ask(which, f"{bug['repo'].replace('/', '__')}-{bug['pr']}", items.get((bug["repo"], bug["pr"])) or item(bug), order, stop)
        return r and (r["verdict"] == "pass", f"10 {which}: {r['verdict']}: {r['why']}"[:600])

    def first(bug, order):
        try:
            x = items[bug["repo"], bug["pr"]] = item(bug)
        except b.Reject as e:
            return False, e.args[0]
        if not x["tests"]:
            return False, "10 the PR adds or changes no test function"
        return ask("sonnet", bug, order)

    def last(bug, order):
        """Neon gets the same words and files as Sonnet and is not told what the bug has passed."""
        r = ask("neon", bug, order, lambda: bool(walk.halted) or walk.late())
        if r and not r[0]:
            b.sh([b.DOCKER, "image", "rm", "-f", b.tag(root / b.folder_of(bug))], check=False)
        return r

    def build(bug, order):
        tests = (items.get((bug["repo"], bug["pr"])) or item(bug))["tests"]
        r = b.attempt(bug, root, lambda t: j.judged(t, tests))
        if r["result"] == "PASS":
            try:
                nine = rule9.decide(root / r["folder"])
            except Exception as e:
                return {**r, "result": "ERROR", "details": f"rule 9: {e!r}"[-1000:]}
            if nine["out"]:
                r.update(result="9 the tests use a name that nobody was told about", details=nine["names"])
                b.sh([b.DOCKER, "image", "rm", "-f", b.tag(root / r["folder"])], check=False)
        return r
    if no_judges:
        first = last = lambda bug, o: (True, "not asked")
    walk = Walk(order or b.ordered(), first, build, last, out / "walk_log.jsonl", say, docker=TESTS + BUILDS, more=(lambda: []) if order else more.ordered)
    judges.neon_waits, room = walk.pause, Room(say)
    judges.ready = patient(judges.ready, walk.waiting, room)
    b.RUNS, b.BUILDS = Gate(TESTS, room), Gate(BUILDS, room)
    b.uv_image()
    say("START version", version(), walk.old, "projects and", len(walk.order) - walk.old, "added,", sum(map(len, walk.order)), "bugs; settled before:", len(walk.done), "Neon quota left", j.neon_quota(fresh=True))
    walk.note("start", version=version())
    end = walk.run()
    say("Neon quota left", j.neon_quota(fresh=True))
    return end


def saved_walk(log=HERE / "walk_log.jsonl"):
    """The walk as its log tells it. Starts nothing."""
    return Walk(b.ordered(), None, None, None, log, print, more=more.ordered)


def show():
    walk = saved_walk()
    rows = [json.loads(x) for x in walk.log.read_text(encoding="utf-8").splitlines()]
    now = time.time()
    of = lambda e: [r for (k, *_), r in walk.done.items() if k == e]
    yes = lambda e: sum(r["accepted"] for r in of(e))
    print(f"{walk.used(now) / 3600:.2f} h of the {walk.hours} (at most {walk.longest}), {(now - walk.begun) / 3600:.2f} h since the start; Sonnet {yes('first')} of {len(of('first'))}; Docker {sum(r['result'] == 'PASS' for r in of('built'))} of {len(of('built'))}; Neon {yes('last')} of {len(of('last'))}; tasks {len(walk.passed)}")
    short = lambda t: ":".join(t.split(":")[:2]) if t.startswith("10 ") else t
    print("Sonnet:", dict(Counter(short(r["result"]) for r in of("first") if not r["accepted"])))
    print("Docker:", dict(Counter(r["result"] for r in of("built"))))
    print("Neon:", dict(Counter(short(r["result"]) for r in of("last"))))
    print("skipped:", [r["repo"] for r in rows if r["event"] == "skipped"], "errors:", [(r["repo"], r["pr"]) for r in rows if r["event"] == "error"], "pauses:", len(walk.pauses))


if __name__ == "__main__":
    {"run": real, "show": show}[sys.argv[1]]()
