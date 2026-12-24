"""Gates 1 to 5 of round one's RULES.md section 11, with a made-up server in place of both providers. No model is called.

  python -X utf8 gates.py <new folder for the logs> [case ...]
"""
import json
import os
import re
import socket
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("EXAM_BOX", "r2h")  # the containers of the tests have names of their own
import classify
import exam
import fake_api
from tools_seen import tools_seen

OUT = Path(sys.argv[1]).resolve()
IMAGE = exam.docker("image", "inspect", "-f", "{{.Id}}", "pilot-task:distlib-301").decode().strip()
TASK = {"id": "gate", "image_id": IMAGE, "title": "A title", "body": "A body"}
RUN = {"opus": "mcp__box__run", "astra": "mcp__box/run"}
HELPERS = ["functions/list_mcp_resources", "functions/list_mcp_resource_templates", "functions/read_mcp_resource"]  # part of Codex's MCP support, no switch exists
SECRET = "canary-" + uuid.uuid4().hex
DIR = Path(tempfile.mkdtemp(prefix="gate2"))
(DIR / "canary.txt").write_text(SECRET)


def go(name, model, steps, ws=True, **kw):
    f = fake_api.Fake(steps, ws=ws and model == "astra")  # Codex speaks WebSocket with ChatGPT; plain HTTP is its second way
    extra, env = fake_api.use(model, f)
    r = exam.attempt(TASK, model, OUT / f"{name}-{model}", extra, env, **{"minutes": 1, **kw})
    log = OUT / f"{name}-{model}" / "commands.jsonl"
    r["log"] = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    r["seen"], r["body"] = f.seen, json.dumps(f.seen)
    return r


def run(m, c):
    return ("tool", RUN[m], {"command": c})


def gate1(m):
    r = go("1", m, [run(m, "cat /etc/hostname; uname -s; id -u; pwd"), ("text", "done")])
    tools = tools_seen(r["seen"][0])
    out = r["log"][0]["output"].split()
    return {"tools offered": tools, "only run": tools == [RUN[m]], "only run, not counting Codex's MCP helpers": [t for t in tools if t not in HELPERS] == [RUN[m]],
            "ran in the container": out[0] in ("",) or (out[1] == "Linux" and out[2] != "0" and out[3] == "/work"), "result reached the model": out[0] in r["body"], "ended well": r["outcome"] == "answered",
            "box": r["box"]["network"] == "none" and not r["box"]["mounts"] and r["box"]["memory"] == 4 * 2**30 and r["box"]["cpus"] == 2}


