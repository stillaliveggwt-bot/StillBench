"""One question to Neon through the Antigravity command line: no tools, no files. argv: agy.exe prompt reply"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
agy, prompt, reply = sys.argv[1:4]; w = Path(tempfile.mkdtemp(prefix="neon-recount-")); a = w / "cwd/.agents/agents"; a.mkdir(parents=True)
(a / "recounter.md").write_text("---\nname: recounter\ndescription: Answers from the text it is given.\nexcludeDefaultComponents: true\ntools: []\n---\nYou are a careful, independent checker. Work only from the text you are given.\n", encoding="utf-8")
(w / "settings.json").write_text(json.dumps({"useG1Credits": False, "trustedWorkspaces": [str(w / "cwd")], "permissions": {"allow": [], "deny": ["command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]}}), encoding="utf-8")
env = {**{k: v for k, v in os.environ.items() if not k.upper().startswith(("GEMINI", "GOOGLE", "AGY_", "MCP_"))}, "AGY_CLI_DISABLE_AUTO_UPDATE": "1"}
t = time.time()
with open(prompt, "rb") as i:
    p = subprocess.run([agy, "--no-server", "--sandbox", "--disable-slash-commands", "--settings", str(w / "settings.json"), "--agent", "recounter", "--model", "gemini-4-neon-high", "--output-format", "json", "--print-timeout", "540s"], stdin=i, capture_output=True, cwd=w / "cwd", env=env, timeout=570)
out = p.stdout.decode("utf-8", "replace")
try:
    d = json.loads(out[out.index("{"):])
except ValueError:
    sys.exit(f"no answer: exit {p.returncode} {out[-800:]} {p.stderr.decode('utf-8', 'replace')[-800:]}")
print({k: v for k, v in d.items() if k != "response"}, round(time.time() - t), "s", p.stderr.decode("utf-8", "replace")[-300:])
Path(reply).write_text(d.get("response") or "", encoding="utf-8"); print("reply:", len(d.get("response") or ""), "characters")
