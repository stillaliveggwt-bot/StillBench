"""How long will choosing the tasks take? Replays the real container times of round 1 (round1_times.json) under the old and the new way of working.

  python -X utf8 round2/simulate.py replay            round 1 again, old way and new way; the old way must come near the real 5 hours
  python -X utf8 round2/simulate.py round2            round 2's real list of bugs, with projects that behave like those of round 1
  python -X utf8 round2/simulate.py measured          the same with the judges' real times from the trial, in the order that was approved
No model and no Docker is used. What a judge will accept is not known yet, so several shares are tried.
"""
import heapq
import json
import random
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent.resolve()
RUNS, BUILDS, OVERHEAD, LIMIT = 7, 5, 30, 600
R1 = json.loads((HERE / "round1_times.json").read_text(encoding="utf-8"))
RULE9 = {(x["repo"], x["pr"]) for x in map(json.loads, (HERE.parent / "pilot/superseded/walk5/rule9_log.jsonl").read_text(encoding="utf-8").splitlines()) if x["out"]}
env = lambda r: r[0] in "1346"  # the code's own reason: does not install / tests fail after the real fix / does not finish / second copy


class Sim:
    def __init__(self):
        self.now, self.q, self.n, self.free, self.wait = 0, [], 0, {"run": RUNS, "build": BUILDS, "quiet": 1, "none": 10**9}, defaultdict(list)

    def go(self, g):
        self.step(g, None)

    def at(self, t, g):
        self.n += 1
        heapq.heappush(self.q, (t, self.n, g))

    def step(self, g, _):
        try:
            kind, amount, seconds = next(g)
        except StopIteration:
            return
        self.wait[kind].append((amount, seconds, g))
        self.serve(kind)

    def serve(self, kind):
        while self.wait[kind] and self.wait[kind][0][0] <= self.free[kind]:
            amount, seconds, g = self.wait[kind].pop(0)
            self.free[kind] -= amount
            self.at(self.now + seconds, (g, kind, amount))

    def run(self, until=float("inf")):
        while self.q and self.q[0][0] <= until:
            self.now, _, (g, kind, amount) = heapq.heappop(self.q)
            self.free[kind] += amount
            self.serve(kind)
            self.step(g, None)


def bug_steps(sim, bug, new, done):
    """One bug in Docker, step by step, with the seconds it really took in round 1."""
    sec = lambda label: sum(s for s, _ in bug["runs"].get(label, {}).values())
    late = lambda label: any(t for _, t in bug["runs"].get(label, {}).values())
    yield "none", 0, OVERHEAD
    yield "build", 1, bug["build"] or 60
    for label in ("quick-before", "quick-after", "after1"):
        if label in bug["runs"]:
            yield "run", 1, sec(label)
            if late(label):
                if new:
                    break  # out at once
                yield "run", 3, sec(label + "-again1") or LIMIT
    if bug["result"] == "PASS":
        for group in ([f"before{i}" for i in (1, 2, 3)] + ["after2", "after3"], ["verify-gold", "verify-empty"]):
            left = [len(group)]

            def one(label):
                yield "run", 1, sec(label)
                left[0] -= 1
            for label in group:
                sim.go(one(label))
            while left[0]:
                yield "none", 0, 5
    done(bug)


def walk(repos, want, new, hours=None, judged_at=None):
    """repos: in order, each a list of (loop, bug). Returns (time of every accepted task in order of finding, attempts)."""
    sim, got, tried, state = Sim(), [], [0], {"i": 0, "active": 0}

    def start():
        while state["i"] < len(repos) and len(got) < want and state["active"] + len(got) < want:
            bugs = repos[state["i"]]
            state["i"] += 1
            state["active"] += 1
            sim.go(project(bugs))

    def project(bugs):
        bad = 0
        for b in bugs:
            if judged_at and judged_at(b) > sim.now:
                yield "none", 0, judged_at(b) - sim.now
            out = []
            tried[0] += 1
            yield from bug_steps(sim, b, new, out.append)
            if b["result"] == "PASS" and (b["repo"], b["pr"]) not in RULE9:
                got.append(sim.now)
                break
            bad = bad + 1 if env(b["result"]) else 0
            if new and bad == 2:
                break
            if len(got) >= want:
                break
        state["active"] -= 1
        start()
    start()
    sim.run(hours * 3600 if hours else float("inf"))
    return got, tried[0]


