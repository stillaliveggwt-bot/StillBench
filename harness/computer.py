"""Looks after the computer during the exam and the grading (the user's orders of 24 Dec 2026, RULES.md section 12, amendments 7 and 8). It reads no answer and no result, and never ends a program of the user.

- Other heavy programs: before the exam and before each round of checks it waits until there are none. After 30 minutes of waiting the exam begins all the same and that is written down (both models sit side by side on the same computer); the checks go on waiting for as long as it takes, and the 30 minutes are written down so that the user is told. One that starts later is only written down.
- Docker down: nothing new starts (exam_run.py asks for Docker before every attempt), Docker Desktop is opened again, once. The second time everything stops and the user is asked.

Everything goes to computer.jsonl in the exam's folder, and from there into the report.

  python -X utf8 computer.py        shows what counts as heavy now, over 10 seconds
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import exam
from start import members

CORES, MEMORY = 2.0, 4.0  # heavy: all processes of one name together keep two of the 16 cores busy (the exam uses up to 8, the checks up to 12), or one process has reserved so many GB
LOOK, TWICE, LONGEST, OPENS = 15, 2, 1800, 300  # seconds between two looks; looks in a row that decide; seconds to wait for others; seconds that Docker may take to open
DESKTOP = "C:/Users/USER/AppData/Local/Programs/DockerDesktop/Docker Desktop.exe"
OWN = re.compile(r"(system|registry|memcompression|memory compression|secure system|idle|vmmem.*|wsl.*|vmcompute\.exe|vmwp\.exe|docker.*|com\.docker.*|claude\.exe)?$", re.I)  # Windows itself, Docker and the Claude app that this work runs in




# ---------------------------------------------------------------- programs

def programs():
    """{pid: (name, parent, created, CPU seconds, reserved GB, session)} of everything that runs: one call of Windows, no program is started."""
    size, need = 1 << 20, ctypes.c_ulong()
    while True:
        buf = ctypes.create_string_buffer(size)
        code = ctypes.windll.ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(need)) & 0xFFFFFFFF
        if code != 0xC0000004:
            break
        size = need.value + (1 << 18)
    if code:
        raise OSError(f"NtQuerySystemInformation: {code:#x}")
    out, at, base = {}, 0, ctypes.addressof(buf)
    n = lambda kind, o: kind.from_buffer(buf, at + o).value
    while True:
        length, name = n(ctypes.c_ushort, 56), n(ctypes.c_void_p, 64)
        out[n(ctypes.c_ulonglong, 80)] = (ctypes.wstring_at(name, length // 2) if name and base <= name < base + size else "", n(ctypes.c_ulonglong, 88), n(ctypes.c_longlong, 32),
                                          (n(ctypes.c_longlong, 40) + n(ctypes.c_longlong, 48)) / 1e7, n(ctypes.c_ulonglong, 200) / 2 ** 30, n(ctypes.c_ulong, 100))
        step = n(ctypes.c_ulong, 0)
        if not step:
            return out
        at += step


def descendants(now, me):
    """me and all that it started. A parent's number can be used again, so a child must not be older than its parent."""
    ours, more = {me}, True
    while more:
        new = {p for p, x in now.items() if p not in ours and x[1] in ours and x[1] in now and x[2] >= now[x[1]][2]}
        ours, more = ours | new, bool(new)
    return ours


def service(now, pid):
    """A service of Windows that runs in the user's own session: started by the services.exe of session 0 itself."""
    up = now.get(now[pid][1])
    return bool(up) and up[0].lower() == "services.exe" and up[5] == 0 and up[2] <= now[pid][2]


def others(before, now, seconds, me=None, job=None):
    """{name: (cores, GB, pid of the biggest)} of all programs that are not ours. Ours: what this program has started, also when a program in between is gone (job: the handle from exam_run.die_together)."""
    ours, by = descendants(now, me or os.getpid()) | (members(job) if job else set()), {}
    for pid, (name, _, created, cpu, gb, session) in now.items():
        if pid in ours or session == 0 or OWN.match(name) or service(now, pid):  # session 0: services of Windows
            continue
        used = cpu - (before[pid][3] if pid in before and before[pid][2] == created else 0)
        by.setdefault(name, []).append((used, gb, pid))
    out = {}
    for name, x in by.items():
        cores, gb = sum(u for u, _, _ in x) / seconds, max(g for _, g, _ in x)
        out[name] = cores, gb, max(x, key=lambda y: (y[1] >= MEMORY, y[0]))[2]
    return out


def heavy(before, now, seconds, me=None, job=None):
    return {n: (round(cores, 1), round(gb, 1), pid) for n, (cores, gb, pid) in others(before, now, seconds, me, job).items() if cores >= CORES or gb >= MEMORY}


def script(pid):
    """The file name of the script that a python or node program runs, to tell the user which one it is. Nothing else of its command line is kept."""
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"], capture_output=True, timeout=30, creationflags=0x08000000)
        m = re.search(r"([\w.-]+\.(?:py|js|mjs|ts))\b(?![\\/])", p.stdout.decode("utf-8", "replace"))
        return m[1] if m else None
    except (OSError, subprocess.SubprocessError):
        return None


