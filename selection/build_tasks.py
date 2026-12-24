"""Round 2: build and validate one bug in Docker, following RULES.md section 3. No model is called here; walk.py goes through the list.

Round 1's builder with these changes: a run that is late, killed for memory or does not end drops the bug at once instead of being done again,
the commit before the fix is found before the judges are asked, and every target test must be one that the judges were shown.
"""
import gzip
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from pip._vendor.packaging.specifiers import SpecifierSet
from pip._vendor.packaging.version import InvalidVersion, Version

import count_pool as cp

HERE = Path(__file__).parent.resolve()
RECIPE = HERE / "docker"
WORK = Path(os.environ.get("PILOT_WORK", "C:/Users/USER/AppData/Local/Temp/claude/s/076959559411/scratchpad/pt"))
DOCKER = os.environ.get("PILOT_DOCKER", "C:/Users/USER/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe")
# Only GitHub, PyPI and Docker Hub may be used: the other usual places are made unreachable while an image is built.
BLOCKED = [x for h in ("static.rust-lang.org", "index.crates.io", "static.crates.io", "crates.io", "registry.npmjs.org", "registry.yarnpkg.com", "nodejs.org",
                       "deb.debian.org", "huggingface.co", "download.pytorch.org", "conda.anaconda.org", "playwright.azureedge.net", "cdn.playwright.dev")
           for x in ("--add-host", f"{h}:127.0.0.1")]
SEED, WANT, LEAST, PER_REPO, HOURS, SUITE_SECONDS, REPEATS = 20261223, 40, 30, 3, 8, 600, 3
PYTHONS = ["3.13", "3.12", "3.11", "3.10", "3.14"]
CONFIG = r"(^|/)(\.?pytest\.(ini|toml)|pyproject\.toml|tox\.ini|setup\.cfg)$"
AUTO = r"(^|/)(site|user)customize(\.py|/__init__\.py)$|^(src/)?_?pytest(\.py|/__init__\.py)$|\.pth$|\.(egg|dist)-info/entry_points\.txt$"  # files that Python loads by itself, or that would take pytest's place
OVERLAY = cp.TEST.pattern + "|" + CONFIG + "|" + AUTO
RUNS, BUILDS, QUIET = threading.Semaphore(7), threading.Semaphore(5), threading.Lock()
LOCK = threading.Lock()


class Reject(Exception):
    """The bug fails a rule. args: short reason, details."""


def say(*a):
    with LOCK:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def sh(cmd, timeout=600, check=True, **kw):
    p = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=timeout, **kw)
    if check and p.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))[:300]}\n{p.stderr.decode('utf-8', 'replace')[-1500:]}")
    return p


def git(repo_dir, *a, **kw):
    return sh(["git", "-C", repo_dir, "-c", "core.autocrlf=false", "-c", "core.longpaths=true", "-c", "core.quotepath=false", *a],
              env={**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}, **kw).stdout


def text(b):
    return b.decode("utf-8", "replace")


# ---------------------------------------------------------------- source: the commit before the fix, the fix, the real tests

def fetch(name, merge, commits):
    d = WORK / "git" / f"{re.sub(r'[^A-Za-z0-9]', '_', name)}_{merge[:12]}"  # one per bug: a later shallow fetch can cut off an earlier bug's parents
    if not (d / "HEAD").exists():
        sh(["git", "init", "-q", "--bare", d])
        (d / "info").mkdir(exist_ok=True)
        (d / "info/attributes").write_text("* -export-ignore -export-subst -filter -ident -text\n")
    if subprocess.run(["git", "-C", str(d), "rev-parse", "-q", "--verify", f"refs/keep/{merge}"], capture_output=True).returncode:
        for i in range(3):
            try:
                git(d, "fetch", "-q", "--no-tags", f"--depth={commits + 2}", f"https://github.com/{name}.git", f"+{merge}:refs/keep/{merge}", timeout=1500)
                break
            except (RuntimeError, subprocess.TimeoutExpired):
                if i == 2:
                    raise
                time.sleep(10)
    return d