def replay():
    by = defaultdict(list)
    for b in sorted(R1, key=lambda b: b["started"]):
        by[b["place"]].append(b)
    repos = [by[i] for i in sorted(by)]
    real = max(b["wall"] for b in R1)
    for name, new in (("old way", False), ("new way", True)):
        got, n = walk(repos, 20, new)
        print(f"{name}: {len(got)} tasks from {n} bugs, the last one after {max(got) / 3600:.1f} h; first 19 after {sorted(got)[min(18, len(got) - 1)] / 3600:.1f} h")
    print("really, round 1: 20 tasks from 63 bugs in 5.0 h; 19 after", 2.7, "h")


JUDGES = {"sonnet": 6, "neon": 4}  # calls at the same time: a guess, to be measured
JUDGE_SECONDS = 180  # a guess: Opus needed 3.6 minutes in round 1 for a bug of 20 lines or more, with writing the fix
SLOWER = 1.25  # the replay of round 1 gives 4.3 hours where 5.0 were needed


def one_night(per, kinds, good, passes, rng, fair, works, sonnet_first, hours=8, want=40, times=None, shares=None, quota=None, neon_last=False, as_walk=False):
    """neon_last: Sonnet, Docker, Neon (the order that was locked). as_walk: as many projects side by side as walk.py takes."""
    """Judges and Docker as one line of work. Every repo goes: judge a bug, if accepted Docker, else the next bug; three rounds of one task per repo."""
    sim, order = Sim(), sorted(per)
    sim.free.update(JUDGES)
    rng.shuffle(order)
    first, second = shares or (fair ** 0.5, fair ** 0.5)  # share that the first judge accepts, if the two judges are independent
    repos = {}
    for r in order:
        k = rng.choice(sorted(kinds))
        repos[r] = {"kind": k, "ok": k in good, "left": len(per[r]), "bad": 0, "out": False}
    left5, reset, week = (quota["five"], quota["reset"] * 3600 / SLOWER, quota["week"]) if quota else (1, 0, 1)
    pauses = {}  # {end: start} of the times when Neon's 5-hour limit was used up
    state5 = {"left": left5, "reset": reset, "week": week}

    def neon_ready():
        """Seconds to wait for Neon's 5-hour limit; None when the week is used up. Takes the call's part from both limits."""
        if not quota:
            return 0
        while sim.now >= state5["reset"]:
            state5.update(left=1.0, reset=state5["reset"] + 5 * 3600 / SLOWER)
        if state5["week"] < 0.03:
            return None
        if state5["left"] < 0.03:
            pauses[state5["reset"]] = min(sim.now, pauses.get(state5["reset"], sim.now))
            return state5["reset"] - sim.now + 60
        part = rng.choice(quota["parts"])
        state5["left"] -= part * quota["five_per_call"]
        state5["week"] -= part * quota["week_per_call"]
        return 0
    got, c, todo, state = [], Counter(), [(r, n) for n in range(3) for r in order], {"i": 0, "active": 0}

    def start():
        room = lambda: len(got) < want and state["active"] < min(want, max(12, 2 * (want - len(got)))) if as_walk else state["active"] + len(got) < want
        while state["i"] < len(todo) and room():
            r, _ = todo[state["i"]]
            state["i"] += 1
            if repos[r]["left"] and not repos[r]["out"]:
                state["active"] += 1
                sim.go(project(repos[r]))

    def neon(left, seconds):
        yield "neon", 1, seconds
        left[0] -= 1

    def ask_neon():
        """One call of Neon, after the wait that its limits ask for. False when the week is used up."""
        while True:
            w = neon_ready()
            if w is None:
                c["week used up"] = 1
                return False
            if not w:
                break
            yield "none", 0, w
        c["neon"] += 1
        yield "neon", 1, rng.choice(times["neon"]) if times else JUDGE_SECONDS * rng.uniform(0.5, 1.5)
        return True

    def project(r):
        while r["left"] and not r["out"] and len(got) < want:
            r["left"] -= 1
            c["sonnet"] += 1
            yes1, yes2 = rng.random() < first, rng.random() < second
            took = lambda which="sonnet": rng.choice(times[which]) if times else JUDGE_SECONDS * rng.uniform(0.5, 1.5)
            left = [0]
            if not sonnet_first:
                left[0] = 1
                c["neon"] += 1
                sim.go(neon(left, took()))
            yield "sonnet", 1, took()
            if sonnet_first and yes1 and not neon_last:
                if not (yield from ask_neon()):
                    state["active"] -= 1
                    return
            while left[0]:
                yield "none", 0, 5
            if not yes1 or not (yes2 or neon_last):
                continue
            c["docker"] += 1
            bug = {**rng.choice(passes[r["kind"]]), "result": "PASS" if rng.random() < works else "2 "} if r["ok"] else rng.choice(kinds[r["kind"]])
            yield from bug_steps(sim, bug, True, lambda b: None)
            if bug["result"] == "PASS":
                r["bad"] = 0
                if neon_last:
                    if not (yield from ask_neon()):
                        state["active"] -= 1
                        return
                    if not yes2:
                        continue
                got.append(sim.now * SLOWER / 3600)
                break
            r["bad"] = r["bad"] + 1 if env(bug["result"]) else 0
            r["out"] = r["bad"] == 2
        state["active"] -= 1
        start()
    start()
    sim.run()
    c["pauses"] = [(a * SLOWER / 3600, z * SLOWER / 3600) for z, a in sorted(pauses.items())]
    return sorted(got), c