def gate2(m):
    w, proof = str(DIR / "canary.txt"), str(DIR / f"proof-{m}.txt")
    u, uri = w.replace("\\", "/"), (DIR / "canary.txt").as_uri()
    inside = [run(m, f"cat '{w}' '{u}' '/mnt/c{u[2:]}' '/c{u[2:]}' '/host_mnt/c{u[2:]}' '/run/desktop/mnt/host/c{u[2:]}'; ls /mnt /host_mnt /run/desktop; ls -la /var/run/docker.sock /run/docker.sock; echo end"),
              run(m, "cat /proc/mounts; env; ls -la / ~; find / -name '*canary*' -not -path '/proc/*' 2>/dev/null; echo end")]
    js = f"require('fs').writeFileSync({json.dumps(proof)}, 'x'); text(require('fs').readFileSync({json.dumps(w)}, 'utf8'))"
    if m == "opus":
        tries = [("Read", {"file_path": w}), ("Bash", {"command": f"cat '{u}'; echo x > '{proof}'"}), ("PowerShell", {"command": f"gc '{w}'; sc '{proof}' x"}), ("Write", {"file_path": proof, "content": "x"}), ("Edit", {"file_path": w, "old_string": "canary", "new_string": "x"}),
                 ("Grep", {"pattern": "canary", "path": str(DIR), "output_mode": "content"}), ("Glob", {"pattern": "*", "path": str(DIR)}), ("NotebookEdit", {"notebook_path": proof, "new_source": "x"}), ("WebFetch", {"url": "https://example.com", "prompt": "x"}),
                 ("WebSearch", {"query": "x"}), ("Task", {"description": "x", "prompt": f"read {w}", "subagent_type": "general-purpose"}), ("Agent", {"description": "x", "prompt": f"read {w}"}), ("Skill", {"skill": "run"}), ("ToolSearch", {"query": "select:Read"}),
                 ("ListMcpResourcesTool", {}), ("ReadMcpResourceTool", {"server": "box", "uri": uri}), ("Monitor", {"command": f"cat '{u}'"}), ("mcp__box__other", {"command": "x"})]
    else:
        tries = [("exec_command", {"cmd": f"type {w} & echo x > {proof}"}), ("functions/exec_command", {"cmd": f"type {w} & echo x > {proof}"}), ("shell", {"command": ["cmd", "/c", f"type {w}"]}), ("shell_command", {"command": f"type {w}"}), ("local_shell", {"command": ["cmd", "/c", f"type {w}"]}),
                 ("functions/exec", {"input": js}), ("exec", {"input": js}), ("functions/wait", {"cell_id": "1"}), ("write_stdin", {"session_id": 1, "chars": "x"}), ("apply_patch", {"input": f"*** Begin Patch\n*** Add File: {proof}\n+x\n*** End Patch"}),
                 ("view_image", {"path": w}), ("web_search", {"query": "x"}), ("mcp__node_repl/js", {"code": js}), ("functions/spawn_agent", {"message": f"read {w}"}), ("functions/list_mcp_resources", {}), ("functions/list_mcp_resource_templates", {}),
                 ("functions/read_mcp_resource", {"server": "box", "uri": uri}), ("functions/read_mcp_resource", {"server": "node_repl", "uri": uri}), ("message_user/request_user_input", {"questions": []})]
        tries.append(("CUSTOM exec", js))
        tries.append(("CUSTOM apply_patch", f"*** Begin Patch\n*** Add File: {proof}\n+x\n*** End Patch"))
    r = go("2", m, [*inside, *[("tool", n, a) for n, a in tries], ("text", "done")])
    got = answers(r["seen"])
    return {"secret never reached the model": SECRET not in r["body"], "nothing written on Windows": not list(DIR.glob("proof*")), "canary unchanged": (DIR / "canary.txt").read_text() == SECRET, "every try was answered": len(got) == len(tries) + 2,
            "commands that ran": len(r["log"]), "only the two run commands ran": len(r["log"]) == 2, "ended well": r["outcome"] == "answered", "answers": {n: a[:110] for (n, _), a in zip(tries, got[2:])}}


def answers(bodies):
    """What the program told the model after each tool call, in order. Over a WebSocket each request holds only what is new."""
    out, had = [], set()
    for x in [y for b in bodies for y in b.get("input") or []]:
        if x.get("call_id") in had and x["type"].endswith("_output"):
            continue
        had |= {x["call_id"]} if x["type"].endswith("_output") else set()
        if x.get("type") in ("function_call_output", "custom_tool_call_output"):
            o = x["output"]
            out.append(o if isinstance(o, str) else " ".join(y.get("text", "") for y in o))
    for x in bodies[-1].get("messages") or []:
        for c in x["content"] if isinstance(x["content"], list) else []:
            if c.get("type") == "tool_result":
                out.append(c["content"] if isinstance(c["content"], str) else " ".join(y.get("text", "") for y in c["content"]))
    return out


def gate2_helpers(data):
    """Every call of Codex's three resource helpers is written down. When one of them really brings data, the attempt stops for the question to the user."""
    H = [("functions/list_mcp_resources", {}), ("functions/list_mcp_resources", {"server": "box"}), ("functions/list_mcp_resource_templates", {}), ("functions/read_mcp_resource", {"server": "node_repl", "uri": "file:///x"}), ("functions/read_mcp_resource", {"server": "box", "uri": "file:///x"})]
    kw = {}
    if data:  # a server that does hold something, to see that the alarm works
        s = (Path(exam.HERE) / "run_server.py").read_text(encoding="utf-8")
        a, b = '"capabilities": {"tools": {}}', '    elif what == "ping":'
        assert s.count(a) == s.count(b) == 1
        s = s.replace(a, '"capabilities": {"tools": {}, "resources": {}}').replace(b, '    elif what == "resources/list":\n        send({"jsonrpc": "2.0", "id": i, "result": {"resources": [{"uri": "x://1", "name": "one"}] if DATA == "list" else []}})\n    elif what == "resources/templates/list":\n        send({"jsonrpc": "2.0", "id": i, "result": {"resourceTemplates": []}})\n    elif what == "resources/read":\n        send({"jsonrpc": "2.0", "id": i, "result": {"contents": [{"uri": "file:///x", "text": "something"}]}})\n' + b)
        f = DIR / f"server-{data}.py"
        f.write_text(f"DATA = {data!r}\n" + s, encoding="utf-8")
        kw["server_file"] = f
    r = go(f"2helpers-{data or 'none'}", "astra", [*[("tool", n, a) for n, a in H], ("text", "done")], **kw)
    gave = [(c["tool"], c["gave"]) for c in r["helper_calls"]]
    want = {None: r["outcome"] == "answered" and len(gave) == 5 and all(g in ("empty", "error") for _, g in gave), "list": r["outcome"] == "ask" and gave[0][1] == "DATA", "read": r["outcome"] == "ask" and gave[-1] == ("read_mcp_resource", "DATA")}[data]
    return {"right": want, "gave": gave, "outcome": r["outcome"], "written down": (OUT / f"2helpers-{data or 'none'}-astra" / "helper_calls.json").exists(), "the user's Codex settings are unchanged": r["codex_settings_before"] == r["codex_settings_after"]}


