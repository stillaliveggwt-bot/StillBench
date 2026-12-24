"""A made-up ChatGPT sign-in in a folder of its own, so Codex takes the same way as with a real plan while everything goes to the made-up server."""
import base64, json, shutil, tempfile, time
from pathlib import Path
def make():
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    jwt = ".".join([b({"alg": "none", "typ": "JWT"}), b({"email": "nobody@example.com", "exp": int(time.time()) + 864000, "https://api.openai.com/auth": {"chatgpt_plan_type": "plus", "chatgpt_account_id": "made-up", "chatgpt_user_id": "made-up"}}), "c2ln"])
    d = Path(tempfile.mkdtemp(prefix="cxh"))
    (d / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": {"id_token": jwt, "access_token": jwt, "refresh_token": "made-up", "account_id": "made-up"}, "last_refresh": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}))
    mine = Path.home() / ".codex/config.toml"  # the user's own settings, as in a real run: the harness has to win over them
    if mine.exists():
        shutil.copy(mine, d / "config.toml")
    return d
