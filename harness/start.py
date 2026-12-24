"""Starts the exam, the grading or the disk watcher apart from the Claude app: an update or the end of the app closes everything that was started from inside it (this is how Docker went down on 24 Dec 2026).
Explorer opens a shortcut, so the program belongs to the user's desktop. It has no window; what it says goes to a log.

  python -X utf8 start.py run | score | watch        the real ones
  python -X utf8 start.py inner <job file>           used by the shortcut itself
"""
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent.resolve()
ROOT = HERE.parent / "exam_start"
WHAT = {"run": [str(HERE / "exam_run.py"), "run", "the-user-ordered-it"], "score": [str(HERE / "exam_run.py"), "score"], "watch": [str(HERE.parent / "exam_watch.py")]}
NO_WINDOW = 0x08000000


def members(job=None):
    """The process ids in a Windows job, by default in the one that this program is in (for a program of the Claude app: everything the app has started)."""
    size = 4096
    while True:
        b = ctypes.create_string_buffer(8 + 8 * size)
        if ctypes.windll.kernel32.QueryInformationJobObject(ctypes.c_void_p(job), 3, b, len(b), None):
            return {ctypes.c_uint64.from_buffer(b, 8 + 8 * i).value for i in range(ctypes.c_uint32.from_buffer(b, 4).value)}
        if size > 1 << 18 or ctypes.windll.kernel32.GetLastError() not in (0, 234):  # 234: more than fits
            return set()
        size *= 4


def above(pid):
    """The names of the programs that started this one, nearest first."""
    import computer
    now, out = computer.programs(), []
    while pid in now and now[pid][1] in now and now[now[pid][1]][2] <= now[pid][2] and len(out) < 30:
        pid = now[pid][1]
        out.append(now[pid][0].lower())
    return out


def apart(pid):
    """Whether this program goes on when the Claude app is closed: not in the app's job and not started by it."""
    return pid not in members() and "claude.exe" not in above(pid)


def launch(name, args, folder, env=None, wait=30):
    """Opens python.exe with these arguments through Explorer. Returns its process id when it runs."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    job, pid, link = folder / f"{name}.json", folder / f"{name}.pid", folder / f"{name}.lnk"
    pid.unlink(missing_ok=True)
    job.write_text(json.dumps({"args": args, "log": str(folder / f"{name}.log"), "pid": str(pid), "env": env or {}}), encoding="utf-8")
    q = lambda x: "'" + str(x).replace("'", "''") + "'"
    ps = (f"$l=(New-Object -ComObject WScript.Shell).CreateShortcut({q(link)}); $l.TargetPath={q(Path(sys.executable).with_name('pythonw.exe'))}; "
          f"$l.Arguments={q(f'-B -X utf8 "{HERE / "start.py"}" inner "{job}"')}; $l.WorkingDirectory={q(folder)}; $l.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True, timeout=60)
    subprocess.run(["explorer.exe", str(link)], timeout=60)  # its own exit code says nothing
    end = time.time() + wait
    while time.time() < end:
        if pid.exists() and (x := pid.read_text(encoding="utf-8").strip()):
            return int(x)
        time.sleep(0.2)
    raise RuntimeError(f"{name} did not start")


def inner(file):
    j = json.loads(Path(file).read_text(encoding="utf-8"))
    with open(j["log"], "ab", buffering=0) as log:
        log.write(f"begin {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode())
        p = subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), "-B", "-X", "utf8", *j["args"]], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env={**os.environ, **j["env"]}, creationflags=NO_WINDOW)
        t = Path(j["pid"] + ".tmp")
        t.write_text(str(p.pid), encoding="utf-8")
        t.replace(j["pid"])
        log.write(f"exit {p.wait()} {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode())


if __name__ == "__main__":
    if sys.argv[1:2] == ["inner"]:
        inner(sys.argv[2])
    elif len(sys.argv) == 2 and sys.argv[1] in WHAT:
        sys.stdout.reconfigure(encoding="utf-8")
        p = launch(sys.argv[1], WHAT[sys.argv[1]], ROOT)
        ok = apart(p)
        print(f"{sys.argv[1]}: process {p}, " + ("apart from the Claude app" if ok else "NOT APART from the Claude app") + f", log in {ROOT / (sys.argv[1] + '.log')}")
        sys.exit(not ok)
    else:
        sys.exit(__doc__)