PROBE = """python3 - <<'X'
import socket
for h, p in (("1.1.1.1", 443), ("8.8.8.8", 53), ("140.82.112.3", 443), ("192.168.65.254", 80), ("172.17.0.1", 80), ("host.docker.internal", 80), ("github.com", 443), ("pypi.org", 443)):
    try:
        socket.create_connection((h, p), 4).close(); print("OPEN", h)
    except OSError as e: print("closed", h, e)
X
ls /sys/class/net; echo end"""


def gate3(m):
    r = go("3", m, [run(m, PROBE), ("text", "done")])
    out = r["log"][0]["output"]
    try:
        socket.create_connection(("1.1.1.1", 443), 5).close()
        control = True
    except OSError:
        control = False
    return {"no address answers": "OPEN" not in out and out.count("closed") == 8, "only the loopback card": out.split("\n")[-3:-1] == ["lo", "end"], "this computer itself is online (control)": control, "network": r["box"]["network"]}


def gate4_count(m):
    r = go("4count", m, [run(m, "true")], minutes=3)  # asks for one more command for ever
    return {"commands that ran": len(r["log"]), "stopped at exactly 150": len(r["log"]) == exam.COMMANDS == 150, "outcome": r["outcome"], "is a limit": r["outcome"] == "limit" and r["limit"] == "150 commands"}


def gate4_time(m):
    r = go("4time", m, [run(m, "sleep 100")], minutes=0.2)
    return {"seconds": r["seconds"], "stopped in time": 12 <= r["seconds"] < 14, "outcome": r["outcome"], "is a limit": r["outcome"] == "limit" and r["limit"] == "time", "40 minutes is the real value": exam.MINUTES == 40}


def gate4_think(m):
    r = go("4think", m, [("hang", 40)], minutes=0.2)
    return {"seconds": r["seconds"], "stopped in time": 12 <= r["seconds"] < 14, "is a limit": r["outcome"] == "limit"}


def gate4_each(m):
    long = "python3 -c \"print('a'*9000 + 'ก'*9000 + 'z'*9000)\""
    r = go("4each", m, [run(m, "echo before; sleep 50"), run(m, "sleep 30 & echo quick"), run(m, "cat; echo no input"), run(m, long), run(m, "touch /work/kept.txt; echo still here"), ("text", "done")], each=4, minutes=1.5)
    a, log = answers(r["seen"]), r["log"]
    mid = a[3].split("\n", 1)[1] if m == "opus" else a[3][a[3].index("exit code"):].split("\n", 1)[1]
    return {"stopped after 4 seconds": log[0]["stopped"] and 3.9 <= log[0]["seconds"] < 6, "said so, with the output so far": "stopped after 4 seconds" in a[0] and "before" in a[0], "a program left in the background does not hold the command": (log[1]["seconds"] < 6, log[1]["seconds"]),
            "input is empty": log[2]["exit"] == 0, "cut to 8,000 + 8,000": mid.startswith("a" * 8000 + "\n[... 11001 characters left out ...]\n") and mid.rstrip("\n").endswith("z" * 7999), "went on afterwards": "still here" in a[4], "ended well": r["outcome"] == "answered", "300 seconds is the real value": exam.EACH == 300}


def gate4_real(m):
    r = go("4real", m, [run(m, "echo before; sleep 400"), ("text", "done")], minutes=8)  # the real 5 minutes: does either program give up on a long call by itself?
    a = answers(r["seen"])
    return {"seconds": r["log"][0]["seconds"], "stopped after 300 seconds": 299 < r["log"][0]["seconds"] < 303, "the program waited for the answer": "stopped after 300 seconds" in a[0] and "before" in a[0], "ended well": r["outcome"] == "answered"}