def find_base(d, merge, commits, pr_files, size, complete):
    """The commit before the fix. A squash or merge commit has it as its parent; after a rebase merge it lies as many commits back as the PR had.
    Both are tried, and the one whose difference to the merged commit is closest in size to the PR is taken."""
    best = None
    for k in dict.fromkeys([1, commits]):
        try:
            base = text(git(d, "rev-parse", "-q", "--verify", f"{merge}~{k}")).strip()
        except RuntimeError:
            continue
        got = {x for x in text(git(d, "diff", "--name-only", "-z", "-M", base, merge)).split("\0") if x}
        lines = [x.split("\t")[:2] for x in text(git(d, "diff", "--numstat", "-M", base, merge)).splitlines()]
        off = abs(sum(int(a) + int(r) for a, r in lines if a != "-") - size) if complete else 0
        if got and (got <= pr_files if complete else pr_files <= got) and off <= max(10, size // 5) and (best is None or off < best[0]):
            best = off, base
    if best is None:
        raise Reject("0 the merged commit does not match the PR")
    return best[1]


def tar_of(d, commit):
    return tarfile.open(fileobj=io.BytesIO(git(d, "archive", "--format=tar", commit, timeout=900)))


# ---------------------------------------------------------------- how to install and test, read from the project's own files

def norm(x):
    return re.sub(r"[-_.]+", "-", x).lower()


def toml(read, path):
    try:
        return tomllib.loads(read(path) or "")
    except tomllib.TOMLDecodeError:
        return {}


def parents(path):
    parts = path.split("/")[:-1]
    return ["/".join(parts[:i]) for i in range(len(parts), -1, -1)]


def at(d, f):
    return f"{d}/{f}" if d else f


def project_dirs(files, read, path):
    """Folders around a file that hold a project, nearest first. Folders of test data are not projects."""
    out = []
    for d in parents(path):
        if cp.TEST.search(at(d, "x.txt")):
            continue
        py = toml(read, at(d, "pyproject.toml")) if at(d, "pyproject.toml") in files else {}
        if "project" in py or "poetry" in py.get("tool", {}) or at(d, "setup.py") in files \
                or (at(d, "setup.cfg") in files and re.search(r"^\[metadata\]", read(at(d, "setup.cfg")), re.M)):
            out.append(d)
    return out


def poetry_req(name, spec):
    v = spec if isinstance(spec, str) else spec.get("version", "*") if isinstance(spec, dict) else "*"
    if isinstance(spec, dict) and ({"path", "git", "url"} & set(spec)):
        return None
    out = []
    for c in filter(None, (x.strip() for x in v.split(","))):
        m = re.fullmatch(r"\^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?\S*", c)
        if m:
            a, b, p = (int(x or 0) for x in m.groups())
            top = f"{a + 1}" if a else f"0.{b + 1}" if b or not m[3] else f"0.0.{p + 1}"
            out += [f">={c[1:].strip()}", f"<{top}"]
        elif c.startswith("~") and not c.startswith("~="):
            out.append("~=" + (c[1:].strip() if c.count(".") > 1 else c[1:].strip() + ".0"))
        elif c != "*":
            out.append(c if re.match(r"[<>=!~]", c) else "==" + c)
    extras = f"[{','.join(spec['extras'])}]" if isinstance(spec, dict) and spec.get("extras") else ""
    return name + extras + ",".join(out)


TESTY, DEVY = r"(unit-?)?tests?|testing|tests?-.*|.*-tests?", r"dev|develop|development|all|full"


def groups_of(py):
    raw = {norm(k): v for k, v in py.get("dependency-groups", {}).items()}

    def grp(g, seen=()):
        out = []
        for x in raw.get(g, []):
            out += (grp(norm(x["include-group"]), (*seen, g)) if norm(x.get("include-group", "")) not in seen else []) if isinstance(x, dict) else [x]
        return out
    got = {g: grp(g) for g in raw}
    poetry = py.get("tool", {}).get("poetry", {})
    for g, v in [*((k, v.get("dependencies", {})) for k, v in poetry.get("group", {}).items()), ("dev", poetry.get("dev-dependencies", {}))]:
        got.setdefault(norm(g), []).extend(filter(None, (poetry_req(k, s) for k, s in v.items() if k != "python")))
    return got


def plan(old, read_old, files, read, sources, tests):
    """Which projects to install, with which extras, and which pytest calls make up the PR's tests and the full suite."""
    dirs = sorted({d for f in sources + tests for d in project_dirs(old, read_old, f)})
    needs = [n for n in (project_dirs(old, read_old, f) for f in sources) if n]
    if not needs:
        raise Reject("1 no installable project around the changed code")
    projects, reqs, req_files = [], defaultdict(list), defaultdict(list)
    for d in dirs:
        py = toml(read_old, at(d, "pyproject.toml")) if at(d, "pyproject.toml") in old else {}
        poetry = py.get("tool", {}).get("poetry", {})
        cfg = re.search(r"^name\s*=\s*(\S+)", read_old(at(d, "setup.cfg")), re.M) if at(d, "setup.cfg") in old else None
        setup = re.search(r"\bname\s*=\s*[\"']([\w.-]+)[\"']", read_old(at(d, "setup.py"))) if at(d, "setup.py") in old else None
        name = py.get("project", {}).get("name") or poetry.get("name") or (cfg and cfg[1]) or (setup and setup[1]) or ""
        projects.append({"dir": d, "name": name, "asked": [],
                         "python": py.get("project", {}).get("requires-python") or (cfg_py[1].strip() if (cfg_py := re.search(
                             r"^python_requires\s*=\s*(.+)", read_old(at(d, "setup.cfg")), re.M) if at(d, "setup.cfg") in old else None) else None)
                         or ((m := re.search(r"python_requires\s*=\s*[\"']([^\"']+)", read_old(at(d, "setup.py")))) and m[1] if at(d, "setup.py") in old else None)})
    above_tests = {p for f in tests for p in parents(f)} - {*dirs, ""}  # requirement files kept next to the tests
    for f in sorted(old):
        if re.fullmatch(r"requirements?[\w.-]*\.txt", f.rsplit("/", 1)[-1]) and "/" in f and f.rsplit("/", 1)[0] in above_tests:
            req_files["test"].append(f)
    for d in dict.fromkeys([*dirs, ""]):
        if at(d, "pyproject.toml") in old:
            for g, r in groups_of(toml(read_old, at(d, "pyproject.toml"))).items():
                if re.fullmatch(f"{TESTY}|dev", g):
                    reqs["dev" if g == "dev" else "test"] += r
        for f in sorted(old):
            where = f.rsplit("/", 1)[0] if "/" in f else ""
            stem = f.rsplit("/", 1)[-1][:-4].lower()
            usual = where in {d, at(d, "tests"), at(d, "test"), at(d, "requirements"), at(d, "tests/requirements")}
            if f.endswith(".txt") and (usual or parents(f)[1:2] == [d]) and ("require" in stem or usual and where.endswith("requirements")):
                word = re.sub(r"requirements?|^[-_.]+|[-_.]+$", "", re.sub(r"^requirements?[-_.]?|[-_.]?requirements?$", "", stem))
                g = "test" if re.fullmatch(TESTY, norm(word)) or re.search(r"(^|/)tests?(/requirements)?$", where) else "dev" if re.fullmatch(DEVY, norm(word)) else "other"
                if f not in [x for v in req_files.values() for x in v] and (usual or g != "other"):
                    req_files[g].append(f)
        if not reqs["test"] and not reqs["dev"] and not req_files["test"] and not req_files["dev"] and at(d, "tox.ini") in old:
            m = re.search(r"^\[testenv\]\n(.*?)(?=^\[|\Z)", read_old(at(d, "tox.ini")), re.S | re.M)
            m = m and re.search(r"^deps\s*=[ \t]*(.*?)(?=^\S|\Z)", m[1], re.S | re.M)
            reqs["test"] += [x.strip() for x in m[1].splitlines() if re.match(r"\s*[A-Za-z][\w.-]*\s*(\[[\w,-]+\])?\s*([<>=!~].*)?$", x)] if m else []
    # a requirement on the project itself only asks for extras; one on a sibling package means the copy in this repo
    own, siblings, rest, locals_ = {norm(p["name"]): p for p in projects}, {}, defaultdict(list), defaultdict(list)
    for f in sorted(old):
        if f.endswith("pyproject.toml") and (n := toml(read_old, f).get("project", {}).get("name")):
            siblings.setdefault(norm(n), f[:-15])
    for g, r in [(g, r) for g in list(reqs) for r in dict.fromkeys(reqs[g])]:
        m = re.match(r"([\w.-]+)\s*(?:\[([\w\s,.-]*)\])?", r)
        if not m:
            continue
        n, extras = norm(m[1]), [x.strip() for x in (m[2] or "").split(",") if x.strip()]
        if n in own:
            own[n]["asked"] += [e for e in extras if e not in own[n]["asked"]]
        elif n in siblings:
            locals_[g].append("/work/" + siblings[n] + (f"[{','.join(extras)}]" if extras else ""))
        else:
            rest[g].append(r)

    def config(d):
        """(has pytest settings, testpaths, python_files) of a folder"""
        for f in ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml", "tox.ini", "setup.cfg"):
            if at(d, f) not in files:
                continue
            if f.endswith(".toml"):
                t = toml(read, at(d, f))
                t = t.get("tool", {}).get("pytest") if f == "pyproject.toml" else t.get("pytest", t)
                if t is None:
                    continue
                t = t.get("ini_options", t)
                pf = t.get("python_files", [])
                return True, bool(t.get("testpaths")), pf.split() if isinstance(pf, str) else pf
            m = re.search(r"^\[(tool:)?pytest\]\n(.*?)(?=^\[|\Z)", read(at(d, f)), re.S | re.M)
            if m or f in ("pytest.ini", ".pytest.ini"):
                body = m[2] if m else ""
                pf = re.search(r"^python_files\s*=[ \t]*(.*?)(?=^\S|\Z)", body, re.S | re.M)
                return True, bool(re.search(r"^testpaths\s*=", body, re.M)), pf[1].split() if pf else []
        return False, False, []

    def root_of(f):
        for d in parents(f):
            if config(d)[0]:
                return d
        return next(iter(project_dirs(files, read, f)), "")

    def runnable(f):
        pats = config(root_of(f))[2] or ["test_*.py", "*_test.py"]
        base = f.rsplit("/", 1)[-1]
        return f.endswith(".py") and base != "conftest.py" and any(re.fullmatch(re.escape(p.rsplit("/", 1)[-1]).replace(r"\*", ".*").replace(r"\?", "."), base) for p in pats)
    def top_of(f, r):
        """The part of the full suite that a test file stands for: the nearest project of its own below the folder pytest starts in,
        because several projects' tests cannot always be loaded in one run; without one, the first folder."""
        inner = next((d for d in project_dirs(files, read, f) if d != r and d.startswith(r + "/" if r else "")), None)
        rel = (inner or f)[len(r) + 1 if r else 0:]
        return rel if inner else rel.split("/")[0] if "/" in rel else "."
    roots = defaultdict(lambda: ([], []))
    for f in tests:
        r = root_of(f)
        if runnable(f):
            roots[r][0].append(f[len(r) + 1:] if r else f)
        roots[r][1].append(top_of(f, r))
    pr_runs = [{"cwd": r, "args": sorted(a)} for r, (a, _) in sorted(roots.items()) if a]
    suite = [{"cwd": r, "args": [] if config(r)[1] or "." in tops else sorted(set(tops))} for r, (_, tops) in sorted(roots.items())]
    return {"projects": projects, "needs": needs, "requirements": rest, "siblings": locals_, "requirement_files": req_files, "testy": TESTY, "devy": DEVY}, pr_runs, suite, any(not runnable(f) for f in tests)


def released(name, before):
    """Last version on PyPI before the commit, for projects that read their version from git tags."""
    for wait in (5, 30, None):
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{norm(name)}/json", timeout=30) as r:
                d = json.load(r)["releases"]
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "1.0.0"
            if wait is None:
                raise
        except (OSError, ValueError):
            if wait is None:
                raise
        time.sleep(wait)
    out = []
    for v, fs in d.items():
        try:
            if fs and min(f["upload_time_iso_8601"] for f in fs) < before:
                out.append(Version(v))
        except InvalidVersion:
            pass
    return str(max([v for v in out if not v.is_prerelease] or out, default="1.0.0"))


# ---------------------------------------------------------------- Docker

def base_image(py):
    tag = f"pilot-base:{py}"
    with BASE_LOCKS[py]:
        if sh([DOCKER, "image", "inspect", tag], check=False).returncode:
            sh([DOCKER, "build", "-q", "-t", tag, "--build-arg", f"PY={py}", "-f", RECIPE / "base.Dockerfile", RECIPE], timeout=1800)
    return tag


BASE_LOCKS = defaultdict(threading.Lock)


def proxy():
    """The address of the gate that lets builds reach only GitHub and PyPI; started when needed. Its log lists every host asked for."""
    with PROXY_LOCK:
        name = "pilot-proxy"
        if text(sh([DOCKER, "inspect", "-f", "{{.State.Running}}", name], check=False).stdout).strip() != "true":
            sh([DOCKER, "rm", "-f", name], check=False)
            sh([DOCKER, "create", "--name", name, "--init", base_image("3.13"), "/usr/local/bin/python3", "/tmp/proxy.py"])
            sh([DOCKER, "cp", RECIPE / "proxy.py", f"{name}:/tmp/proxy.py"])
            sh([DOCKER, "start", name])
            time.sleep(2)
        ip = text(sh([DOCKER, "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", name]).stdout).strip()
    return [x for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy") for x in ("--build-arg", f"{k}=http://{ip}:8899")]


PROXY_LOCK = threading.Lock()


def build(job, ctx, spec):
    wanted = [p["python"] for p in spec["projects"] if p["python"]]

    def fits(py):
        try:
            return all(SpecifierSet(re.sub(r"\^\s*([\d.]+)", r">=\1", w)).contains(py + ".9") for w in wanted)
        except ValueError:
            return True
    tries = [p for p in PYTHONS if fits(p)][:2]
    log = ""
    for py in tries:
        base, gate = base_image(py), proxy()
        with BUILDS:
            start = time.time()
            try:
                p = sh([DOCKER, "build", "--progress=plain", "--no-cache", *gate, "-t", job["image"], "--build-arg", f"BASE={base}", *BLOCKED, "-f", RECIPE / "task.Dockerfile", ctx], check=False, timeout=7200)
                out, code = text(p.stdout + p.stderr), p.returncode
            except subprocess.TimeoutExpired:
                raise Reject("1 the install takes more than two hours", {"python": py})
        log += f"===== Python {py}\n{out}\n"
        job["build_seconds"] = round(time.time() - start)
        if code == 0:
            (job["dir"] / "build.log").write_text(log, encoding="utf-8")
            missing = sh([DOCKER, "run", "--rm", "--network", "none", job["image"], "cat", "/opt/venv/not-installed.json"], timeout=300).stdout
            missing = json.loads(missing)
            job.update(python=py, install_level=missing["level"], not_installed=missing["missing"])
            return
        if not re.search(r"PROJECT-DOES-NOT-INSTALL", re.sub(r".*sys\.exit\(.*", "", out)):
            raise RuntimeError("docker build failed for a reason of its own:\n" + out[-1500:])
    (job["dir"] / "build.log").write_text(log, encoding="utf-8")
    err = [x.strip() for x in log.splitlines() if re.search(r"(?i)error|because|×|├|╰|not found", x) and "did not complete" not in x and "$ uv" not in x][:12]
    raise Reject("1 the project does not install", {"tried": tries, "why": " | ".join(err)[:900]})


def inspect_image(job, d, base, sources):
    """The image holds one commit with exactly the old files, and no second copy of the changed files."""
    out = text(sh([DOCKER, "run", "--rm", "--network", "none", job["image"], "sh", "-c",
                   "git log --oneline --all | wc -l; git -c core.quotepath=false ls-tree -r HEAD"], timeout=300).stdout).splitlines()
    theirs = [x for x in text(git(d, "ls-tree", "-r", base)).splitlines() if not x.startswith("160000")]
    if out[0].strip() != "1" or sorted(out[1:]) != sorted(theirs):
        diff = set(out[1:]) ^ set(theirs)
        raise RuntimeError(f"image does not hold exactly the old files: {out[0]} commits, {len(diff)} differences, {sorted(diff)[:4]}")
    tails = []
    for f in sources:
        home = max((p["dir"] for p in job["spec"]["projects"] if not p["dir"] or f.startswith(p["dir"] + "/")), key=len, default="")
        tail = re.sub(r"^(src|lib)/", "", f[len(home) + 1:] if home else f)
        if tail not in ("setup.py", "docs/conf.py", "doc/conf.py"):
            tails.append(tail)
    find = " ; ".join(f"find / -xdev \\( -path /proc -o -path /work -o -path /sys \\) -prune -o -path '*/{t}' -print" for t in tails if "'" not in t)
    copies = [] if not tails else text(sh([DOCKER, "run", "--rm", "--network", "none", "--user", "root", job["image"], "sh", "-c", find], timeout=300).stdout).split()
    dists = text(sh([DOCKER, "run", "--rm", "--network", "none", "--user", "root", job["image"], "sh", "-c",
                     "find / -xdev \\( -path /proc -o -path /sys -o -path /work \\) -prune -o -name '*.dist-info' -type d -print"], timeout=300).stdout).split()
    own = {norm(p["name"]) for p in job["spec"]["projects"]}
    twice = [x for x in dists if norm(x.rsplit("/", 1)[-1].rsplit("-", 1)[0].removesuffix(".dist")) in own
             and "/opt/venv/" not in x]
    if copies or twice:
        raise Reject("6 another copy of the library is in the image", {"copies": copies[:5] + twice[:5]})


def check(job, label, patch, parts, targets=None, keep=None, stop_early=False, messages=False, again=True):
    """The checker in a fresh container without network. Used for validation here and for the models' patches later.
    For an answer in the exam (again=True), a run that was killed for memory or ran out of time is done again with few other containers at work: up to twice when killed, once when late.
    While tasks are being chosen (again=False) nothing is done again: the bug is out."""
    r = check_once(job, label, patch, parts, targets, keep, stop_early, messages)
    if not again:
        return r
    for n in (1, 2):
        killed, late = "true" in r["container"] or any(p.get("killed") for p in r["parts"].values()), any(p["timeout"] for p in r["parts"].values())
        if not killed and not (late and n == 1):
            break
        with QUIET:
            for _ in range(3):
                RUNS.acquire()
            try:
                r = {**check_once(job, f"{label}-again{n}", patch, parts, targets, keep, stop_early, messages), "again": n}
            finally:
                RUNS.release(3)
    return r


def check_once(job, label, patch, parts, targets, keep, stop_early, messages):
    g = job["work"] / "runs" / label / "grade"
    shutil.rmtree(g.parent, ignore_errors=True)
    g.mkdir(parents=True)
    for f in ("check.py", "run_tests.py"):
        shutil.copy(RECIPE / f, g / f)
    shutil.copy(job["dir"] / "overlay.tar", g / "overlay.tar")
    (g / "patch.diff").write_bytes(patch)
    (g / "job.json").write_text(json.dumps({"overlay_re": OVERLAY, "overlay_files": job["overlay_files"], "parts": parts, "targets": targets, "keep": keep,
                                            "stop_early": stop_early, "messages": messages}), encoding="utf-8")
    with RUNS:
        cid = text(sh([DOCKER, "create", "--network", "none", "--cpus", "2", "--memory", "4g", "--memory-swap", "4g", "--pids-limit", "4096", "--init",
                       job["image"], "/usr/local/bin/python3", "/grade/check.py"]).stdout).strip()
        try:
            sh([DOCKER, "cp", g, f"{cid}:/grade"])
            limit = sum(p["seconds"] for p in parts) + 180
            try:
                p = sh([DOCKER, "start", "-a", cid], timeout=limit, check=False)
                err = text(p.stdout + p.stderr)[-1500:]
            except subprocess.TimeoutExpired:
                sh([DOCKER, "kill", cid], check=False)
                err = "container did not stop in time"
            oom = text(sh([DOCKER, "inspect", "-f", "{{.State.OOMKilled}} {{.State.ExitCode}}", cid]).stdout).strip()
            out = g.parent / "out"
            sh([DOCKER, "cp", f"{cid}:/tmp/_pilot_out", out], check=False)
        finally:
            sh([DOCKER, "rm", "-f", cid], check=False)
    keep_raw(job, label, out)
    f = out / "result.json"
    if not f.exists():
        if "true" in oom or "in time" in err:
            return {"parts": {p["name"]: {"tests": {}, "broken_files": [], "finished": False, "started": False, "killed": "true" in oom, "timeout": "in time" in err, "codes": [oom], "seconds": limit} for p in parts},
                    "verdict": "tests did not finish", "container": oom}
        raise RuntimeError(f"checker gave no result ({oom}): {err}")
    return {**json.loads(f.read_text(encoding="utf-8")), "container": oom}


def keep_raw(job, label, out):
    """Raw output of every run is kept, compressed."""
    d = job["dir"] / "runs"
    d.mkdir(exist_ok=True)
    if out.exists():
        with tarfile.open(d / f"{label}.tar.gz", "w:gz") as t:
            t.add(out, arcname=label)


# ---------------------------------------------------------------- one bug

def inside(test, broken):
    """Whether a test belongs to a file or folder that could not be loaded."""
    broken = re.sub(r"(^|/|::)__init__\.py$", r"\1", broken)
    return test == broken or broken in ("", ".") or test.startswith(broken if broken.endswith(("::", "/")) else (broken + "::", broken + "/"))


def ended(r):
    """Raises Reject if a run did not get to its end. Says why."""
    for name, p in r["parts"].items():
        what = "the full suite" if name == "suite" else "the PR's tests"
        if p["finished"]:
            continue
        if p["timeout"]:
            raise Reject(f"4 {what} take{'s' if name == 'suite' else ''} more than 10 minutes")
        if p["killed"] or "true" in r["container"]:
            raise Reject(f"4 {what} need{'s' if name == 'suite' else ''} more than 4 GB of memory", {"codes": p["codes"], "container": r["container"]})
        raise Reject(f"4 {what} do{'es' if name == 'suite' else ''} not run to the end", {"codes": p["codes"], "started": p["started"], "container": r["container"]})


def same(runs, part, want):
    """Tests with this outcome in every run. A test in a file that could not even be loaded counts as failing."""
    ids = set().union(*(r["parts"][part]["tests"] for r in runs))

    def state(r, t):
        p = r["parts"][part]
        return p["tests"].get(t) or ("F" if any(inside(t, b) for b in p["broken_files"]) else None)
    return {t for t in ids if all(state(r, t) == want for r in runs)}


def settle_source(bug, log):
    """What can be settled before anything is built: the commits, the issue, rule 5 on a full diff. Raises Reject."""
    name, number = bug["repo"], bug["pr"]
    raw = json.loads(cp.saved(bug["key"], number).read_text(encoding="utf-8"))
    merge, commits = raw["pr"]["mergeCommit"]["oid"], max(1, len(raw["pr"]["commits"]["nodes"]))
    listed = {f["filename"] for f in raw["files"]}
    d = fetch(name, merge, commits)
    base = find_base(d, merge, commits, listed, sum(f["additions"] + f["deletions"] for f in raw["files"]), raw["pr"]["files"]["totalCount"] == len(listed))
    stamp = int(text(git(d, "log", "-1", "--format=%ct", base)).strip())
    date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))
    log.update(base=base, merge=merge, base_date=date)
    issue = min(raw["pr"]["closingIssuesReferences"]["nodes"], key=lambda i: i["number"])
    changed = [x for x in text(git(d, "diff", "--name-only", "-z", "--no-renames", base, merge)).split("\0") if x]
    sources = [f for f in changed if f.endswith(".py") and not cp.TEST.search(f)]
    if bug["no_patch"]:  # rule 5 again, now with the full diff from git
        lines = {x.strip() for x in (issue["body"] or "").splitlines()}
        added = [x[1:].strip() for x in text(git(d, "diff", "--no-renames", base, merge, "--", "*.py")).splitlines() if x.startswith("+") and not x.startswith("+++")]
        if any(len(a) >= 25 and any(a in y for y in lines) for a in added):
            raise Reject("5b issue contains a line the PR adds (seen in git)")
    return {"raw": raw, "merge": merge, "d": d, "base": base, "stamp": stamp, "date": date, "issue": issue, "changed": changed, "sources": sources}


