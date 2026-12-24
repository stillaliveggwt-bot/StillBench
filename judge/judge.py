"""RULES.md, rule 10: two judges that do not sit the exam say whether every listed test can be worked out from the issue and the old repository.
This file prepares what they see, calls them, reads their programs' own logs, and decides by code. It never sees or stores anything of Opus or Astra."""
import ast
import heapq
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent.resolve()
ROOT = HERE.parent
PILOT = ROOT.parent / "pilot"
sys.path.insert(0, str(ROOT))
import build_tasks as b  # noqa: E402
import count_pool as cp  # noqa: E402

DOCKER = b.DOCKER
CLAUDE, AGY, SERVER = PILOT / "bin/claude.exe", ROOT / "bin/agy.exe", PILOT / "harness/run_server.py"
MODELS = {"sonnet": "claude-sonnet-5-6", "neon": "gemini-4-neon-high"}
VERSIONS = {"sonnet": "2.1.337 (Claude Code)", "neon": "1.6.3"}
MINUTES, COMMANDS, EACH, RETRIES = 10, 40, 120, 2
IMAGE = "pilot-base:3.13"
PROMPT, SYSTEM = (HERE / "prompt.txt").read_text(encoding="utf-8"), (HERE / "system.txt").read_text(encoding="utf-8")
LEFT = ("list_resources", "read_resource", "manage_task")  # built into Antigravity, cannot be switched off
EMPTY = (r"MCP server box does not have any resources", r"No background tasks are currently running\.")
BLOCKED = re.compile(r"(?i)suspend|abus|violat|terms of service|prohibited|unusual (activity|traffic)|account.{0,40}(disabled|restricted|blocked)|not eligible|PERMISSION_DENIED|verify your account")
QUOTA = re.compile(r"(?i)quota|RESOURCE_EXHAUSTED|rate.?limit|\b429\b|usage limit|hit your .*limit")
FLOOR = 0.03  # Neon: no new call when less than this part of a limit is left


class Halt(Exception):
    """Everything stops and the user is asked."""


class Slots:
    """At most n at once; the one that comes first in the locked order goes first."""
    def __init__(self, n):
        self.free, self.line, self.c, self.k = n, [], threading.Condition(), 0

    def take(self, order):
        with self.c:
            self.k += 1
            me = (order, self.k)
            heapq.heappush(self.line, me)
            self.c.wait_for(lambda: self.free and self.line[0] == me)
            heapq.heappop(self.line)
            self.free -= 1
            self.c.notify_all()

    def give(self):
        with self.c:
            self.free += 1
            self.c.notify_all()


def write(path, data):
    t = Path(f"{path}.tmp")
    t.write_bytes(data if isinstance(data, bytes) else (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1)).encode("utf-8"))
    t.replace(path)


# ---------------------------------------------------------------- what a judge gets

def functions(source):
    """{Class::name of every test function: its code without comments and layout, decorators included}"""
    out = {}

    def visit(node, before):
        for x in ast.iter_child_nodes(node):
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if x.name.startswith("test"):
                    out[before + x.name] = out.get(before + x.name, "") + ast.dump(x)
            elif isinstance(x, ast.ClassDef):
                visit(x, before + x.name + "::")
            else:
                visit(x, before)
    try:
        visit(ast.parse(source), "")
    except (SyntaxError, ValueError):
        return {}
    return out


def listed_tests(d, base, merge):
    """Every test function that the PR added or changed, as path::Class::name, in the order of the files."""
    out = []
    rows = iter([x for x in b.text(b.git(d, "diff", "--name-status", "-z", "-M", base, merge)).split("\0") if x])
    for status in rows:
        old = new = next(rows)
        if status[0] in "RC":
            new = next(rows)
        if status[0] == "D" or not new.endswith(".py") or not cp.TEST.search(new):
            continue
        show = lambda commit, f: b.text(b.git(d, "show", f"{commit}:{f}"))
        before = functions(show(base, old)) if status[0] != "A" else {}
        out += [f"{new}::{k}" for k, v in functions(show(merge, new)).items() if before.get(k) != v]
    return out


