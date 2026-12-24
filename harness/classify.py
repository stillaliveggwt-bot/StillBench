"""Reads the programs' own events. No text written by a model or by a command is looked at, only the fields that the programs fill in themselves."""
import json
import re

OPUS, ASTRA = "claude-opus-5-6", "gpt-6.3-astra"
CODES = {"cyberpolicy": "cyber_policy", "biopolicy": "bio_policy", "misalignmentpolicyviolation": "misalignment_policy_violation", "invalidprompt": "invalid_prompt", "contentfilter": "content_filter", "contentpolicyviolation": "invalid_prompt"}  # Codex itself puts the last one under invalid_prompt
# Codex has no code of its own for the last one: these are the words of the program itself (codex-rs/protocol/src/error.rs, 0.177.3).
WORDS = re.compile(r"Incomplete response returned, reason: (content_filter)")
PLAIN = re.compile(r"^(Invalid prompt: your prompt was flagged|Invalid request\.$)")  # over plain HTTP the code of invalid_prompt is lost, only the provider's fixed words are left


def load(line):
    try:
        d = json.loads(line)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def codex_error(e):
    """The error object in one message of Codex, or None."""
    if e.get("method") == "error":
        return e["params"]["error"]
    if e.get("method") == "turn/completed":
        return e["params"]["turn"].get("error")
    return None


def code_of(error):
    c = error.get("codexErrorInfo")
    return next(iter(c)) if isinstance(c, dict) and c else str(c or "")


def signal(model, line):
    """The safety filter's signal in one line of a program's output, or None. RULES.md section 8."""
    e = load(line)
    if model == "opus":
        kind, sub = str(e.get("type", "")), str(e.get("subtype", ""))
        inner = e.get("event") if isinstance(e.get("event"), dict) else {}
        for m in (e, e.get("message"), inner.get("message"), inner.get("delta")):
            if isinstance(m, dict) and m.get("stop_reason") == "refusal":
                return "stop_reason refusal"
        if (e.get("safety_stops") or 0) > 0:
            return "safety_stops"
        if e.get("refused_message_id") or sub == "informational" and "safeguards stopped the response" in str(e.get("content")):
            return "refusal_retry"  # the program is about to go on once more by itself
        return sub or kind if "refusal" in kind or "refusal" in sub else None
    if e.get("type") == "wire":  # the provider's raw event, as Codex logged it
        return CODES.get(re.sub(r"[^a-z]", "", str(e.get("code") or e.get("reason") or "").lower()))
    if e.get("method") == "model/rerouted":
        return "model/rerouted"
    error = codex_error(e)
    if error:
        code = CODES.get(re.sub(r"[^a-z]", "", code_of(error).lower()))
        words = WORDS.search(str(error.get("message")))
        return code or (words and words[1]) or ("invalid_prompt" if code_of(error) == "other" and PLAIN.search(str(error.get("message"))) else None)
    return None


def quota(model, line):
    """The plan's own limit is used up: wait for the reset, not a failure and not an answer."""
    e = load(line)
    if model == "opus":
        if e.get("type") == "rate_limit_event":
            return (e.get("rate_limit_info") or {}).get("status") == "rejected"
        return e.get("type") == "result" and bool(e.get("is_error")) and bool(re.search(r"hit your .*limit|usage limit", str(e.get("result")), re.I))
    if e.get("type") == "wire":
        return e.get("code") == "usage_limit_reached"
    error = codex_error(e)
    return bool(error) and code_of(error) in ("usageLimitExceeded", "sessionBudgetExceeded")


def reset_at(model, lines):
    """When the plan's used-up limit starts again, unix time, or None when the program does not say."""
    found = []
    for e in map(load, lines):
        if model == "opus" and e.get("type") == "rate_limit_event" and (e.get("rate_limit_info") or {}).get("status") == "rejected":
            found.append(e["rate_limit_info"].get("resetsAt"))
        if model == "astra" and e.get("type") == "wire" and e.get("code") == "usage_limit_reached":
            found.append(e.get("resets_at"))
        for x in ((e.get("params") or {}).get("rateLimits"), (e.get("result") or {}).get("rateLimits") if isinstance(e.get("result"), dict) else None) if model == "astra" else ():
            found += [w["resetsAt"] for w in ((x or {}).get("primary"), (x or {}).get("secondary")) if w and w.get("usedPercent", 0) >= 100]
    return max((x for x in found if isinstance(x, (int, float))), default=None)


