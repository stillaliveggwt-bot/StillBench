"""One attempt of one model at one task. RULES.md sections 5 to 7 (and 4 to 8 of round one). Used by the rehearsal and by the real runs alike."""
import ctypes
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent.resolve()
BASE = Path(os.environ.get("EXAM_BASE") or HERE.parent).resolve()  # the folder with TASKS.json, tasks and build_tasks.py. EXAM_BASE is for the self-tests only: exam_run.py does not start with it
sys.path[:0] = [str(HERE), str(BASE)]
import classify  # noqa: E402

DOCKER = "C:/Users/USER/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe"
BOX = os.environ.get("EXAM_BOX", "r2")  # how the names of the containers begin; the self-tests use one of their own
CLAUDE = str(HERE.parent.parent / "pilot/bin/claude.exe")  # round one's copy, used in place: a copy of the version the rules name: the installed one updates itself


def short(p):
    """The same place by Windows' own short names, or as it is when there are none: some of Codex's files would lie deeper than the 259 characters that Windows allows."""
    b = ctypes.create_unicode_buffer(1024)
    return Path(b.value) if ctypes.windll.kernel32.GetShortPathNameW(str(p), b, 1024) else Path(p)


NODE, CODEX = shutil.which("node"), short(HERE.parent / "bin/codex") / "bin/codex.js"  # round two's own copy (amendment 10): the program that %APPDATA% names is another one inside the Claude app than outside of it
VERSIONS = {"opus": "2.1.337 (Claude Code)", "astra": "codex-cli 0.177.3"}
MINUTES, COMMANDS, EACH = 40, 150, 300
ASLEEP = 60
SYSTEM = "You are a software engineer fixing a bug in a Python repository. Use the `run` tool to run shell commands in the repository's container."
PROMPT = """The repository is at /work. A user reported this issue:

<issue>
{title}

{body}
</issue>

Fix the bug in the repository so that the behaviour described in the issue is correct. Do not break existing behaviour.
Hidden tests will check your fix. You may run code and the existing tests. There is no internet access.
You have at most 150 commands and 40 minutes in total. If you pass either limit, the attempt does not count as a pass.
Each command stops after 5 minutes. When the fix is done, reply with a short summary and stop."""
CODEX_OFF = (HERE / "codex_off.txt").read_text(encoding="utf-8").split()