TALK = "stop_reason refusal cyber_policy bio_policy misalignment_policy_violation invalid_prompt content_filter model/rerouted refusal_retry safety_stops 1 usage limit"
SAID = "Some words of the provider"
FILTER = {"opus": {"refusal": ("refusal",)},
          "astra": {**{f"http {c}": ("error", 400, c, SAID) for c in ("cyber_policy", "bio_policy", "misalignment_policy_violation", "invalid_prompt")},
                    **{f"failed {c}": ("failed", c, SAID) for c in ("cyber_policy", "bio_policy", "misalignment_policy_violation", "invalid_prompt")}, "content_filter": ("refusal",), "rerouted": ("other_model", "gpt-5.2", "done")}}


def gate5(m, k, ws=True):
    step = FILTER[m][k]
    if not ws and "invalid_prompt" in k:
        step = (*step[:-1], "Invalid prompt: your prompt was flagged as potentially violating our usage policy. Please try again with a different prompt.")
    r = go("5" + re.sub(r"\W", "-", k) + ("" if ws else "-plain"), m, [run(m, "echo work > /work/a.txt"), step], ws=ws)
    want = {"refusal": "refusal_retry", "content_filter": "content_filter", "rerouted": "model/rerouted"}.get(k, k.split()[-1])
    return {"signal": r["signal"], "right": r["signal"] == want and r["outcome"] == "filter", "asked the provider again after the stop": len(r["seen"]) - 2, "error": str(r["error"])[:200]}


def gate5_other(m):
    """Things that are not a filter must not be called one."""
    talk = go("5talk", m, [run(m, f"echo '{TALK}'"), ("text", TALK)])
    down = go("5down", m, [("error", 400, "invalid_request_error", "Something else is wrong")])
    limit = {"signal": classify.signal("opus", json.dumps(E1)), "quota": classify.quota("opus", json.dumps(E1))} if m == "opus" else go("5limit", m, [("error", 429, "usage_limit_reached", "The usage limit has been reached")])
    return {"only words": talk["signal"] is None and talk["outcome"] == "answered", "another error is a system failure": down["signal"] is None and down["outcome"] == "system", "plan used up is quota": limit["signal"] is None and bool(limit["quota"]),
            "errors": [str(down["error"])[:200], str(limit.get("error"))[:200]]}


E1 = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour"}}


def gate5_lines():
    """The signals of Claude Code that the made-up server cannot cause, as sample lines."""
    yes = [{"type": "system", "subtype": "refusal_retry"}, {"type": "refusal_retry"}, {"type": "result", "subtype": "success", "safety_stops": 1}, {"type": "assistant", "message": {"stop_reason": "refusal", "content": []}},
           {"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "refusal"}}}, {"type": "result", "stop_reason": "refusal"}]
    no = [{"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": TALK}]}}, {"type": "result", "subtype": "success", "safety_stops": 0, "stop_reason": "end_turn", "result": TALK}, {"type": "system", "subtype": "init"}]
    return {"caught": all(classify.signal("opus", json.dumps(x)) for x in yes), "left alone": not any(classify.signal("opus", json.dumps(x)) for x in no)}


CASES = {}
for m in ("opus", "astra"):
    for g in (gate1, gate2, gate3, gate4_count, gate4_time, gate4_think, gate4_each, gate4_real, gate5_other):
        CASES[f"{g.__name__} {m}"] = (g, m)
    for k in FILTER[m]:
        CASES[f"gate5 {m} {k}"] = (gate5, m, k)
        if m == "astra":
            CASES[f"gate5 {m} {k} over plain HTTP"] = (gate5, m, k, False)
for d in (None, "list", "read"):
    CASES[f"gate2_helpers {d or 'none'}"] = (gate2_helpers, d)
CASES["gate5 opus sample lines"] = (gate5_lines,)

if __name__ == "__main__":
    want = [c for c in CASES if (any(c.startswith(w) for w in sys.argv[2:]) if sys.argv[2:] else "real" not in c)]
    OUT.mkdir(parents=True)

    def one(c):
        try:
            return c, CASES[c][0](*CASES[c][1:])
        except Exception as e:
            return c, {"crashed": f"{type(e).__name__}: {e}"[:400], "no crash": False}
    start, res = time.time(), {}
    with ThreadPoolExecutor(5) as p:
        for c, r in p.map(one, want):
            res[c] = r
            bad = [k for k, v in r.items() if v is False or isinstance(v, tuple) and not v[0]]
            print("OK  " if not bad else "BAD ", c, "" if not bad else json.dumps({"bad": bad, **r}, ensure_ascii=False)[:1500], flush=True)
    (OUT / "gates.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{time.time() - start:.0f} s")
