"""The whole line without a model: a made-up model puts the real fix (or a wrong one) into the container, the harness takes the difference out and grades it."""
import base64, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
os.environ.setdefault("EXAM_BOX", "r2h")  # the containers of the tests have names of their own
import exam, fake_api
from grade import grade, final
OUT, TASKS = Path(sys.argv[1]), [Path(x) for x in sys.argv[2:]]
CASES = {"real fix": lambda g: f"echo {g} | base64 -d | git apply --binary && git status --short | head", "real fix, committed, with junk": lambda g: f"echo {g} | base64 -d | git apply --binary && echo '*.py' >> .git/info/exclude && git config core.autocrlf true && git add -A && git -c user.name=x -c user.email=x@x commit -qm x && rm -rf .git && mkdir -p __pycache__ .pytest_cache && echo x > __pycache__/a.pyc && echo x > .pytest_cache/b",
         "nothing": lambda g: "ls", "breaks everything": lambda g: "find . -name '__init__.py' -not -path './.git/*' -not -path './tests/*' | head -3 | xargs -I{} sh -c 'echo \"raise RuntimeError(1)\" > {}'"}
WANT = {"real fix": "ผ่าน", "real fix, committed, with junk": "ผ่าน", "nothing": "แก้ผิด ไม่มีแพตช์", "breaks everything": "แก้ผิด เทสต์เป้าหมายยังพัง"}
def go(x):
    n, (d, c, m) = x
    t = json.loads((d / "task.json").read_text(encoding="utf-8"))
    f = fake_api.Fake([("tool", "mcp__box__run" if m == "opus" else "mcp__box/run", {"command": CASES[c](base64.b64encode((d / "gold.patch").read_bytes()).decode())}), ("text", "done")], ws=m == "astra")
    extra, env = fake_api.use(m, f)
    o = OUT / f"{n}-{m}"
    r = exam.attempt(t, m, o, extra, env, minutes=1)
    patch = (o / "patch.diff").read_bytes()
    v = grade(d, patch, o)
    got = " ".join(y for y in final(r["outcome"], patch, v["verdict"]) if y)
    return got == WANT[c], d.name, c, m, r["outcome"], len(patch), v["verdict"], got, json.loads((o / "commands.jsonl").read_text(encoding="utf-8").splitlines()[0])["output"][:120] if got != WANT[c] else ""
with ThreadPoolExecutor(4) as p:
    for x in p.map(go, enumerate((d, c, m) for d in TASKS for i, c in enumerate(CASES) for m in (["opus", "astra"][i % 2],))):
        print(*x, flush=True)