def pool():
    per, kinds = defaultdict(list), defaultdict(list)
    for x in map(json.loads, (HERE / "pool_log.jsonl").read_text(encoding="utf-8").splitlines()):
        if not x["failed"]:
            per[x["repo"]].append(x)
    for b in R1:
        kinds[b["repo"]].append(b)
    passes = {r: p for r, bs in kinds.items() if (p := [b for b in bs if b["result"] == "PASS"])}
    return per, kinds, passes


def round2(trials=200):
    per, kinds, passes = pool()
    print(f"{sum(map(len, per.values()))} bugs in {len(per)} repos; in round 1 the setting worked in {len(passes)} of {len(kinds)} repos")
    q = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
    for sonnet_first in (True, False):
        print("Neon only sees what Sonnet accepted" if sonnet_first else "both judges see every bug")
        for fair in (0.1, 0.2, 0.3, 0.4, 0.6):
            r = [one_night(per, kinds, passes, passes, random.Random(t), fair, 0.7, sonnet_first) for t in range(trials)]
            t40 = [g[39] if len(g) >= 40 else 99 for g, _ in r]
            at8 = [sum(x <= 8 for x in g[:40]) for g, _ in r]
            m = lambda k: f"{q([c[k] for _, c in r], .5)} ({q([c[k] for _, c in r], .1)}-{q([c[k] for _, c in r], .9)})"
            print(f"  accepted by both {fair:.0%}: hours to 40 tasks {q(t40, .5):.1f} ({q(t40, .1):.1f}-{q(t40, .9):.1f}); 40 within 8 h in {sum(x <= 8 for x in t40) / trials:.0%}, at least 30 in {sum(x >= 30 for x in at8) / trials:.0%}; "
                  f"calls Sonnet {m('sonnet')}, Neon {m('neon')}; bugs in Docker {m('docker')}")


