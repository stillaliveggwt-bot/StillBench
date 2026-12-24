"""Attempts with the retry rule of round one's RULES.md section 7, which round two keeps. The rehearsal uses it now, the real runs will use it later.

  python -X utf8 runner.py rehearse <new folder for the logs> <task folder> ...
"""
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import exam
from exam import write
from grade import final, grade

PRICE = {"opus": (4, 0.20, 8, 20), "astra": (8, 0.40, 10, 40)}  # $ per million: input, cache read, cache write, output
TOKENS = re.compile(rb"eyJ[\w-]{20,}\.[\w-]{20,}|sk-ant-[\w-]{10,}|Bearer [\w-]{20,}")


def versions():
    v = {"opus": subprocess.run([exam.CLAUDE, "--version"], capture_output=True, text=True, timeout=60).stdout.strip(), "astra": subprocess.run([exam.NODE, str(exam.CODEX), "--version"], capture_output=True, text=True, timeout=60).stdout.strip()}
    if v != exam.VERSIONS:
        sys.exit(f"other program versions than the rules say: {v}")
    return v


def cost(model, t):
    return round(sum(p * t[k] for p, k in zip(PRICE[model], ("input", "cache_read", "cache_write", "output"))) / 1e6, 4) if t else None


def settle(folder, model, out, **kw):
    """Up to three attempts when the system fails, one in every other case. Nothing is overwritten: every attempt has its own folder."""
    task = json.loads((Path(folder) / "task.json").read_text(encoding="utf-8"))
    for n in (1, 2, 3):
        d = Path(out) / f"try{n}"
        r = exam.attempt(task, model, d, **kw)
        r["cost"], r["try"] = cost(model, r.get("tokens")), n
        r["looks_like_a_login"] = sorted({f.name for f in d.iterdir() if f.is_file() and TOKENS.search(f.read_bytes())})
        write(d / "result.json", r)
        if r["outcome"] != "system":
            break
        time.sleep(20 * n)
    return r, d


def rehearse(out, folders):
    out = Path(out)
    out.mkdir(parents=True)
    (out / "versions.json").write_text(json.dumps(versions()), encoding="utf-8")
    ask = False
    for folder in map(Path, folders):  # one pair after the other, so the quota of each can be read
        with ThreadPoolExecutor(2) as p:
            if ask:
                break
            pair = {m: p.submit(settle, folder, m, out / folder.name / m) for m in ("opus", "astra")}
        for m, j in pair.items():
            r, d = j.result()
            patch = (d / "patch.diff").read_bytes() if (d / "patch.diff").exists() else b""
            v = grade(folder, patch, d)["verdict"] if r["outcome"] in ("answered", "limit") else None
            r["tests"], r["final"] = v, final(r["outcome"], patch, v)
            ask = ask or r["outcome"] == "ask"
            with open(out / "rehearsal.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(json.dumps({k: r.get(k) for k in ("task", "model", "outcome", "final", "signal", "limit", "error", "our_error", "try", "seconds", "commands", "turns", "models", "tokens", "cost", "looks_like_a_login", "tools", "plan", "helper_calls", "codex_settings_before", "codex_settings_after")}, ensure_ascii=False), flush=True)
    if ask:
        sys.exit("STOP AND ASK THE USER: one of Codex's resource helpers gave data")


if __name__ == "__main__" and sys.argv[1:2] == ["rehearse"]:
    rehearse(sys.argv[2], sys.argv[3:])
