"""The tests decide, nothing else. RULES.md section 7 (section 8 of round one): the model's difference goes into a container the model never saw, the project's own test files are laid over it, then the target and the keep tests run."""
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).parent.resolve()
sys.path[:0] = [str(HERE)]


from exam import DOCKER, write  # noqa: E402  (exam.py also makes build_tasks.py importable)

os.environ.setdefault("PILOT_DOCKER", DOCKER)  # build_tasks.py would otherwise look for `docker` on the PATH, where it is not


def grade(folder, patch, out):
    """folder: the task's folder. patch: bytes. out: the folder of the attempt; the raw output of the tests goes to out/runs."""
    import build_tasks as b
    t = json.loads((Path(folder) / "task.json").read_text(encoding="utf-8"))
    out = Path(out)
    label = "check-" + uuid.uuid4().hex[:8]  # never the same folder twice
    mine = b.WORK / "grade" / label
    mine.mkdir(parents=True)
    os.link(Path(folder) / "overlay.tar", mine / "overlay.tar") if Path(folder).drive == mine.drive else shutil.copy(Path(folder) / "overlay.tar", mine)
    r = b.check({"dir": mine, "work": mine / "w", "image": t["image_id"], "overlay_files": t["overlay_files"]}, label, patch, t["parts"], t["targets"], t["keep"])
    shutil.copytree(mine / "runs", out / "runs", dirs_exist_ok=True)
    short = {"verdict": r["verdict"], "patch_error": r.get("patch_error"), "container": r["container"], "again": r.get("again"),
             "parts": {k: {"seconds": p["seconds"], "finished": p["finished"], "targets_not_passing": p.get("targets_not_passing"), "keep_not_passing": p.get("keep_not_passing"), "tests": len(p["tests"])} for k, p in r["parts"].items()}}
    write(out / "tests.json", short)  # last, and whole: it says that this attempt is graded
    return short


def final(outcome, patch, verdict):
    """One result per attempt, in the order of the table in section 8."""
    if outcome == "filter":
        return "โดนตัวกรองหยุด", None
    if outcome == "system":
        return "ระบบพัง", None
    if outcome in ("ask", "quota"):
        return "ยังไม่มีผล", outcome
    if outcome == "limit":
        return "หมดเวลาหรืองบ", None
    if verdict == "pass":
        return "ผ่าน", None
    if verdict == "tests did not finish":
        return "แก้ผิด", "เทสต์ไม่จบ"
    if not patch.strip():
        return "แก้ผิด", "ไม่มีแพตช์"
    return "แก้ผิด", "เทสต์เป้าหมายยังพัง" if verdict in ("target tests still fail", "patch does not apply") else "ทำของเดิมพัง"