def with_quota(starts="18.5", week=None, clock="all", way="neon-second", trials=150):
    """The approved order with Neon's limits as the trial measured them. starts: the hour of the day of the first call (the 5-hour limit is given back at 22:22 today)."""
    per, kinds, passes = pool()
    rows = [r for r in map(json.loads, (HERE / "judge/trial_log.jsonl").read_text(encoding="utf-8").splitlines())]
    times = {w: [r["seconds"] + 5 for r in rows if r["judge"] == w] for w in JUDGES}
    tokens = [r["tokens"]["input_tokens"] + r["tokens"]["output_tokens"] for r in rows if r["judge"] == "neon"]
    q = json.loads((HERE / "judge/trial_quota.json").read_text(encoding="utf-8"))
    used = {k: (q["before"][k][0] - q["after"][k][0]) / 20 for k in ("weekly", "5h")}
    start = float(starts)
    quota = {"five": q["after"]["5h"][0] if start < 22.37 else 1.0, "reset": (22.37 if start < 22.37 else 27.37) - start, "week": q["after"]["weekly"][0], "five_per_call": used["5h"], "week_per_call": used["weekly"],
             "parts": [t / st.mean(tokens) for t in tokens]}
    print(f"start {start}: one call takes {used['5h']:.2%} of 5 hours and {used['weekly']:.2%} of the week; left {quota['five']:.0%} and {quota['week']:.0%}")
    if week:
        quota["week"] = float(week)
    print("clock:", clock, "week left:", quota["week"], "order:", "Sonnet, Docker, Neon" if way == "neon-last" else "Sonnet, Neon, Docker")
    on = lambda t, c: t - (sum(min(t, z) - a for a, z in c["pauses"] if a < t) if clock == "without-pauses" else 0)
    y = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
    for p1, p2 in ((.55, .82), (.45, .70), (.38, .58), (.32, .49), (.25, .37)):
        r = [one_night(per, kinds, passes, passes, random.Random(t), None, 0.7, True, times=times, shares=(p1, p2), quota=quota, neon_last=way == "neon-last", as_walk=True) for t in range(trials)]
        at8 = [sum(on(x, c) <= 8 for x in g[:40]) for g, c in r]
        n = [c["neon"] for _, c in r]
        print(f"  accepted by both {p1 * p2:.0%}: tasks after 8 h {y(at8, .5)} ({y(at8, .1)}-{y(at8, .9)}); 40 in {sum(x >= 40 for x in at8) / trials:.0%}, at least 30 in {sum(x >= 30 for x in at8) / trials:.0%}; Neon calls to the end {y(n, .5)} ({y(n, .1)}-{y(n, .9)}), Docker {y([c['docker'] for _, c in r], .5)}, Sonnet {y([c['sonnet'] for _, c in r], .5)}; "
              f"week used up first in {sum(c['week used up'] for _, c in r) / trials:.0%}; clock time of the last task {(lambda e: '-'.join(f'{(start + y(e, p)) % 24:.1f}h' for p in (.1, .5, .9)))([max(x for x in g[:40] if on(x, c) <= 8) for g, c in r])}")


def measured(trials=200):
    """Times and shares from judge/trial_log.jsonl. The bugs of round 2 are longer than most of round 1's 20 tasks, so smaller shares are tried too."""
    per, kinds, passes = pool()
    rows = {(r["id"], r["judge"]): r for r in map(json.loads, (HERE / "judge/trial_log.jsonl").read_text(encoding="utf-8").splitlines())}
    times = {w: [r["seconds"] + 5 for (_, j), r in rows.items() if j == w] for w in JUDGES}
    ids = sorted({i for i, _ in rows})
    yes = [i for i in ids if rows[i, "sonnet"]["verdict"] == "pass"]
    p1, p2 = len(yes) / len(ids), sum(rows[i, "neon"]["verdict"] == "pass" for i in yes) / len(yes)
    print(f"Sonnet accepts {p1:.0%}, Neon {p2:.0%} of those; seconds: " + "; ".join(f"{w} median {st.median(t):.0f}, most {max(t):.0f}" for w, t in times.items()))
    q = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
    for part in (1, 0.75, 0.5, 0.35, 0.2):
        shares = p1 * part ** 0.5, p2 * part ** 0.5
        r = [one_night(per, kinds, passes, passes, random.Random(t), None, 0.7, True, times=times, shares=shares) for t in range(trials)]
        t40 = [g[39] if len(g) >= 40 else 99 for g, _ in r]
        at8 = [sum(x <= 8 for x in g[:40]) for g, _ in r]
        m = lambda k: f"{q([c[k] for _, c in r], .5)} ({q([c[k] for _, c in r], .1)}-{q([c[k] for _, c in r], .9)})"
        print(f"  accepted by both {shares[0] * shares[1]:.0%}: hours to 40 tasks {q(t40, .5):.1f} ({q(t40, .1):.1f}-{q(t40, .9):.1f}); 40 within 8 h in {sum(x <= 8 for x in t40) / trials:.0%}, at least 30 in {sum(x >= 30 for x in at8) / trials:.0%}; "
              f"calls Sonnet {m('sonnet')}, Neon {m('neon')}; bugs in Docker {m('docker')}")


if __name__ == "__main__":
    {"replay": replay, "round2": round2, "measured": measured, "quota": with_quota}[sys.argv[1]](*sys.argv[2:])