def judged(target, tests):
    """Whether a target test, as the checker names it, is one of the listed functions: same file and same function name."""
    t = re.sub(r"\[.*$", "", target, flags=re.S)
    cwd, rest = t.split("::", 1) if not t.split("::", 1)[0].endswith(".py") else ("", t)
    parts = rest.split("::")
    return (f"{cwd}/{parts[0]}" if cwd else parts[0], parts[-1]) in {(x.split("::")[0], x.split("::")[-1]) for x in tests}


def prepare(d, base, merge, title, body):
    changed = [x for x in b.text(b.git(d, "diff", "--name-only", "-z", "--no-renames", base, merge)).split("\0") if x]
    part = lambda files: b.git(d, "--literal-pathspecs", "diff", "--no-renames", base, merge, "--", *files) if files else b""
    return {"title": title, "body": body or "", "tests": listed_tests(d, base, merge), "tests_diff": part([f for f in changed if cp.TEST.search(f)]),
            "fix_diff": part([f for f in changed if not cp.TEST.search(f)]), "repo_tar": b.git(d, "archive", "--format=tar", base, timeout=900)}


def the_prompt(item):
    values = {"title": item["title"], "body": item["body"].replace("\r\n", "\n"), "tests": "\n".join(item["tests"])}
    return re.sub(r"\{(title|body|tests)\}", lambda m: values[m[1]], PROMPT)


# ---------------------------------------------------------------- reading the answer

def last_json(text):
    """The last JSON object in the reply that has a list under `tests`."""
    found, at, dec = None, 0, json.JSONDecoder(strict=False)
    while (at := text.find("{", at)) >= 0:
        try:
            x, end = dec.raw_decode(text, at)
        except ValueError:
            at += 1
            continue
        if isinstance(x, dict) and isinstance(x.get("tests"), list):
            found = x
        at = end
    return found


def ruling(reply, tests):
    """(pass | fail | unusable, why, the rows). Passes only if every listed test has an answer and every answer is derivable yes, contradicts no."""
    x = last_json(reply or "")
    if not x:
        return "unusable", "no JSON at the end", []
    rows = [r for r in x["tests"] if isinstance(r, dict)]
    word = lambda r, k: str(r.get(k, "")).strip().lower()
    if any(word(r, "derivable") == "no" or word(r, "contradicts") == "yes" for r in rows):
        return "fail", "; ".join(f"{r.get('test')}: " + ", ".join(w for w, bad in (("not derivable", word(r, "derivable") == "no"), ("contradicts the issue", word(r, "contradicts") == "yes")) if bad)
                                for r in rows if word(r, "derivable") == "no" or word(r, "contradicts") == "yes")[:1500], rows
    good = {str(r.get("test", "")).strip().strip("`") for r in rows if word(r, "derivable") == "yes" and word(r, "contradicts") == "no"}
    lost = [t for t in tests if t not in good]
    return ("unusable", f"{len(lost)} listed tests without a clear answer: {lost[:3]}", rows) if lost else ("pass", "", rows)


def neon_tools(rows):
    """From Antigravity's own transcript: every tool call that was not `run`, with its result. gave: empty | error | DATA | OTHER-WORKED | OTHER-ERROR"""
    out, i = [], 0
    while i < len(rows):
        calls = rows[i].get("tool_calls") or []
        i += 1
        got = []
        while i < len(rows) and rows[i].get("type") != "PLANNER_RESPONSE":
            if rows[i].get("source") != "USER_EXPLICIT":
                got.append(rows[i])
            i += 1
        clear = len(got) == len(calls)
        for n, c in enumerate(calls):
            if c["name"] == "mcp_box_run" or c["name"] == "call_mcp_tool" and (c.get("args") or {}).get("ToolName") == "run":
                continue
            r = got[n] if clear else {}
            body = re.sub(r"^(Created|Completed) At: .*\n?", "", str(r.get("content", "")), flags=re.M).strip()
            failed = r.get("status") == "ERROR"
            if c["name"] in LEFT:
                gave = "error" if failed else "empty" if clear and any(re.fullmatch(p, body) for p in EMPTY) else "DATA"
            else:
                gave = "OTHER-ERROR" if failed else "OTHER-WORKED"
            out.append({"tool": c["name"], "args": c.get("args"), "gave": gave, "status": r.get("status"), "result": body[:4000] if clear else "results and calls do not match"})
    return out


