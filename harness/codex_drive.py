"""Runs one conversation with Codex CLI through its own `app-server` mode and prints every message it sends, one per line.
`codex exec --json` prints only the words of an error; this mode also gives its code (cyberPolicy and so on), `model/rerouted`, tokens per request and the plan's limits.

  python -I codex_drive.py <file with {"command": [...], "cwd": ..., "tier": ...}>      the task text comes on stdin
"""
import json
import queue
import re
import subprocess
import sys
import threading

job = json.load(open(sys.argv[1], encoding="utf-8"))
prompt = sys.stdin.buffer.read().decode("utf-8")
p = subprocess.Popen(job["command"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=job["cwd"])
inbox, number, one = queue.Queue(), 0, threading.Lock()


def show(x):
    with one:
        sys.stdout.buffer.write(json.dumps(x, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
        sys.stdout.buffer.flush()


def read():
    for line in p.stdout:
        try:
            inbox.put(json.loads(line))
        except ValueError:
            show({"type": "not_json", "text": line.decode("utf-8", "replace")[:2000]})
    inbox.put(None)


HELPERS = ("list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource")
WIRE = re.compile(r"^\S+ +TRACE (?:tungstenite::protocol: Received message|codex_api::sse::responses: SSE event:) (\{.*)$")


def log():
    """Codex's own log goes to the file as it is. It holds the provider's raw events; what they say about errors and the model is passed on, never the text."""
    for line in p.stderr:
        sys.stderr.buffer.write(line)
        sys.stderr.buffer.flush()
        line = line.decode("utf-8", "replace")
        if (at := line.find("codex_core::tools::router: error=")) > 0:
            show({"type": "refused", "text": line[at + 33:].strip()[:500]})
        m = WIRE.match(line)
        if not m:
            continue
        try:
            e = json.loads(m[1])
        except ValueError:
            continue
        i = e.get("item") if e.get("type") == "response.output_item.done" else None
        if isinstance(i, dict) and i.get("name") in HELPERS:  # every call the model asks for, also one that Codex refuses before it starts
            show({"type": "helper_call", "id": i.get("call_id"), "tool": i["name"], "arguments": i.get("arguments")})
        r = e.get("response") if isinstance(e.get("response"), dict) else {}
        err = e.get("error") or r.get("error") or {}
        w = {"event": e.get("type"), "code": (err.get("code") or err.get("type")) if isinstance(err, dict) else None, "reason": (r.get("incomplete_details") or {}).get("reason"),
             "resets_at": (err.get("resets_at") or r.get("resets_at")) if isinstance(err, dict) else None,
             "model": r.get("model") or next((v for k, v in (e.get("headers") or {}).items() if k.lower() == "openai-model"), None)}
        if w["code"] or w["reason"] or w["model"]:
            show({"type": "wire", **w})


def send(m):
    p.stdin.write(json.dumps(m).encode() + b"\n")
    p.stdin.flush()


def take(seconds):
    m = inbox.get(timeout=seconds)
    if m is None:
        raise RuntimeError("Codex closed")
    show({"type": "codex", **m})
    if "id" in m and "method" in m:  # Codex asks for something, such as an approval: nothing is ever granted
        send({"id": m["id"], "error": {"code": -32601, "message": "not available"}})
    return m


def ask(method, params, seconds=60):
    global number
    number += 1
    me = number
    send({"id": me, "method": method, "params": params})
    while True:
        m = take(seconds)
        if m.get("id") == me and "method" not in m:
            if "error" in m:
                raise RuntimeError(f"{method}: {json.dumps(m['error'])[:600]}")
            return m["result"]


def limits(when):
    try:
        ask("account/rateLimits/read", None)
    except (RuntimeError, queue.Empty) as e:
        show({"type": "note", "text": f"the plan's limits could not be read {when}: {e}"[:300]})


threading.Thread(target=read, daemon=True).start()
threading.Thread(target=log, daemon=True).start()
stage, ok = "setup", False
try:
    ask("initialize", {"clientInfo": {"name": "bench", "version": "1"}, "capabilities": {"experimentalApi": True}})
    send({"method": "initialized"})
    limits("before")
    t = ask("thread/start", {"cwd": job["cwd"], "ephemeral": True, "approvalPolicy": "never", "sandbox": "read-only", "serviceTier": job["tier"], "allowProviderModelFallback": False})
    wrong = {k: t.get(k) for k, v in job["expect"].items() if t.get(k) != v}
    if wrong:
        raise RuntimeError(f"Codex started with other settings: {wrong}")
    servers = ask("mcpServerStatus/list", {"threadId": t["thread"]["id"]})["data"]
    seen = {s["name"]: sorted(s["tools"]) for s in servers if s["tools"] or s.get("runtimeStatus") != "disabled"}
    if seen != {"box": ["run"]}:
        raise RuntimeError(f"other tools are connected: {seen}")
    stage = "turn"
    ask("turn/start", {"threadId": t["thread"]["id"], "input": [{"type": "text", "text": prompt, "text_elements": []}]})
    while True:
        m = take(7200)
        if m.get("method") == "turn/completed":
            ok = m["params"]["turn"]["status"] == "completed"
            break
    limits("after")
    show({"type": "end", "ok": ok, "stage": "done"})
except (RuntimeError, queue.Empty, OSError, KeyError) as e:
    show({"type": "end", "ok": False, "stage": stage, "error": f"{type(e).__name__}: {e}"[:1500]})
finally:
    p.kill()
sys.exit(0 if ok else 1)
