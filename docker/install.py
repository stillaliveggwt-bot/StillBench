"""Runs inside the image build. One rule for every project: install the project as editable, then what the project itself declares.

Widest set first (every extra, the test and dev groups, every requirements file). If that cannot be resolved together, or pytest does not
even start with it, only the test and dev parts; then only the test parts; last, the test and dev parts one by one. Nothing is newer than the commit."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

spec = json.load(open(sys.argv[1]))
CLEAN = {**os.environ, "UV_CACHE_DIR": "/ctx/cache", "UV_NO_CONFIG": "1", "UV_LINK_MODE": "copy", "UV_HTTP_TIMEOUT": "120", "UV_PYTHON_DOWNLOADS": "never"}
FORCED = ("SETUPTOOLS_SCM_PRETEND_VERSION", "PBR_VERSION", "PDM_BUILD_SCM_VERSION", "UV_DYNAMIC_VERSIONING_BYPASS", "POETRY_DYNAMIC_VERSIONING_BYPASS")
env = {**CLEAN, **{k: spec["version"] for k in FORCED}}  # the copied files have no git tags to read a version from
PY = "/opt/venv/bin/python"
OURS = r"pypi\.org|pythonhosted\.org|github\.com|githubusercontent\.com"
BROKEN = (r"(?i)error sending request|tunnel|dns error|resolve (host|proxy)|timed out|connection (was )?(reset|refused|closed|aborted)|failed to connect|could not connect|server error|gnutls|handshake"
          r"|\b(TLS|SSL)\b|returned error: (429|5\d\d)|\b(429|50[0234])\b|early EOF|unexpected (EOF|disconnect)|RPC failed|hung up")
BUSY = r"(?i)(response|returned error:|HTTP[^\n]{0,40}?|status[^\n]{0,40}?)\s*\(?(429|50[0234])\b"  # what the hosts say when they are overloaded, and our gate when it cannot reach them


def ours(rows):
    """After several failures that look like the network: is it really, or does the project ask for something that cannot be had?"""
    if any(re.search(BUSY, x) for x in rows):
        return True
    for url in ("https://pypi.org/simple/pip/", "https://files.pythonhosted.org/", "https://github.com/pypa/pip/info/refs?service=git-upload-pack"):
        try:
            urllib.request.urlopen(url, timeout=60).close()
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                return True
        except OSError:
            return True
    return False


def uv(*args):
    for wait in (15, 45, None):
        try:
            p = subprocess.run(["uv", *args], env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
            code, out = p.returncode, p.stdout
        except subprocess.TimeoutExpired:
            code, out = "timeout", "error: took longer than 15 minutes"
        print("$ uv", " ".join(args)[:900], "->", code, flush=True)
        if not code:
            return True, out
        print(out[-2500:], flush=True)
        rows = out.splitlines()
        near = [y for i, x in enumerate(rows) if re.search(OURS, x) and re.search(BROKEN, "\n".join(rows[i:i + 5])) for y in rows[i:i + 5]]
        if not near and code != "timeout" or code == "timeout" and wait == 45:
            return False, out
        if wait is None:
            if ours(near):
                sys.exit("OUR-NETWORK-FAILED")  # never a reason to drop a bug or to install less
            return False, out
        time.sleep(wait)


def install(*what):
    global env
    args = ("pip", "install", "-q", "--python", PY, "--exclude-newer", spec["date"], *what)
    ok, out = uv(*args)
    if not ok and "does not match given version" in out and env is not CLEAN and FORCED[0] in env:  # the version meant for the project reached a package built from source
        env = {**CLEAN, **{f"{FORCED[0]}_FOR_{re.sub(r'[-_.]+', '_', p['name']).upper()}": spec["version"] for p in spec["projects"] if p["name"]}}
        ok, out = uv(*args)
    return ok and of_that_day()


def installed():
    code = ("import json,importlib.metadata as m;"
            "print(json.dumps([[d.metadata['Name'], json.loads(d.read_text('direct_url.json') or '{}'), d.metadata.get_all('Provides-Extra') or []] for d in m.distributions()]))")
    return json.loads(subprocess.run([PY, "-I", "-c", code], capture_output=True, text=True, check=True).stdout)


def git(*a, cwd=None):
    for wait in (15, 45, None):
        p = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if not p.returncode:
            return p.stdout.strip()
        print("$ git", *a, "->", p.returncode, p.stderr[-600:], flush=True)
        if not re.search(BROKEN, p.stderr):
            return None
        if wait is None:
            if ours(p.stderr.splitlines()):
                sys.exit("OUR-NETWORK-FAILED")
            return None
        time.sleep(wait)


def of_that_day(remove=False):
    """--exclude-newer does not reach packages taken straight from git: put each back to its repository's last commit before the date.
    A package that cannot be put back, or whose age is unknown, makes the install fail; with remove, it is taken out instead."""
    def cannot(name):
        return remove and uv("pip", "uninstall", "-q", "--python", PY, name)[0]
    limit = int(spec["timestamp"])
    for again in (False, True):
        late = []
        for name, url, _ in installed():
            if "archive_info" in url and not url["url"].startswith("file:"):
                print("UNDATED", name, url["url"], flush=True)
                if not cannot(name):
                    return False
                continue
            if "vcs_info" not in url:
                continue
            here, commit = "/tmp/_git", url["vcs_info"]["commit_id"]
            shutil.rmtree(here, ignore_errors=True)
            if git("clone", "-q", "--filter=tree:0", "--no-checkout", url["url"], here) is None:
                if not cannot(name):
                    return False
                continue
            git("fetch", "-q", "--filter=tree:0", "origin", commit, cwd=here)
            when = git("show", "-s", "--format=%ct", commit, cwd=here)
            if when and int(when) <= limit:
                continue
            want = url["vcs_info"].get("requested_revision")
            old = git("rev-list", "-1", "--first-parent", f"--before={limit}", f"origin/{want}" if want else "origin/HEAD", cwd=here)
            print("GIT-PACKAGE", name, url["url"], commit, when, "newer than the commit; the last one before it is", old, flush=True)
            if not old or again:
                if not cannot(name):
                    return False
                continue
            late.append((name, f"{name} @ git+{url['url']}@{old}" + (f"#subdirectory={url['subdirectory']}" if url.get("subdirectory") else "")))
        shutil.rmtree("/tmp/_git", ignore_errors=True)
        if not late:
            return True
        for name, that_day in late:
            if not uv("pip", "install", "-q", "--python", PY, "--exclude-newer", spec["date"], "--no-deps", that_day)[0] and not cannot(name):
                return False
    return True


kept = None


def with_only(projects):
    """An empty environment with these projects in it."""
    for x in os.scandir("/opt/venv"):  # the folder itself belongs to root's /opt, so empty it instead of replacing it
        shutil.rmtree(x.path) if x.is_dir(follow_symlinks=False) else os.remove(x.path)
    assert uv("venv", "-q", "--allow-existing", "--python", "/usr/local/bin/python3", "/opt/venv")[0]
    return install(*[x for p in projects for x in ("-e", "/work/" + p["dir"])], "pytest")


def fresh():
    """All projects together; if that fails, one is added at a time, those that hold the changed code first, and one that does not fit is left out.
    Each changed source file needs at least one project around it."""
    global kept
    if kept is None and with_only(spec["projects"]):
        kept = spec["projects"]
        return
    if kept is None:
        kept = []
        rank = lambda p: min((n.index(p["dir"]) for n in spec["needs"] if p["dir"] in n), default=99)
        for p in sorted(spec["projects"], key=lambda p: (rank(p), -len(p["dir"]))) if len(spec["projects"]) > 1 else ():
            if with_only([*kept, p]):
                kept.append(p)
        print("PROJECTS", [p["dir"] or "." for p in kept], "of", [p["dir"] or "." for p in spec["projects"]], flush=True)
        if not all(any(p["dir"] in need for p in kept) for need in spec["needs"]):
            sys.exit("PROJECT-DOES-NOT-INSTALL")
    if not with_only(kept):
        sys.exit("PROJECT-DOES-NOT-INSTALL")


def pytest_starts():
    p = subprocess.run([PY, "-m", "pytest", "--help"], cwd="/tmp", capture_output=True, text=True)
    if p.returncode:
        print("PYTEST-DOES-NOT-START", (p.stdout + p.stderr)[-600:], flush=True)
    return p.returncode == 0


def norm(x):
    return re.sub(r"[-_.]+", "-", x).lower()


def parts(level):
    """What to install at a level, as lists of command-line arguments that belong together."""
    names = {"all": ("test", "dev", "other"), "dev": ("test", "dev"), "test": ("test",)}[level]
    out = []
    for p in kept:
        e = [x for x in have.get(("file:///work/" + p["dir"]).rstrip("/"), []) if norm(x) in {norm(y) for y in p["asked"]} or kind(x) in names]
        out += [("-e", f"/work/{p['dir']}[{','.join(e)}]")] if e else []
    for n in names:
        out += [("-e", d) for d in spec["siblings"].get(n, [])] + [(r,) for r in spec["requirements"].get(n, [])]
        out += [("-r", "/work/" + f) for f in spec["requirement_files"].get(n, [])]
    return out


def kind(extra):
    return "test" if re.fullmatch(spec["testy"], norm(extra)) else "dev" if re.fullmatch(spec["devy"], norm(extra)) else "other"


missing, used = [], None
fresh()
have = {url["url"].rstrip("/"): extras for _, url, extras in installed() if url.get("url", "").startswith("file:")}  # extras each project really offers
for level in ("all", "dev", "test"):
    if used is None:
        if level != "all":
            fresh()
        if parts(level) and install(*[x for p in parts(level) for x in p], "pytest") and pytest_starts():
            used = level
if used is None:
    used = "one by one"
    fresh()
    for p in parts("dev"):
        if not install(*p):
            missing.append(" ".join(p))
            if not of_that_day(remove=True):
                sys.exit("PROJECT-DOES-NOT-INSTALL: a package newer than the commit cannot be put back")
    pytest_starts()
print("LEVEL", used, "MISSING", json.dumps(missing), flush=True)
json.dump({"level": used, "missing": missing}, open("/opt/venv/not-installed.json", "w"))