def tag(folder):
    return "round2-task:" + re.sub(r"[^a-z0-9_.-]", "-", folder.name.lower())


def validate(bug, folder, log, judged=None):
    """Raises Reject, or returns the finished task. judged: says whether a target test was on the judges' list (rule 10)."""
    name, number = bug["repo"], bug["pr"]
    raw, merge, d, base, stamp, date, issue, changed, sources = settle_source(bug, log).values()
    job = {"dir": folder, "work": WORK / "t" / folder.name, "image": tag(folder)}
    shutil.rmtree(job["work"], ignore_errors=True)
    ctx = job["work"] / "ctx"
    ctx.mkdir(parents=True)
    before_tar = git(d, "archive", "--format=tar", base, timeout=900)
    (ctx / "base.tar").write_bytes(before_tar)
    old, after = tarfile.open(fileobj=io.BytesIO(before_tar)), tar_of(d, merge)
    base_files, members = ({m.name: m for m in t.getmembers() if not m.isdir()} for t in (old, after))

    def reader(t, names):
        def read(path):
            m = names.get(path)
            f = m and m.isfile() and t.extractfile(m)
            return f.read().decode("utf-8", "replace") if f else ""
        return read
    tests = [f for f in changed if cp.TEST.search(f) and f in members]
    job["overlay_files"] = sorted(f for f in members if re.search(OVERLAY, f))
    with tarfile.open(folder / "overlay.tar", "w") as t:
        for f in job["overlay_files"]:
            m = members[f]
            t.addfile(m, after.extractfile(m) if m.isfile() else None)
    kept = [f for f in changed if not re.search(OVERLAY, f)]
    gold = git(d, "--literal-pathspecs", "diff", "--binary", "--full-index", "--no-renames", base, merge, "--", *kept) if kept else b""
    (folder / "gold.patch").write_bytes(gold)
    spec, pr_runs, suite, has_data = plan(set(base_files), reader(old, base_files), set(members), reader(after, members), sources, tests)
    main = next((p["name"] for p in spec["projects"] if p["name"]), bug["repo"].split("/")[1])
    spec.update(date=date, timestamp=stamp, version=released(main, date))
    job["spec"] = spec
    (ctx / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    shutil.copy(RECIPE / "install.py", ctx / "install.py")
    build(job, ctx, spec)
    log.update(python=job["python"], install_level=job["install_level"], not_installed=job["not_installed"], build_seconds=job["build_seconds"], version=spec["version"],
               image_id=text(sh([DOCKER, "image", "inspect", "-f", "{{.Id}}", job["image"]]).stdout).strip())
    inspect_image(job, d, base, [f for f in sources if f in base_files])

    A = {"name": "pr", "seconds": SUITE_SECONDS, "runs": pr_runs}
    B = {"name": "suite", "seconds": SUITE_SECONDS, "runs": suite}
    log["pytest"] = {"pr": pr_runs, "suite": suite}
    if pr_runs:  # quick look first: most bugs that fail, fail here
        one, two = check(job, "quick-before", b"", [A], again=False), check(job, "quick-after", gold, [A], again=False)
        fails, passes = same([one], "pr", "F"), {t for t, s in two["parts"]["pr"]["tests"].items() if s == "P"}
        broken = one["parts"]["pr"]["broken_files"]
        hope = {t for t in passes if t in fails or any(inside(t, b) for b in broken)}
        log["quick"] = {"fail_before": len(fails), "files_not_loading_before": len(broken), "pass_after": len(passes), "files_not_loading_after": two["parts"]["pr"]["broken_files"][:5]}
        p1, p2 = one["parts"]["pr"], two["parts"]["pr"]
        for r, q in ((one, p1), (two, p2)):
            if q["tests"] or q["timeout"] or q["killed"]:
                ended(r)
        if passes and not p1["started"]:
            raise Reject("4 pytest does not start before the fix with the PR's test files", {"codes": p1["codes"]})
        if not hope and not has_data:
            if not passes:
                raise Reject("3 no test of the PR passes after the real fix", {"codes": p2["codes"], "pytest_started": p2["started"]})
            raise Reject("2 no test of the PR fails before the fix" if not fails and not broken else "3 tests that fail before still fail after the real fix")
    parts = ([A] if pr_runs else []) + [B]
    first = check(job, "after1", gold, parts, again=False)
    log["suite_seconds"] = first["parts"].get("suite", {}).get("seconds")

    def finished(r):
        ended(r)
        s = r["parts"]["suite"]
        if not any(v == "P" for v in s["tests"].values()):
            raise Reject("4 no test of the full suite passes", {"codes": s["codes"], "container": r["container"]})
    finished(first)
    with ThreadPoolExecutor(5) as p:
        jobs = [p.submit(check, job, f"before{i}", b"", parts, again=False) for i in range(1, REPEATS + 1)] + [p.submit(check, job, f"after{i}", gold, parts, again=False) for i in range(2, REPEATS + 1)]
        rs = [j.result() for j in jobs]
    before, afters = rs[:REPEATS], [first, *rs[REPEATS:]]
    for r in rs:
        finished(r)
    target, source = set(), None
    for part in [p["name"] for p in parts]:
        good = same(afters, part, "P")
        states = [{t: (r["parts"][part]["tests"].get(t) or ("F" if any(inside(t, b) for b in r["parts"][part]["broken_files"]) else None)) for t in good} for r in before]
        found = {t for t in good if all(s[t] == "F" for s in states)}
        if found:
            target, source = found, part
            break
    if not target:
        some = any(same(before, p["name"], "F") or any(r["parts"][p["name"]]["broken_files"] for r in before) for p in parts)
        raise Reject("3 tests that fail before do not pass three times after the real fix" if some else "2 no test fails three times before the fix")
    if judged and (unseen := sorted(t for t in target if not judged(t))):
        raise Reject("10 a target test is not one that the judges were shown", {"tests": unseen[:8], "of": len(target)})
    keeps = {p["name"]: sorted(same(before, p["name"], "P") & same(afters, p["name"], "P")) for p in parts}  # also tests of the PR's files that the suite leaves out
    keep = set().union(*keeps.values())
    parts = [{**p, "seconds": 2 * SUITE_SECONDS} for p in parts]  # an answer is not to fail because a suite of nearly 10 minutes ran a little slower
    loads = {t for t in target if not any(t in r["parts"][source]["tests"] for r in before)}
    targets = {source: sorted(target)}
    with ThreadPoolExecutor(2) as p:
        g, e = p.submit(check, job, "verify-gold", gold, parts, targets, keeps, True, again=False), p.submit(check, job, "verify-empty", b"", parts, targets, keeps, True, again=False)
        g, e = g.result(), e.result()
    if any(p["timeout"] or p.get("killed") for p in g["parts"].values()) or "true" in g["container"]:
        raise Reject("4 the checker does not get to its end with the real fix", {"container": g["container"]})
    log["verify"] = {"gold": g["verdict"], "empty": e["verdict"]}
    log.update(targets=len(target), keep=len(keep), target_part=source, targets_in_files_not_loading_before=len(loads),
               unstable=len(set().union(*(r["parts"]["suite"]["tests"] for r in [*before, *afters])) - keep - same(before, "suite", "F") - same(before, "suite", "S")))
    if g["verdict"] != "pass" or e["verdict"] == "pass":
        lost = [x for r in g["parts"].values() for k in ("targets_not_passing", "keep_not_passing") for x in r.get(k, [])]
        raise Reject("5 the checker does not accept the real fix" if g["verdict"] != "pass" else "5 the checker accepts an empty patch", {"lost": lost[:8]})
    task = {"id": f"{name.replace('/', '__')}-{number}", "repo": name, "pr": number, "issue": issue["number"], "title": issue["title"], "body": issue["body"],
            "issue_opened": issue["createdAt"], "pr_opened": raw["pr"]["createdAt"], "gap_minutes": bug["gap_minutes"], "gap_under_10_min": bug["gap_under_10_min"],
            "base": base, "merge": merge, "base_date": date, "python": job["python"], "image": job["image"], "image_id": log["image_id"],
            "source_files": len(sources), "lines": bug["lines"], "parts": parts, "targets": targets, "keep": keeps, "overlay_files": job["overlay_files"],
            "targets_only_in_files_not_loading_before": len(loads) == len(target), "suite_seconds": log["suite_seconds"]}
    (folder / "task.json").write_text(json.dumps(task, ensure_ascii=False, indent=1), encoding="utf-8")
    return task


def folder_of(bug):
    return f"{re.sub(r'[^A-Za-z0-9]', '-', bug['repo'].split('/')[1])[:24]}-{bug['pr']}"


def attempt(bug, root, judged=None):
    folder = root / folder_of(bug)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    log = {"repo": bug["repo"], "pr": bug["pr"], "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    start = time.time()
    try:
        validate(bug, folder, log, judged)
        log["result"] = "PASS"
    except Reject as e:
        log.update(result=e.args[0], details=e.args[1] if len(e.args) > 1 else None)
    except Exception as e:  # our own failure, never a reason to drop a bug
        log.update(result="ERROR", details=f"{type(e).__name__}: {e}"[-1500:])
    log.update(folder=folder.name, seconds=round(time.time() - start))
    if log["result"] != "PASS":
        sh([DOCKER, "image", "rm", "-f", tag(folder)], check=False)
    shutil.rmtree(WORK / "t" / folder.name, ignore_errors=True)
    return log


def ordered():
    """RULES.md: shuffle the projects as listed in eligible.json, then each project's bugs (sorted by PR number), all from one generator."""
    keys, by, name = json.loads((cp.RAW / "repos.json").read_text(encoding="utf-8")), defaultdict(list), {}
    for k in keys:
        name[json.loads(cp.saved(k).read_text(encoding="utf-8")).get("name")] = k
    for x in map(json.loads, (HERE / "pool_log.jsonl").read_text(encoding="utf-8").splitlines()):
        if not x["failed"]:
            by[name[x["repo"]]].append({**x, "key": name[x["repo"]]})
    rng, order = random.Random(SEED), keys[:]
    rng.shuffle(order)
    out = []
    for k in order:
        bugs = sorted(by.get(k, []), key=lambda x: x["pr"])
        rng.shuffle(bugs)
        if bugs:
            out.append(bugs)
    return out


def recipe():
    h = hashlib.sha256()
    for f in [*sorted(RECIPE.iterdir()), Path(__file__)]:
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def uv_image():
    if sh([DOCKER, "image", "inspect", "pilot-uv"], check=False).returncode:
        sh([DOCKER, "build", "-q", "-t", "pilot-uv", "-f", RECIPE / "uv.Dockerfile", RECIPE], timeout=900)
