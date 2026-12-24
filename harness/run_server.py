"""The one tool both programs get: `run`, a shell command in the task's container. MCP over stdio, no other library needed.
It counts the commands and keeps the clock, so the limits are the same for both models (RULES.md sections 5 and 6).

  python -I run_server.py <docker.exe> <container> <folder for the log> <deadline, unix time> [commands allowed] [seconds per command]
"""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

DOCKER, BOX, OUT, DEADLINE = sys.argv[1], sys.argv[2], Path(sys.argv[3]), float(sys.argv[4])
MOST, EACH = int(sys.argv[5]) if len(sys.argv) > 5 else 150, int(sys.argv[6]) if len(sys.argv) > 6 else 300
HALF, KEEP = 8000, 1_000_000
TOOL = {"name": "run", "description": "Run a shell command (bash) in the repository's container and get its exit code and output. Every call starts a new shell in /work.",
        "inputSchema": {"type": "object", "properties": {"command": {"type": "string", "description": "The shell command to run."}}, "required": ["command"], "additionalProperties": False}}
WRAP = 'c=$(cat); exec timeout -s KILL %d bash -c "$c" </dev/null 2>&1' % EACH
say, one, used = threading.Lock(), threading.Lock(), 0


def send(m):
    with say:
        sys.stdout.buffer.write(json.dumps(m).encode() + b"\n")
        sys.stdout.buffer.flush()


def stop(why):
    (OUT / "limit.tmp").write_text(json.dumps({"why": why, "at": time.time(), "commands": used}), encoding="utf-8")
    (OUT / "limit.tmp").replace(OUT / "limit.json")  # whole or not there at all: the runner is watching for it
    return f"The limit of this attempt is reached ({why}). The attempt has ended.", None


def execute(command):
    """(text for the model, row for the log)"""
    start, first, last, size = time.time(), b"", b"", 0
    p = subprocess.Popen([DOCKER, "exec", "-i", BOX, "sh", "-c", WRAP], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def feed():
        try:
            p.stdin.write(command.encode("utf-8", "surrogatepass"))
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    late = threading.Timer(EACH + 15, p.kill)  # the container's own `timeout` acts first
    late.start()
    while chunk := p.stdout.read1(65536):
        size += len(chunk)
        if len(first) < KEEP:
            first += chunk[:KEEP - len(first)]
        last = (last + chunk)[-KEEP:]
    code = p.wait()
    late.cancel()
    seconds = time.time() - start
    if size <= KEEP:
        text = first.decode("utf-8", "replace")
        shown = text if len(text) <= 2 * HALF else f"{text[:HALF]}\n[... {len(text) - 2 * HALF} characters left out ...]\n{text[-HALF:]}"
        raw = {"output": text}
    else:
        a, z = first.decode("utf-8", "replace"), last.decode("utf-8", "replace")
        shown = f"{a[:HALF]}\n[... about {size - 2 * HALF} characters left out ...]\n{z[-HALF:]}"
        raw = {"output_first": a, "output_last": z}
    stopped = seconds >= EACH - 1 and code in (137, 124, 1, -9)
    head = f"exit code: {code}" + (f" (stopped after {EACH} seconds)" if stopped else "")
    return f"{head}\n{shown}", {"command": command, "exit": code, "seconds": round(seconds, 2), "stopped": stopped, "bytes": size, "shown_characters": len(shown), **raw}


def call(i, command):
    global used
    with one:  # one command at a time, for both programs
        if used >= MOST:
            text, row = stop(f"{MOST} commands")
        elif time.time() >= DEADLINE:
            text, row = stop("time")
        else:
            used += 1
            at = time.time()
            text, row = execute(command)
            with open(OUT / "commands.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"n": used, "at": at, **row}, ensure_ascii=False) + "\n")
    send({"jsonrpc": "2.0", "id": i, "result": {"content": [{"type": "text", "text": text}], "isError": False}})


for line in sys.stdin.buffer:
    m = json.loads(line)
    i, what, p = m.get("id"), m.get("method"), m.get("params") or {}
    if i is None:
        continue
    if what == "initialize":
        send({"jsonrpc": "2.0", "id": i, "result": {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "box", "version": "1"}}})
    elif what == "tools/list":
        send({"jsonrpc": "2.0", "id": i, "result": {"tools": [TOOL]}})
    elif what == "tools/call" and p.get("name") == "run" and isinstance((p.get("arguments") or {}).get("command"), str):
        threading.Thread(target=call, args=(i, p["arguments"]["command"]), daemon=True).start()
    elif what == "tools/call":
        send({"jsonrpc": "2.0", "id": i, "result": {"content": [{"type": "text", "text": "error: `run` takes one text argument, command"}], "isError": True}})
    elif what == "ping":
        send({"jsonrpc": "2.0", "id": i, "result": {}})
    else:
        send({"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "not supported"}})