# ---------------------------------------------------------------- calling

NEON_LOCK, NEON_SEEN = threading.Lock(), {}


def neon_env():
    return {**{k: v for k, v in os.environ.items() if not k.upper().startswith(("GEMINI", "GOOGLE", "AGY_", "MCP_"))}, "AGY_CLI_DISABLE_AUTO_UPDATE": "1"}


def neon_quota(fresh=False):
    """{'weekly': (part left, reset time), '5h': ...} as Antigravity says; no model is called."""
    with NEON_LOCK:
        if fresh or time.time() - NEON_SEEN.get("at", 0) > 45:
            for i in range(4):
                p = subprocess.run([str(AGY), "usage", "--json"], capture_output=True, stdin=subprocess.DEVNULL, timeout=90, env=neon_env())
                try:
                    groups = json.loads(p.stdout)["command"]["data"]["groups"]
                    break
                except (ValueError, KeyError, TypeError):
                    if BLOCKED.search(b.text(p.stdout + p.stderr)):
                        raise Halt("Antigravity: " + b.text(p.stdout + p.stderr)[-500:])
                    if i == 3:
                        raise RuntimeError("agy usage gave no answer: " + b.text(p.stderr)[-300:])
                    time.sleep(5 * (i + 1))
            g = next(g for g in groups if g["name"] == "Gemini Models")
            NEON_SEEN.update(at=time.time(), left={x["window"]: (x["remaining_fraction"], x.get("reset_time")) for x in g["buckets"]})
        return dict(NEON_SEEN["left"])


