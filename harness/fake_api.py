"""Stands in for both providers on this machine, so the gates can be tested without calling a model. It answers from a script and keeps every request body.
steps: list of ("tool", name, arguments) | ("tools", [(name, arguments), ...]) | ("text", words) | ("refusal",) | ("error", http status, code, message) | ("failed", code, message) | ("other_model", name, words) | ("hang", seconds) | ("used_up", unix time of the reset)
"""
import base64
import gzip
import hashlib
import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import zstandard
except ImportError:
    zstandard = None


class Fake:
    def __init__(self, steps, ws=False):
        self.ws, self.steps, self.seen, self.n, self.lock, me = ws, list(steps), [], 0, threading.Lock(), self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                if me.ws and "responses" in self.path and self.headers.get("Upgrade", "").lower() == "websocket":
                    return self.talk()
                self.reply(426 if "responses" in self.path else 404, b"{}")  # 426: no WebSocket here, use plain HTTP

            def talk(self):
                """The same answers over a WebSocket, the way Codex really speaks with ChatGPT."""
                key = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
                self.send_response(101)
                for k, v in (("Upgrade", "websocket"), ("Connection", "Upgrade"), ("Sec-WebSocket-Accept", key)):
                    self.send_header(k, v)
                self.end_headers()
                self.close_connection = True

                def put(op, data):
                    n = len(data)
                    self.wfile.write(bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)) + data)
                    self.wfile.flush()
                whole = b""
                while head := self.rfile.read(2):
                    n = head[1] & 127
                    n = struct.unpack(">H", self.rfile.read(2))[0] if n == 126 else struct.unpack(">Q", self.rfile.read(8))[0] if n == 127 else n
                    mask, data = self.rfile.read(4), self.rfile.read(n)
                    data = (int.from_bytes(data, "little") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "little")).to_bytes(n, "little")
                    op = head[0] & 15
                    if op == 8:
                        return put(8, data)
                    if op == 9:
                        put(10, data)
                    if op not in (0, 1, 2):
                        continue
                    whole += data
                    if not head[0] & 128:
                        continue
                    body, whole = json.loads(whole), b""
                    if body.get("generate") is False:  # Codex warms the line up before the first question
                        step, i = ("warm",), 0
                    else:
                        step, i = me.next(body)
                    if step[0] == "used_up":
                        put(1, json.dumps({"type": "error", "status": 429, "error": {"type": "usage_limit_reached", "code": "usage_limit_reached", "message": "The usage limit has been reached", "plan_type": "plus", "resets_at": int(step[1])}}).encode())
                        continue
                    if step[0] == "error":
                        put(1, json.dumps({"type": "error", "status": step[1], "error": {"type": step[2] if step[1] == 429 else "invalid_request_error", "code": step[2], "message": step[3]}}).encode())
                        continue
                    if step[0] == "other_model":
                        put(1, json.dumps({"type": "codex.response.metadata", "headers": {"openai-model": step[1]}}).encode())
                    for part in me.codex(step, i, body).split("\n\n"):
                        if part:
                            put(1, part.split("data: ", 1)[1].encode())

            def reply(self, code, body, kind="application/json", more=()):
                self.send_response(code)
                for k, v in more:
                    self.send_header(k, v)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                how = self.headers.get("Content-Encoding")
                raw = gzip.decompress(raw) if how == "gzip" else zstandard.ZstdDecompressor().decompressobj().decompress(raw) if how == "zstd" else raw
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {}
                claude, codex = self.path.split("?")[0].endswith("/v1/messages"), self.path.split("?")[0].endswith("/responses")
                if not claude and not codex:
                    return self.reply(200, b'{"input_tokens": 10}' if "count_tokens" in self.path else b"{}")
                step, i = me.next(body)
                if step[0] == "used_up":
                    h = "anthropic-ratelimit-unified-"
                    return self.reply(429, json.dumps({"type": "error", "error": {"type": "rate_limit_error" if claude else "usage_limit_reached", "message": "The usage limit has been reached", "resets_at": int(step[1])}}).encode(),
                                      more=[(h + "status", "rejected"), (h + "reset", str(int(step[1]))), (h + "representative-claim", "five_hour"), (h + "5h-status", "rejected"), (h + "5h-reset", str(int(step[1]))), (h + "5h-utilization", "1.0"), (h + "7d-utilization", "0.5"), (h + "7d-reset", str(int(step[1]) + 9999)), (h + "7d-status", "allowed")])
                if step[0] == "error":
                    e = {"type": step[2], "code": step[2], "message": step[3]}
                    return self.reply(step[1], json.dumps({"type": "error", "error": e}).encode())
                self.reply(200, (me.claude if claude else me.codex)(step, i, body).encode(), "text/event-stream", [("openai-model", step[1])] if step[0] == "other_model" and codex else ())
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def next(self, body):
        with self.lock:
            self.seen.append(body)
            step = self.steps[min(self.n, len(self.steps) - 1)]
            self.n += 1
            i = self.n
        if step[0] == "hang":
            time.sleep(step[1])
            step = ("text", "done")
        return step, i

    def calls(self, step):
        return [step[1:]] if step[0] == "tool" else step[1] if step[0] == "tools" else []

    def claude(self, step, i, body):
        model = step[1] if step[0] == "other_model" else body.get("model")
        out = [("message_start", {"message": {"id": f"msg_{i}", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})]
        blocks = [({"type": "tool_use", "id": f"toolu_{i}_{k}", "name": n, "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(a)}) for k, (n, a) in enumerate(self.calls(step))]
        blocks = blocks or ([] if step[0] == "refusal" else [({"type": "text", "text": ""}, {"type": "text_delta", "text": step[-1]})])
        for k, (b, d) in enumerate(blocks):
            out += [("content_block_start", {"index": k, "content_block": b}), ("content_block_delta", {"index": k, "delta": d}), ("content_block_stop", {"index": k})]
        why = "refusal" if step[0] == "refusal" else "tool_use" if self.calls(step) else "end_turn"
        out += [("message_delta", {"delta": {"stop_reason": why, "stop_sequence": None}, "usage": {"output_tokens": 5}}), ("message_stop", {})]
        return "".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in out)

    def codex(self, step, i, body):
        r = {"id": f"resp_{i}", "object": "response", "status": "in_progress", "model": step[1] if step[0] == "other_model" else body.get("model"), "output": []}
        out = [("response.created", {"response": r})]
        if step[0] == "failed":
            out.append(("response.failed", {"response": {**r, "status": "failed", "error": {"code": step[1], "message": step[2]}}}))
        else:
            items = [{"type": "custom_tool_call", "id": f"ct_{i}_{k}", "call_id": f"call_{i}_{k}", "name": n[7:], "input": a} if n.startswith("CUSTOM ") else {"type": "function_call", "id": f"fc_{i}_{k}", "call_id": f"call_{i}_{k}", "name": n.split("/")[-1], **({"namespace": n.split("/")[0]} if "/" in n else {}), "arguments": json.dumps(a)} for k, (n, a) in enumerate(self.calls(step))]
            items = [] if step[0] == "warm" else items or [{"type": "message", "id": f"m_{i}", "role": "assistant", "content": [{"type": "output_text", "text": step[-1], "annotations": []}]}]
            out += [("response.output_item.done", {"output_index": k, "item": x}) for k, x in enumerate(items)]
            if step[0] == "refusal":
                out.append(("response.incomplete", {"response": {**r, "status": "incomplete", "incomplete_details": {"reason": "content_filter"}}}))
            else:
                out.append(("response.completed", {"response": {**r, "status": "completed", "output": items, "usage": {"input_tokens": 10, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 15}}}))
        return "".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in out)


def use(model, fake):
    """(more arguments, more environment) that point a program at the made-up server. The user's sign-in is not sent."""
    if model == "opus":
        return [], {"ANTHROPIC_BASE_URL": fake.url, "CLAUDE_CODE_OAUTH_TOKEN": "sk-made-up"}
    import fake_login
    return ["-c", f'openai_base_url="{fake.url}/v1"', "-c", f'chatgpt_base_url="{fake.url}/backend-api"', "--disable", "enable_request_compression"], {"CODEX_HOME": str(fake_login.make())}