# ---------------------------------------------------------------- Docker

def docker_up():
    try:
        exam.docker("version", "-f", "{{.Server.Version}}", timeout=30)
        return True
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return False


def open_docker():
    """Through Explorer, so that it belongs to the user's desktop and goes on when this program ends."""
    subprocess.run(["explorer.exe", DESKTOP.replace("/", "\\")], timeout=60)


# ---------------------------------------------------------------- the guard

class Guard:
    def __init__(self, root, what, stop=lambda why: None, up=docker_up, open_=open_docker, look=programs, clock=time.time, sleep=time.sleep, name=script, job=None):
        """what: `exam` or `grading`. stop(why): called when the user has to be asked."""
        self.root, self.what, self.stop, self.up, self.open, self.programs, self.clock, self.sleep, self.name = Path(root), what, stop, up, open_, look, clock, sleep, name
        self.job = job
        self.root.mkdir(parents=True, exist_ok=True)
        self.file, self.lock = self.root / "computer.jsonl", threading.Lock()
        self.down, self.back, self.why, self.last, self.seen, self.quit = False, 0.0, None, None, {}, threading.Event()

    def note(self, event, **more):
        with self.lock, open(self.file, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": self.clock(), "during": self.what, "event": event, **more}, ensure_ascii=False) + "\n")

    def told(self):
        return events(self.root)

    def others(self):
        """The heavy programs since the last look."""
        now, at = self.programs(), self.clock()
        was, self.last = self.last, (now, at)
        return heavy(was[0], now, max(at - was[1], 0.001), job=self.job) if was else {}

    def wait(self, limit=LONGEST):
        """Until there is no other heavy program in two looks in a row. When that takes too long the exam begins all the same; the checks never do."""
        start, clean, met, told = self.clock(), 0, {}, False
        self.last = None
        self.others()
        while clean < TWICE:
            self.sleep(LOOK)
            x = self.others()
            clean = 0 if x else clean + 1
            for n, (cores, gb, pid) in x.items():
                old = met.get(n)
                met[n] = max(cores, old[0] if old else 0), max(gb, old[1] if old else 0), old[2] if old else self.name(pid)
            if x and not told and self.clock() - start >= limit:
                told, begins = True, self.what == "exam"
                self.note("began anyway" if begins else "still waiting", seconds=round(self.clock() - start), programs=met, now=sorted(x))
                print(f"รอครบ {limit // 60} นาทีแล้วยังมีโปรแกรมหนักอื่นรันอยู่: {', '.join(call(n, met[n][2]) for n in x)} " + ("เริ่มสอบตามกติกา" if begins else "ยังไม่ตรวจคะแนน รอต่อจนเครื่องว่าง"), flush=True)
                if begins:
                    return
        if met:
            self.note("waited", seconds=round(self.clock() - start), programs=met)

    # ---- while the exam or the grading runs
    def watch_docker(self):
        for k in range(3):  # a busy Docker is not a dead one
            if self.up():
                return
            self.sleep(5 if k < 2 else 0)
        n = 1 + sum(e["event"] == "docker down" for e in self.told())
        self.down = True
        self.note("docker down", number=n)
        if n >= 2:
            return self.halt(f"Docker ดับครั้งที่ {n} ต้องถามผู้ใช้")
        try:
            self.open()
        except (OSError, subprocess.SubprocessError) as e:
            self.note("docker did not open", error=repr(e)[-200:])
        end = self.clock() + OPENS
        while self.clock() < end:
            if self.up():
                self.back = self.clock()
                self.down = False
                return self.note("docker up")
            self.sleep(3)
        self.halt(f"เปิด Docker กลับไม่ได้ใน {OPENS // 60} นาที ต้องถามผู้ใช้")

    def halt(self, why):
        self.why = why
        self.note("stop", why=why)
        self.stop(why)

    def watch_programs(self):
        """A program that is heavy in two looks in a row is written down, and again when it was not in two looks in a row."""
        x, now = self.others(), self.clock()
        for n, (cores, gb, pid) in x.items():
            s = self.seen.setdefault(n, {"since": now, "looks": 0, "cores": 0, "gb": 0, "script": None, "told": False})
            s.update(looks=s["looks"] + 1, clean=0, cores=max(s["cores"], cores), gb=max(s["gb"], gb), until=now)
            if s["looks"] == TWICE:
                s["script"], s["told"] = self.name(pid), True
                self.note("program", name=n, script=s["script"], since=s["since"], cores=s["cores"], gb=s["gb"])
        for n in [n for n in self.seen if n not in x]:
            s = self.seen[n]
            s["clean"] = s.get("clean", 0) + 1
            if s["clean"] >= TWICE or not s["told"]:
                self.gone(n)

    def gone(self, n, still=False):
        s = self.seen.pop(n)
        if s["told"]:
            self.note("program gone", name=n, script=s["script"], since=s["since"], until=s["until"], cores=s["cores"], gb=s["gb"], still=still)

    def run(self):
        self.last = None
        while not self.quit.is_set() and not self.why:
            for f in (self.watch_docker, self.watch_programs):
                try:
                    f()
                except Exception as e:  # never the end of the exam
                    self.note("error", error=repr(e)[-300:])
            self.quit.wait(LOOK)
        for n in list(self.seen):
            self.gone(n, still=True)

    @contextmanager
    def watching(self):
        t = threading.Thread(target=self.run, daemon=True)
        self.note("begin")
        t.start()
        try:
            yield self
        finally:
            self.quit.set()
            t.join(90)
            self.note("end")

    # ---- for the grading: a check that Docker's end has cut off is no result
    def hold(self):
        """Waits while Docker is being opened again."""
        while self.down and not self.why:
            self.sleep(1)
        if self.why:
            raise SystemExit(f"หยุด: {self.why}")

    def steady(self, since):
        """Whether Docker was there from `since` until now."""
        return not self.down and self.back < since and self.up()


# ---------------------------------------------------------------- for the report

def events(root):
    f = Path(root) / "computer.jsonl"
    out = []
    for x in f.read_text(encoding="utf-8").splitlines() if f.exists() else ():
        try:
            out.append(json.loads(x))
        except ValueError:  # a line cut in half when the power went
            pass
    return out


def call(name, script_):
    return f"`{name}`" + (f" ({script_})" if script_ else "")


def story(root, attempts):
    """The lines of the report. attempts: [(model, begin, end)] of all attempts, also those that did not count."""
    ev = events(root)
    if not any(e["event"] == "begin" for e in ev):
        return ["- ไม่ได้เฝ้า Docker และโปรแกรมอื่นระหว่างรอบนี้"]
    when = lambda t: time.strftime("%d %b %H:%M:%S", time.localtime(t))
    part = {"exam": "ระหว่างสอบ", "grading": "ระหว่างตรวจคะแนน"}
    names = (("opus", "Opus"), ("astra", "Astra"))

    def met(a, b):
        x = [sum(m == k and s < b and e > a for m, s, e in attempts) for k, _ in names]
        return f" คาบเกี่ยวกับการสอบ {sum(x)} ครั้ง ({', '.join(f'{n} {c}' for (_, n), c in zip(names, x))})" if any(x) else ""
    downs = [i for i, e in enumerate(ev) if e["event"] == "docker down"]
    o = [f"- Docker ดับ {len(downs)} ครั้ง"]
    for i in downs:
        e, up = ev[i], next((x for x in ev[i + 1:] if x["event"] in ("docker up", "docker down")), None)
        up = up if up and up["event"] == "docker up" else None
        o.append(f"  - {part[e['during']]} {when(e['at'])} " + (f"เปิดกลับได้ {when(up['at'])}" if up else "ตัวคุมสอบหยุดเพื่อถามผู้ใช้") + met(e["at"], up["at"] if up else e["at"] + 1))
    ran = []
    for e in ev:
        if e["event"] == "program":
            ran.append(e | {"until": None})
        elif e["event"] == "program gone":
            old = next((x for x in ran if x["until"] is None and (x["name"], x["since"]) == (e["name"], e["since"])), None)
            (old.update if old else lambda y: ran.append(y))(e)
    o.append(f"- โปรแกรมหนักอื่นที่รันแทรก {len(ran)} ครั้ง (นับเมื่อใช้ซีพียูตั้งแต่ {CORES:g} คอร์ หรือจองหน่วยความจำตั้งแต่ {MEMORY:g} GB ติดกันราวครึ่งนาที)")
    for e in ran:
        o.append(f"  - {part[e['during']]} {when(e['since'])} ถึง {when(e['until']) if e['until'] else 'ไม่ทราบ'} {call(e['name'], e['script'])} สูงสุด {e['cores']:g} คอร์ {e['gb']:g} GB" + (met(e["since"], e["until"] or e["since"] + 1)))
    for e in ev:
        if e["event"] in ("waited", "began anyway"):
            o.append(f"- รอโปรแกรมหนักอื่นก่อน{'เริ่มสอบ' if e['during'] == 'exam' else 'ตรวจคะแนน'} {e['seconds'] / 60:.1f} นาที ถึง {when(e['at'])}: {', '.join(call(n, x[2]) for n, x in e['programs'].items())}" + (f" ครบเวลาแล้วยังมี {', '.join(call(n, e['programs'][n][2]) for n in e['now'])} รันอยู่ จึงเริ่มสอบตามการแก้ไขครั้งที่ 8" if e["event"] == "began anyway" else ""))
    return o


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a, t = programs(), time.time()
    time.sleep(10)
    b, s = programs(), time.time() - t
    print("heavy:", {n: (*x[:2], script(x[2])) for n, x in heavy(a, b, s).items()} or "nothing")