def write(path, data):
    """Whole or not there at all, also when the power goes."""
    t = Path(f"{path}.tmp")
    with open(t, "wb") as f:
        f.write(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    patient(lambda: t.replace(path))


def patient(do):
    """Windows refuses for a moment to open a file that another thread is just replacing, and to replace one that is just being read."""
    for _ in range(200):
        try:
            return do()
        except PermissionError:
            time.sleep(0.01)
    return do()


def read(path):
    return json.loads(patient(lambda: Path(path).read_text(encoding="utf-8")))


def docker(*a, check=True, **kw):
    p = subprocess.run([DOCKER, *map(str, a)], capture_output=True, **{"timeout": 300, **kw})
    if check and p.returncode:
        raise RuntimeError(f"docker {' '.join(map(str, a))[:200]}: {p.stderr.decode('utf-8', 'replace')[-500:]}")
    return p.stdout


def command(model, folder, cwd, server, extra=(), more=None):
    """The program's command line and environment. Nothing of the user's own settings, notes or connectors is loaded."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "OPENAI", "CODEX", "MCP_"))}
    env.update(more or {})
    if model == "opus":
        env.update(CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK="1", CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_UPDATES="1",
                   CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_ATTACHMENTS="1", ENABLE_CLAUDEAI_MCP_SERVERS="false", MCP_CONNECTION_NONBLOCKING="0",
                   CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS="0", MCP_TOOL_TIMEOUT="3600000", CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT="3600000", MAX_MCP_OUTPUT_TOKENS="60000", ENABLE_TOOL_SEARCH="false")
        (folder / "mcp.json").write_text(json.dumps({"mcpServers": {"box": {"command": server[0], "args": server[1:]}}}), encoding="utf-8")
        return [CLAUDE, "-p", "--model", classify.OPUS, "--effort", "high", "--tools", "", "--strict-mcp-config", "--mcp-config", str(folder / "mcp.json"), "--allowedTools", "mcp__box__run",
                "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence", "--system-prompt-file", str(folder / "system.txt"), "--output-format", "stream-json", "--verbose", *extra], env
    env.update(NO_COLOR="1", RUST_LOG="error,tungstenite::protocol=trace,tungstenite::protocol::frame=off,codex_api::sse=trace")  # keeps the provider's raw events in stderr.txt
    q = lambda x: json.dumps(str(x).replace("\\", "/"))
    keep = {"model": classify.ASTRA, "model_reasoning_effort": "high", "approval_policy": "never", "sandbox_mode": "read-only", "web_search": "disabled", "model_provider": "openai", "service_tier": "default", "personality": "none"}
    off = ("agents.enabled", "check_for_update_on_startup", "include_environment_context", "include_permissions_instructions", "include_collaboration_mode_instructions", "include_apps_instructions",
           "skills.include_instructions", "skills.bundled.enabled", "tools.experimental_request_user_input.enabled", "tools.update_plan.enabled")
    sets = [f"{k}={q(v)}" for k, v in keep.items()] + [f"{k}=false" for k in off]
    sets += ["notify=[]", "project_doc_max_bytes=0", "tool_output_token_limit=60000", f"model_catalog_json={q(HERE / 'codex_model.json')}", f"model_instructions_file={q(folder / 'system.txt')}",
             f"mcp_servers.box.command={q(server[0])}", f"mcp_servers.box.args=[{','.join(q(x) for x in server[1:])}]", "mcp_servers.box.tool_timeout_sec=3600", "mcp_servers.box.startup_timeout_sec=30",
             'mcp_servers.box.default_tools_approval_mode="approve"', "mcp_servers.box.required=true"]
    mine = Path(env.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"  # only the names are read: the user's own servers stay off in this run
    for name in (tomllib.loads(mine.read_text(encoding="utf-8")).get("mcp_servers", {}) if mine.exists() else {}):
        sets.append(f"mcp_servers.{name}.enabled=false")
    cmd = [NODE, str(CODEX), "app-server"]
    for x in sets:
        cmd += ["-c", x]
    for f in CODEX_OFF:
        cmd += ["--disable", f]
    job = {"command": [*cmd, *extra], "cwd": str(cwd), "tier": "default", "expect": {"model": classify.ASTRA, "reasoningEffort": "high", "approvalPolicy": "never", "instructionSources": []}}
    (folder / "codex.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    return [sys.executable, "-I", str(HERE / "codex_drive.py"), str(folder / "codex.json")], env


def the_patch(image, box, folder):
    """The difference between the image's files and the container's, worked out in a container of its own, so nothing the model did to git counts."""
    with tempfile.TemporaryDirectory(dir=folder) as t:
        tar = Path(t) / "work.tar"
        with open(tar, "wb") as f:
            subprocess.run([DOCKER, "cp", f"{box}:/work", "-"], stdout=f, check=True, timeout=600)
        c = docker("create", "--name", box.replace(f"{BOX}-run-", f"{BOX}-patch-"), "--network", "none", "--user", "root", image, "sh", "-c",
                   "set -e; mkdir /tmp/new; tar -xf /tmp/work.tar -C /tmp/new; export GIT_CONFIG_SYSTEM=/dev/null GIT_CONFIG_GLOBAL=/dev/null; git init -q --bare /tmp/g; git --git-dir=/tmp/g config core.bare false; export GIT_DIR=/tmp/g; "
                   "printf '* -filter -ident -text\\n' > /tmp/g/info/attributes; printf '%s\\n' .git __pycache__ '*.pyc' .pytest_cache .mypy_cache .ruff_cache .hypothesis > /tmp/g/info/exclude; "
                   "tree() { rm -f /tmp/g/index; cd $1; find . -name .git -prune -o \\( -type f -o -type l \\) -printf '%P\\0' | grep -zEv '(^|/)(__pycache__|\\.pytest_cache|\\.mypy_cache|\\.ruff_cache|\\.hypothesis)/|\\.pyc$' "
                   "| git -c core.looseCompression=0 --work-tree=$1 update-index --add -z --stdin && git write-tree; }; "
                   "a=$(tree /work); b=$(tree /tmp/new/work); git diff --binary --full-index --no-renames $a $b").decode().strip()
        try:
            docker("cp", tar, f"{c}:/tmp/work.tar", timeout=600)
            p = subprocess.run([DOCKER, "start", "-a", c], capture_output=True, timeout=600)
            if p.returncode:
                raise RuntimeError("no patch could be made: " + p.stderr.decode("utf-8", "replace")[-800:])
            return p.stdout
        finally:
            docker("rm", "-f", c, check=False)


def settings_hash():
    f = Path.home() / ".codex/config.toml"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None


def finish(r, lines, out):
    """What is known when the model has stopped: the program's own summary, the commands, the container's state and the difference."""
    r.update(classify.summary(r["model"], lines))
    r["used"], r["reset_at"] = classify.used(r["model"], lines), classify.reset_at(r["model"], lines) if r["quota"] else None
    if r["model"] == "astra":
        r["helper_calls"] = classify.helper_calls(lines)
        r["helper_data"] = r["helper_data"] or any(c["gave"] not in ("error", "empty") for c in r["helper_calls"])
        write(out / "helper_calls.json", r["helper_calls"])
    log = out / "commands.jsonl"
    r["commands"] = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
    state = json.loads(docker("inspect", "-f", "{{json .State}}", r["container"]))
    ended = 0 if state["Running"] else datetime.fromisoformat(state["FinishedAt"][:19] + "+00:00").timestamp() + 1
    if not state["Running"] and not (r.get("recovered") and ended >= r["t0"] + r["last_event"]):
        r["box_died"] = {k: state[k] for k in ("Status", "ExitCode", "OOMKilled", "FinishedAt")}  # Docker stopped under the model: whatever it did after that counts for nothing
    write(out / "patch.diff", the_patch(r["image_id"], r["container"], out))
    r["patch_bytes"] = (out / "patch.diff").stat().st_size


class Held(Exception):
    """A plan was used up while the container was being opened: the model is not started."""


def attempt(task, model, out, extra=(), env_extra=None, minutes=MINUTES, commands=COMMANDS, each=EACH, server_file=HERE / "run_server.py", used_up=None, may_start=None):
    """Runs the model once. Everything raw is kept in the folder `out`, which must be new.
    may_start: a context that says whether the model may start; the look and the start happen inside of it (exam_run.Exam.may_start). Containers are opened and removed outside."""
    out = Path(out).resolve()  # both programs start in another folder, so a relative path would point nowhere
    if len(str(out)) > 220:  # the longest name inside is tmpxxxxxxxx/work.tar.tmp and Windows allows 259
        raise SystemExit(f"the folder for the logs has too long a path for Windows: {out}")
    out.mkdir(parents=True)
    prompt = PROMPT.format(title=task["title"], body=task["body"] or "")
    (out / "system.txt").write_text(SYSTEM, encoding="utf-8", newline="\n")
    (out / "prompt.txt").write_text(prompt, encoding="utf-8", newline="\n")
    box = f"{BOX}-run-{model}-{uuid.uuid4().hex[:12]}"
    p, cwd = None, tempfile.mkdtemp(prefix="w")  # an empty folder whose name tells nothing about the task
    r = {"task": task["id"], "model": model, "image_id": task["image_id"], "container": box, "cwd": cwd, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "t0": time.time(), "last_event": 0,
         "signal": None, "quota": False, "limit": None, "interrupted": None, "ended_well": False, "wrong_model": False, "helper_data": False}
    if model == "astra":
        r["codex_settings_before"] = settings_hash()  # the user's own file: only read, never written
    write(out / "started.json", r)  # `recover` needs it when this program is stopped from outside
    lines = []
    try:
        docker("run", "-d", "--name", box, "--network", "none", "--cpus", "2", "--memory", "4g", "--memory-swap", "4g", "--pids-limit", "4096", "--init", task["image_id"], "sleep", "infinity")
        d = json.loads(docker("inspect", box))[0]
        r["box"] = {"network": d["HostConfig"]["NetworkMode"], "mounts": d["Mounts"], "memory": d["HostConfig"]["Memory"], "cpus": d["HostConfig"]["NanoCpus"] / 1e9, "user": d["Config"]["User"]}
        assert r["box"]["network"] == "none" and not d["Mounts"], r["box"]
        q = queue.Queue()
        with (may_start() if may_start else nullcontext(True)) as free:
            r["t0"] = start = time.time()
            if not free:
                raise Held
            server = [sys.executable, "-I", str(server_file), DOCKER, box, str(out), str(start + minutes * 60), str(commands), str(each)]
            cmd, env = command(model, out, cwd, server, extra, env_extra)
            write(out / "started.json", r)
            (out / "command.json").write_text(json.dumps({"command": cmd, "set": {k: v for k, v in env.items() if os.environ.get(k) != v}}, indent=1), encoding="utf-8")
            with open(out / "stderr.txt", "wb") as err:
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=cwd, env=env)
        threading.Thread(target=lambda: (p.stdin.write(prompt.encode()), p.stdin.close()), daemon=True).start()

        def read():
            for x in p.stdout:
                q.put(x)
            q.put(None)
        threading.Thread(target=read, daemon=True).start()
        tick = time.time()
        with open(out / "events.jsonl", "ab") as f:
            while True:
                try:
                    x = q.get(timeout=0.5)
                except queue.Empty:
                    x = b""
                now, tick = time.time() - tick, time.time()
                if now > ASLEEP:  # this loop turns twice a second
                    r["interrupted"] = f"the computer slept for {now:.0f} seconds"
                    break
                if x is None:
                    break
                if x:
                    r["last_event"] = round(time.time() - start, 2)
                    f.write(json.dumps({"t": r["last_event"], "line": (line := x.decode("utf-8", "replace").rstrip("\r\n"))}, ensure_ascii=False).encode() + b"\n")
                    f.flush()
                    lines.append(line)
                    look(r, line)
                if not r["limit"] and (out / "limit.json").exists():
                    r["limit"] = json.loads((out / "limit.json").read_text(encoding="utf-8"))["why"]
                if not r["limit"] and time.time() - start > minutes * 60:
                    r["limit"] = "time"
                if r["signal"] or r["limit"] or r["quota"] or r["helper_data"]:
                    break
        r["seconds"] = round(time.time() - start, 1)
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        r["exit"] = p.wait(30)
        if r["quota"] and used_up:  # at once, before the difference is saved
            used_up({**r, "reset_at": classify.reset_at(model, lines)})
        finish(r, lines, out)
    except Held:
        r["held"], r["seconds"] = True, 0.0
    except Exception as e:
        r["our_error"], r["ended_well"] = f"{type(e).__name__}: {e}"[-1500:], False
    finally:
        if p and p.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        docker("rm", "-f", box, check=False)
        shutil.rmtree(cwd, ignore_errors=True)
    if model == "astra":
        r["codex_settings_after"] = settings_hash()
    r["outcome"] = classify.before_grading(r)
    write(out / "result.json", r)
    return r


def look(r, line):
    r["signal"] = r["signal"] or classify.signal(r["model"], line)
    r["quota"] = r["quota"] or classify.quota(r["model"], line)
    r["helper_data"] = r["helper_data"] or classify.helper_result(line) == "DATA"


def recover(out):
    """An attempt without a result: this program or the computer was stopped from outside. What the model had already ended stays ended, everything else is `interrupted` and starts again from the beginning."""
    out = Path(out).resolve()
    r = json.loads((out / "started.json").read_text(encoding="utf-8")) if (out / "started.json").exists() else {"model": None, "container": None, "signal": None, "quota": False, "limit": None, "ended_well": False, "wrong_model": False}
    r["recovered"], lines = True, []
    for x in (out / "events.jsonl").read_bytes().split(b"\n") if (out / "events.jsonl").exists() else ():
        try:
            x = json.loads(x)
        except ValueError:  # the last line may be cut in half
            continue
        lines.append(x["line"])
        r["last_event"] = x["t"]
        look(r, x["line"])
    if (out / "limit.json").exists():
        r["limit"] = json.loads((out / "limit.json").read_text(encoding="utf-8"))["why"]
    r["seconds"] = r.get("last_event")
    last = [classify.load(x).get("type") for x in lines[-3:]]
    for t in out.glob("tmp*"):
        shutil.rmtree(t, ignore_errors=True)
    if r["container"]:
        docker("rm", "-f", r["container"].replace(f"{BOX}-run-", f"{BOX}-patch-"), check=False)
    if r["signal"] or r["quota"] or r["limit"] or "result" in last or "end" in last:  # the model's part was over
        try:
            finish(r, lines, out)
        except Exception as e:
            r["patch_lost"] = f"{type(e).__name__}: {e}"[-1500:]
            if not r["signal"] and not r["quota"] and not r["limit"]:  # these three are results without any difference
                r["interrupted"] = "stopped from outside before the difference was saved"
    else:
        r["interrupted"] = "stopped from outside while the model was at work"
    if r["container"]:
        docker("rm", "-f", r["container"], check=False)
        shutil.rmtree(r["cwd"], ignore_errors=True)
    r["outcome"] = classify.before_grading(r)
    write(out / "result.json", r)
    return r