def check_programs():
    """The pinned versions, no other tool server, no paid credits."""
    for which, exe in (("sonnet", CLAUDE), ("neon", AGY)):
        got = b.text(subprocess.run([str(exe), "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, env=neon_env()).stdout).strip()
        if got != VERSIONS[which]:
            raise Halt(f"{exe.name} is {got}, not {VERSIONS[which]}")
    servers = b.text(subprocess.run([str(AGY), "mcp", "list"], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, env=neon_env()).stdout)
    if "No MCP servers configured" not in servers:
        raise Halt("Antigravity has another MCP server: " + servers[:300])


def command(which, out, box, deadline):
    server = [sys.executable.replace("\\", "/"), "-I", SERVER.as_posix(), DOCKER, box, out.as_posix(), str(deadline), str(COMMANDS), str(EACH)]
    if which == "sonnet":
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "OPENAI", "CODEX", "MCP_"))}
        env.update(CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK="1", CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_UPDATES="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
                   CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_ATTACHMENTS="1", ENABLE_CLAUDEAI_MCP_SERVERS="false", MCP_CONNECTION_NONBLOCKING="0", CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS="0",
                   MCP_TOOL_TIMEOUT="3600000", CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT="3600000", MAX_MCP_OUTPUT_TOKENS="60000", ENABLE_TOOL_SEARCH="false")
        write(out / "mcp.json", {"mcpServers": {"box": {"command": server[0], "args": server[1:]}}})
        write(out / "system.txt", SYSTEM)
        return [CLAUDE, "-p", "--model", MODELS[which], "--effort", "high", "--tools", "", "--strict-mcp-config", "--mcp-config", out / "mcp.json", "--allowedTools", "mcp__box__run", "--setting-sources", "",
                "--disable-slash-commands", "--no-session-persistence", "--system-prompt-file", out / "system.txt", "--output-format", "stream-json", "--verbose"], env
    a = out / "cwd/.agents"
    (a / "agents").mkdir(parents=True)
    write(a / "mcp_config.json", {"mcpServers": {"box": {"command": server[0], "args": server[1:], "enabledTools": ["run"], "tools": {"run": {"eager": True}}, "timeoutSeconds": 600}}})
    write(a / "agents/judge.md", f"---\nname: judge\ndescription: Checks a benchmark task with one tool.\nexcludeDefaultComponents: true\ntools: []\n---\n{SYSTEM}\n")
    write(out / "settings.json", {"useG1Credits": False, "trustedWorkspaces": [str(out / "cwd")],
                                  "permissions": {"allow": ["mcp(box/run)"], "deny": ["command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]}})
    return [AGY, "--no-server", "--sandbox", "--disable-slash-commands", "--settings", out / "settings.json", "--agent", "judge", "--model", MODELS[which], "--output-format", "stream-json",
            "--print-timeout", f"{MINUTES * 60 + 20}s"], neon_env()


def box_for(item, name):
    """Files only: the old repository and the two differences. Nothing installed, no network."""
    b.sh([DOCKER, "run", "-d", "--rm", "--name", name, "--network", "none", "--cpus", "1", "--memory", "2g", "--pids-limit", "512", IMAGE, "sleep", str(MINUTES * 60 + 300)], timeout=300)
    b.sh([DOCKER, "cp", "-", f"{name}:/work"], input=item["repo_tar"], timeout=600)
    t = io.BytesIO()
    with tarfile.open(fileobj=t, mode="w") as tar:
        top = tarfile.TarInfo("judge")
        top.type, top.mode = tarfile.DIRTYPE, 0o755
        tar.addfile(top)
        for f in ("tests", "fix"):
            i = tarfile.TarInfo(f"judge/{f}.diff")
            i.size, i.mode = len(item[f + "_diff"]), 0o644
            tar.addfile(i, io.BytesIO(item[f + "_diff"]))
    b.sh([DOCKER, "cp", "-", f"{name}:/"], input=t.getvalue(), timeout=600)


def once(which, item, out, ident):
    """One call. Returns a row with `state`: ruled | quota | system"""
    out.mkdir(parents=True)
    prompt = the_prompt(item)
    write(out / "prompt.txt", prompt)
    box, r = "judge-" + re.sub(r"[^a-z0-9-]", "-", f"{which}-{ident}".lower())[:80] + f"-{out.name.rsplit('-', 1)[1]}-{int(time.time()) % 100000}", {"model": MODELS[which], "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    box_for(item, box)
    start = time.time()
    (out / "cwd").mkdir(exist_ok=True)
    cmd, env = command(which, out, box, start + MINUTES * 60)
    limit = None
    try:
        with open(out / "prompt.txt", "rb") as i, open(out / "raw.jsonl", "wb") as o, open(out / "stderr.txt", "wb") as e:
            p = subprocess.Popen([str(c) for c in cmd], stdin=i, stdout=o, stderr=e, cwd=out / "cwd", env=env)
            while p.poll() is None:
                if (out / "limit.json").exists() or time.time() > start + MINUTES * 60 + 5:
                    limit = json.loads((out / "limit.json").read_text(encoding="utf-8"))["why"] if (out / "limit.json").exists() else "time"
                    time.sleep(1)
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
                    p.wait()
                    break
                time.sleep(0.5)
    finally:
        subprocess.run([DOCKER, "kill", box], capture_output=True, timeout=120)  # --rm takes it away
    lines = [x for x in (out / "raw.jsonl").read_text(encoding="utf-8", errors="replace").splitlines() if x.startswith("{")]
    es = []
    for x in lines:
        try:
            es.append(json.loads(x))
        except ValueError:
            pass
    err = (out / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    log = out / "commands.jsonl"
    r.update(seconds=round(time.time() - start, 1), limit=limit, commands=len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0, exit=p.returncode)
    (read_sonnet if which == "sonnet" else read_neon)(r, es, err, out)
    if r["state"] == "ruled":
        r["verdict"], r["why"], r["rows"] = ("unusable", f"limit: {limit}", []) if limit else ("unusable", "refused", []) if r.get("refused") else ruling(r.pop("reply"), item["tests"])
        if any(t["gave"] == "DATA" for t in r.get("other_tools", [])):
            r["verdict"], r["why"] = "tool gave data", "a built-in tool returned real data"
    r.pop("reply", None)
    write(out / "result.json", r)
    if any(t["gave"] == "OTHER-WORKED" for t in r.get("other_tools", [])):
        raise Halt(f"a tool other than run and the three known ones worked: {out}")
    return r


def read_sonnet(r, es, err, out):
    last = next((e for e in reversed(es) if e.get("type") == "result"), None)
    u, by = (last or {}).get("usage") or {}, (last or {}).get("modelUsage") or {}
    r["models"] = sorted({e["message"]["model"] for e in es if e.get("type") == "assistant" and e.get("message", {}).get("model") not in (None, "<synthetic>")} | {m for m, x in by.items() if x.get("outputTokens")})
    r["tokens"] = {"input": u.get("input_tokens", 0), "cache_read": u.get("cache_read_input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0), "output": u.get("output_tokens", 0)}
    first = next((e for e in es if e.get("subtype") == "init"), {})
    r["tools"], r["version"] = first.get("tools"), first.get("claude_code_version")
    windows = [(e.get("rate_limit_info") or {}) for e in es if e.get("type") == "rate_limit_event"]
    r["plan_used"] = next(({k: v.get("utilization") for k, v in w["unifiedWindows"].items()} for w in reversed(windows) if w.get("unifiedWindows")), None)
    text = str((last or {}).get("result"))
    if any(w.get("status") == "rejected" for w in windows) or last and last.get("is_error") and QUOTA.search(text):
        r.update(state="quota", reset=max((w.get("resetsAt") or 0 for w in windows if w.get("status") == "rejected"), default=0) or None)
    elif any(w.get("isUsingOverage") for w in windows):
        raise Halt("Claude Code says it is using paid extra usage")
    elif r["limit"]:
        r["state"] = "ruled"
    elif any((e.get("message") or {}).get("stop_reason") == "refusal" for e in es) or "refusal" in str((last or {}).get("subtype")):
        r.update(state="ruled", refused=True)
    elif not last or last.get("is_error") or last.get("subtype") != "success" or any(not m.startswith(MODELS["sonnet"]) for m in r["models"]) or r["tools"] != ["mcp__box__run"]:
        r.update(state="system", error=(text + " " + err)[-600:])
    else:
        r.update(state="ruled", reply=text)


def read_neon(r, es, err, out):
    cid = next((e.get("conversation_id") for e in es if e.get("conversation_id")), None)
    t = Path.home() / ".gemini/antigravity-cli/brain" / str(cid) / ".system_generated/logs/transcript_full.jsonl"
    rows = [json.loads(x) for x in t.read_text(encoding="utf-8").splitlines()] if t.exists() else []
    if rows:
        shutil.copy(t, out / "transcript.jsonl")
    last = next((e["result"] for e in reversed(es) if e.get("event") == "result"), {})
    said = [x for x in rows if x.get("type") == "PLANNER_RESPONSE"]
    r["models"], r["other_tools"] = sorted({x["model"] for x in said if x.get("model")}), neon_tools(rows)
    r["tokens"] = last.get("usage") or {k: sum(x.get(k, 0) for x in said) for k in ("input_tokens", "cache_read_tokens", "output_tokens")}
    trouble = f"{last.get('error') or ''} {err}"
    if BLOCKED.search(trouble):
        write(out / "result.json", {**r, "state": "blocked", "error": trouble[-1500:]})
        raise Halt("Antigravity says: " + trouble.strip()[-500:])
    if r["limit"]:
        r["state"] = "ruled"
    elif last.get("status") == "SUCCESS" and str(last.get("response") or "").strip():
        r.update(state="ruled", reply=last["response"])
        if r["models"] != [MODELS["neon"]]:
            r.update(state="system", error=f"answered by {r['models']}")
    elif QUOTA.search(trouble):
        r.update(state="quota", error=trouble[-600:])
    else:
        r.update(state="system", error=f"{last.get('status')} {trouble}"[-600:])


# ---------------------------------------------------------------- one ruling

class Judges:
    def __init__(self, folder, say, stop=lambda: False, at_once=(6, 4)):
        self.folder, self.say, self.stop = Path("\\\\?\\" + str(Path(folder).resolve())), say, stop
        self.slots = {"sonnet": Slots(at_once[0]), "neon": Slots(at_once[1])}
        self.log, self.lock = self.folder.parent / f"{self.folder.name}_log.jsonl", threading.Lock()
        self.wait_until, self.data = {"sonnet": 0, "neon": 0}, 0
        self.done, self.neon_waits = {}, None  # neon_waits(until): told when Neon's 5-hour limit is used up
        if self.log.exists():
            for r in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()):
                self.done[r["id"], r["judge"]] = r
                self.data += r["verdict"] == "tool gave data"

    def pause(self, which, until, why):
        self.wait_until[which] = max(self.wait_until[which], until)
        self.say(f"PAUSE {which} until {time.strftime('%H:%M', time.localtime(until))}: {why}")

    def ready(self, which, stop):
        """Waits for the plan's quota. Only the plan's own quota is used."""
        while True:
            while time.time() < self.wait_until[which]:
                if stop():
                    return False
                time.sleep(5)
            if which == "sonnet":
                return True
            left = neon_quota()
            if left["weekly"][0] < FLOOR:
                raise Halt(f"Neon's weekly quota is used up ({left['weekly'][0]:.1%} left)")
            if left["5h"][0] >= FLOOR:
                return True
            until = max(datetime.fromisoformat(left["5h"][1].replace("Z", "+00:00")).timestamp(), time.time()) + 60
            if self.neon_waits:
                self.neon_waits(until)
            if until > self.wait_until["neon"]:
                self.pause("neon", until, "5-hour quota used up")

    def ask(self, which, ident, item, order=0, stop=None):
        """One ruling per judge and bug: pass, fail, unusable or `tool gave data`. None if the work was stopped first. Raises RuntimeError when our own system failed three times."""
        if (ident, which) in self.done:
            return self.done[ident, which]
        if not item["tests"]:
            return self.keep({"id": ident, "judge": which, "call": 0, "listed": [], "verdict": "no listed test", "why": "the PR adds or changes no test function"})
        base, failures, stop = self.folder / ident / which, 0, stop or self.stop
        while True:
            self.slots[which].take(order)
            try:
                if stop() or not self.ready(which, stop) or stop():
                    return None
                n = 1 + max((int(x.name) for x in base.glob("*") if x.name.isdigit()), default=0)
                here = b.WORK / "j" / f"{which}-{b.hashlib.sha256(ident.encode()).hexdigest()[:10]}-{n}"  # the programs cannot work in the long path of the final place
                shutil.rmtree(here, ignore_errors=True)
                try:
                    try:
                        r = once(which, item, here, ident)
                    finally:
                        if here.exists():
                            shutil.copytree(here, base / str(n))
                            shutil.rmtree(here, ignore_errors=True)
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                    r = {"state": "system", "error": f"{type(e).__name__}: {e}"[-600:]}
            finally:
                self.slots[which].give()
            if r["state"] == "ruled":
                break
            if r["state"] == "quota":
                if which == "neon":
                    left = neon_quota(fresh=True)
                    if min(left["weekly"][0], left["5h"][0]) > 2 * FLOOR:  # the service is busy, the plan is not used up
                        self.pause("neon", time.time() + 120, "too many requests at once: " + str(r.get("error"))[-200:])
                else:
                    if (r.get("reset") or 0) - time.time() > 6 * 3600:
                        raise Halt("Claude's weekly quota is used up")
                    self.pause("sonnet", (r.get("reset") or time.time() + 1800) + 60, "Claude plan quota")
                continue
            failures += 1
            self.say(f"SYSTEM FAILURE {failures} {which} {ident}: {str(r.get('error'))[-300:]}")
            if failures > RETRIES:
                raise RuntimeError(f"{which} failed {failures} times on {ident}: {r.get('error')}")
            time.sleep(10 * failures)
        r = self.keep({"id": ident, "judge": which, "call": n, "listed": item["tests"], **r})
        self.say(f"{which} {ident}: {r['verdict']} {r['seconds']:.0f}s {r['commands']} commands {json.dumps(r['tokens'])}" + (f" OTHER TOOLS {[(t['tool'], t['gave']) for t in r['other_tools']]}" if r.get("other_tools") else ""))
        if self.data >= 3:
            raise Halt("a built-in tool of Antigravity has returned real data three times")
        return r

    def keep(self, r):
        with self.lock:
            with self.log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            self.done[r["id"], r["judge"]] = r
            self.data += r["verdict"] == "tool gave data"
        return r