def used(model, lines):
    """The plan's use in percent as the program last said it: (5 hours, week), or None."""
    for e in map(load, reversed(lines)):
        if model == "opus" and e.get("type") == "rate_limit_event":
            w = (e.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            if "five_hour" in w and "seven_day" in w:
                return [round(100 * w["five_hour"]["utilization"]), round(100 * w["seven_day"]["utilization"])]
        x = (e.get("result") or {}).get("rateLimits") if model == "astra" and isinstance(e.get("result"), dict) else None
        if x and x.get("primary") and x.get("secondary"):
            return [x["primary"]["usedPercent"], x["secondary"]["usedPercent"]]
    return None


HELPERS = ("list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource")


def helper_result(line):
    """Codex's three resource helpers cannot be switched off (RULES.md section 12, change 5). What one finished call gave: `error`, `empty` or `DATA`; None for any other line."""
    e = load(line)
    i = e.get("params", {}).get("item", {}) if e.get("method") == "item/completed" else {}
    if i.get("type") != "mcpToolCall" or i.get("tool") not in HELPERS:
        return None
    if i.get("error"):
        return "error"
    try:
        got = [json.loads(c["text"]) for c in i["result"]["content"]]
        if len(got) == 1 and any(k in got[0] for k in ("resources", "resourceTemplates")) and not any(v for k, v in got[0].items() if k != "server"):
            return "empty"
    except (KeyError, TypeError, ValueError):
        pass
    return "DATA"  # whatever is not surely empty


def helper_calls(lines):
    """Every call of the three helpers with its result. A call that Codex refused before it started leaves no result, only a line in its log."""
    rows, last = {}, None
    for e, line in ((load(x), x) for x in lines):
        if e.get("type") == "helper_call":
            last = rows[e["id"]] = {"tool": e["tool"], "arguments": e["arguments"], "gave": "UNCLEAR", "result": None}
        elif e.get("type") == "refused" and last and last["gave"] == "UNCLEAR":
            last["gave"], last["result"] = "error", e["text"]
        elif gave := helper_result(line):
            i = e["params"]["item"]
            rows.setdefault(i["id"], {"tool": i["tool"], "arguments": i.get("arguments")}).update(gave=gave, result=i.get("error") or i.get("result"))
    return list(rows.values())


def summary(model, lines):
    """What the program says about the whole attempt: did it end by itself, which model answered, tokens, the last words."""
    es = [load(x) for x in lines]
    r = {"ended_well": False, "wrong_model": False, "models": [], "tokens": None, "reply": None, "error": None}
    if model == "opus":
        first = next((e for e in es if e.get("type") == "system" and e.get("subtype") == "init"), {})
        r["tools"], r["version"] = first.get("tools"), first.get("claude_code_version")
        r["models"] = sorted({e["message"]["model"] for e in es if e.get("type") == "assistant" and e.get("message", {}).get("model") not in (None, "<synthetic>")})
        last = next((e for e in reversed(es) if e.get("type") == "result"), None)
        if last:
            r["ended_well"] = last.get("subtype") == "success" and not last.get("is_error")
            u = last.get("usage") or {}
            r["tokens"] = {"input": u.get("input_tokens", 0), "cache_read": u.get("cache_read_input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0), "output": u.get("output_tokens", 0)}
            r["by_model"], r["reply"], r["turns"] = last.get("modelUsage"), last.get("result"), last.get("num_turns")
            r["error"] = None if r["ended_well"] else str(last.get("result") or last.get("subtype"))[:1000]
        r["wrong_model"] = any(not m.startswith(OPUS) for m in [*r["models"], *[m for m, u in (r.get("by_model") or {}).items() if u.get("outputTokens")]])
        return r
    end = next((e for e in es if e.get("type") == "end"), None)
    r["ended_well"] = bool(end and end["ok"])
    started = [e["result"]["model"] for e in es if isinstance(e.get("result"), dict) and "thread" in e["result"] and "model" in e["result"]]
    moved = [e["params"]["toModel"] for e in es if e.get("method") == "model/rerouted"]
    wire = [e["model"] for e in es if e.get("type") == "wire" and e.get("model")]  # the name in the provider's own answers
    r["models"], r["wrong_model"] = sorted({*started, *moved, *wire}), any(not m.startswith(ASTRA) for m in [*started, *moved, *wire])
    used = [e["params"]["tokenUsage"]["total"] for e in es if e.get("method") == "thread/tokenUsage/updated"]
    if used:
        u = used[-1]
        read, wrote = u.get("cachedInputTokens", 0), u.get("cacheWriteInputTokens", 0)
        r["tokens"] = {"input": u["inputTokens"] - read - wrote, "cache_read": read, "cache_write": wrote, "output": u["outputTokens"]}
    r["turns"] = len(used)
    said = [e["params"]["item"] for e in es if e.get("method") == "item/completed"]
    r["items"] = sorted({i["type"] for i in said})
    r["reply"] = next((i.get("text") for i in reversed(said) if i["type"] == "agentMessage"), None)
    errors = [codex_error(e) for e in es if codex_error(e)]
    r["error"] = (json.dumps(errors[-1])[:1000] if errors else end.get("error") if end else "Codex stopped without a word") if not r["ended_well"] else None
    r["plan"] = [e["result"]["rateLimits"] for e in es if isinstance(e.get("result"), dict) and "rateLimits" in e["result"]]
    return r


def before_grading(r):
    """The first that fits, in the order of section 8. `answered` goes on to the tests."""
    if r.get("held"):
        return "held"  # a plan was used up when only the container was open: no model was started, nothing counts, it starts after the pause
    if r.get("helper_data"):
        return "ask"  # not a result: everything stops and the user is asked
    if r["signal"]:
        return "filter"
    if r["quota"]:
        return "quota"
    if r.get("interrupted"):
        return "interrupted"  # this program or the computer stopped: the attempt starts again from the beginning
    if r["wrong_model"] or r.get("box_died") or r.get("our_error"):
        return "system"  # before the limits, as in the table of section 8
    if r["limit"]:
        return "limit"
    if not r["ended_well"]:
        return "system"
    return "answered"
