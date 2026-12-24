"""RULES.md, rule 9: a bug is out if any target test fails before the fix because it uses a name that the PR has just added and that
stands neither in the issue nor anywhere in the repository before the fix. Decided by code, the same way for every project.

  python -X utf8 rule9/rule9.py <task folder> ...     decide for these tasks and print the reasons
"""
import ast
import io
import json
import re
import shutil
import sys
import tarfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parent.parent.resolve()
sys.path.insert(0, str(ROOT))
import build_tasks as b  # noqa: E402
import count_pool as cp  # noqa: E402

WORD = r"[^\W\d]\w*"
Q = r"[\\'\"`]*"  # a name may be written with quotes, escaped quotes or none
NAME = Q + r"([^\W\d]\w*)"
# What Python, unittest.mock, pytest, pydantic and lazy-loading packages say when a name does not exist.
SAYS = {
    "function or class": [r"cannot import name " + NAME, r"\bname " + NAME + Q + r" is not defined", r"fixture " + NAME + Q + r" not found"],
    "module": [r"No module named " + Q + r"(?:[\w.]+\.)?([^\W\d]\w*)", r"module specification for " + Q + r"(?:[\w.]+\.)?([^\W\d]\w*)", r"No such file or directory: " + Q + r"(?:[^'\"\n]*[/\\])?(\w+)\.py\b"],
    "attribute": [r"has no attribute " + NAME, r"does not have the attribute " + NAME, r"(?m)AttributeError: (?:\w+\.)*" + NAME + Q + "$", r"\bNo \w+ attribute " + NAME,
                  r"object has no field " + NAME, r"False = hasattr\(.*, " + NAME + Q + r"\)"],
    "parameter": [r"[Uu]nexpected keyword arguments?(?:\(s\))?:? " + NAME, r"[Uu]nexpected keyword argument " + NAME, r"[Uu]nexpected field names: \[" + NAME, NAME + Q + r" is an invalid keyword argument",
                  r"no parameter named " + NAME, r"(?m)^(?:E\s+)?(?:\w+\.)*(\w+)\s*\n(?:E\s+)?\s*(?:Extra inputs are not permitted|Unexpected keyword argument|extra fields not permitted)"],
}
TOO_MANY = (r"([\w.<>]+)\(\) takes (?:from \d+ to |at most )?(\d+) positional arguments? but (\d+) (?:positional arguments? \(and \d+ keyword-only arguments?\) )?(?:was|were) given")
NONE_AT_ALL = r"([\w.<>]+)\(\) takes no (?:keyword )?arguments"


def words(text):
    return set(re.findall(WORD, text))


def read(data):
    for mark, code in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(mark):
            return data.decode(code, "ignore")
    return data.decode("utf-8", "ignore")


def all_words(text):
    """Also the words behind an escape: fresh\\_name in markdown, or \\n in a string."""
    out = words(text)
    return out | words(text.replace("\\_", "_")) | words(re.sub(r"\\[nrt]", " ", text)) if "\\" in text else out


def tree(d, commit):
    with tarfile.open(fileobj=io.BytesIO(b.git(d, "archive", "--format=tar", commit, timeout=900))) as t:
        return {m.name: t.extractfile(m).read() for m in t if m.isfile()}


def parameters(source):
    """{function, named as Python names it in errors (f, Class.method, f.<locals>.g): (its parameters by position, all its parameters)}.
    The fields of a class without __init__, those of its bases in the same file first, count as __init__'s, or as __new__'s for a NamedTuple."""
    out, classes = {}, {}

    def fields(name, seen=()):
        own, bases = classes.get(name, ([], []))
        return list(dict.fromkeys([*(y for x in reversed(bases) if x not in seen for y in fields(x, (*seen, name))), *own]))

    def visit(node, before):
        for x in ast.iter_child_nodes(node):
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)):
                place = [p.arg for p in [*x.args.posonlyargs, *x.args.args]]
                out[before + x.name] = place, {*place, *(p.arg for p in x.args.kwonlyargs)}
                visit(x, f"{before}{x.name}.<locals>.")
            elif isinstance(x, ast.ClassDef):
                name = before + x.name
                classes[name] = ([y.target.id for y in x.body if isinstance(y, ast.AnnAssign) and isinstance(y.target, ast.Name) and "ClassVar" not in ast.unparse(y.annotation)],
                                 [ast.unparse(y).split("[")[0].split(".")[-1] for y in x.bases])
                visit(x, name + ".")
            else:
                visit(x, before)
    try:
        visit(ast.parse(source), "")
    except (SyntaxError, ValueError):
        pass
    for name, (_, bases) in classes.items():
        first, method = ("_cls", "__new__") if "NamedTuple" in bases else ("self", "__init__")
        out.setdefault(f"{name}.{method}", ([first, *fields(name)], {first, *fields(name)}))
    return out


def added_parameters(before, after):
    """{function: [(its parameters by position after the fix, those that are new, how many positions it had before)]}, over (old, new) text of every changed file."""
    out = {}
    for old, new in zip(before, after):
        was = parameters(old)
        for k, (place, names) in parameters(new).items():
            had = was.get(k, ([], set()))
            if names - had[1]:
                out.setdefault(k, []).append((place, names - had[1], len(had[0])))
    return out


def missing(errors, source, by_pr, unknown, new_parameters):
    """({name nobody was told about: its kind}, names that the PR added but that stand in the issue or the old repository) in one failure.
    errors: what was reported. source: the test's own lines, read only to see which new parameters a call used."""
    hits, known = {}, set()

    def found(name, kind):
        name = re.sub(r"^_[A-Z]\w*?(?=__)", "", name)  # a private name as Python stores it: _Class__name
        if name in unknown:
            hits.setdefault(name, kind)
        elif name in by_pr:
            known.add(name)
    for kind, patterns in SAYS.items():
        for name in {n for p in patterns for n in re.findall(p, errors)}:
            found(name, kind)

    def function(said):
        """The changed functions that Python can mean by this name. Older Pythons leave the class out: then it must stand in the test's source."""
        ends = lambda x: [v for k, vs in new_parameters.items() if k.endswith("." + x) for v in vs]
        if said in new_parameters:
            return new_parameters[said]
        if said.endswith("__init_subclass__"):  # named after the subclass
            return ends("__init_subclass__")
        if "." in said:
            return ends(said)
        if said.startswith("__"):
            return [v for k, vs in new_parameters.items() if k.endswith("." + said) and re.search(rf"\b{k.split('.')[-2]}\b", source) for v in vs]
        return new_parameters.get(f"{said}.__init__") or ends(f"{said}.__init__")
    for said, most, given in re.findall(TOO_MANY, errors):
        for place, new, had in function(said):
            shift = int(most) - had if had else 0  # positions that lie elsewhere, as the fields of a base class in another file
            for name in place[:max(0, int(given) - shift)]:  # every new parameter that the call fills, also one put in before the old ones
                if name in new:
                    found(name, "parameter")
    for said in re.findall(NONE_AT_ALL, errors):
        for place, new, _ in function(said):
            for name in new:
                if re.search(rf"\b{name}\s*=", source):
                    found(name, "parameter")
            if "keyword" not in errors.split(said + "()", 1)[1][:30]:  # given by position to a class that took nothing
                for name in place[1:2]:
                    found(name, "parameter")
    return hits, known


def split(x):
    """(what was reported, the test's own source lines) of one failure. pytest marks the reported lines with E, except in a plain Python traceback."""
    rows = x["text"].splitlines()
    marked = [r for r in rows if re.match(r"E( |$)", r)]
    plain = not marked or "Traceback (most recent call last)" in x["text"] or "Exception Group" in x["text"]
    return "\n".join(rows if plain else marked) + "\n" + x["printed"], x["text"]


def messages(task, folder):
    """Runs the part that holds the target tests once more on the old code, with the real tests in place, and returns each target's own message."""
    (part, targets), = task["targets"].items()
    parts = [p for p in task["parts"] if p["name"] == part]
    job = {"dir": folder, "work": b.WORK / "t9" / folder.name, "image": task["image_id"], "overlay_files": task["overlay_files"]}
    r = b.check(job, "rule9-before", b"", parts, messages=True)
    shutil.rmtree(job["work"], ignore_errors=True)
    failed, loading = {}, {}
    with tarfile.open(folder / "runs" / ("rule9-before" + (f"-again{r['again']}" if "again" in r else "") + ".tar.gz")) as t:
        for m in sorted((m for m in t.getmembers() if m.name.endswith(".jsonl")), key=lambda m: m.name):
            cwd = parts[0]["runs"][int(re.search(r"(\d+)p?\.jsonl$", m.name)[1])]["cwd"]
            for x in map(json.loads, t.extractfile(m).read().decode("utf-8").splitlines()):
                k = (cwd + "::" if cwd else "") + re.sub(r"\bat 0x[0-9a-fA-F]+", "at 0x", x.get("id") or x.get("collect") or "")
                if "collect" in x:
                    loading[k] = split(x)
                elif x.get("outcome") == "failed":
                    failed.setdefault(k, []).append(split(x))
    out = {}
    for t in targets:
        if t in failed:
            out[t] = ("test ran", *("\n".join(y) for y in zip(*failed[t])))
        else:
            files = [v for k, v in loading.items() if b.inside(t, k)]
            if not files:
                raise RuntimeError(f"target does not fail in this run: {t} ({r['parts'][part]['tests'].get(t)})")
            out[t] = ("file does not load", *files[0])
    return out


def decide(folder):
    folder = Path(folder)
    t = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    d = b.fetch(t["repo"], t["merge"], 1)
    before, after = tree(d, t["base"]), tree(d, t["merge"])
    in_repo = set().union(*(all_words(read(v)) for v in before.values()), *(words(re.sub(r"\W", " ", k)) for k in before))
    in_issue = all_words(t["title"] + "\n" + (t["body"] or ""))
    changed = [f for f in after if not cp.TEST.search(f) and after[f] != before.get(f)]
    by_pr = set()
    for f in changed:
        old_lines = set(read(before.get(f, b"")).splitlines())
        by_pr |= words("\n".join(x for x in read(after[f]).splitlines() if x not in old_lines))
        if f not in before:
            by_pr |= words(re.sub(r"\W", " ", f))
    py = [f for f in changed if f.endswith(".py")]
    new_parameters = added_parameters([before.get(f, b"") for f in py], [after[f] for f in py])
    unknown = by_pr - in_repo - in_issue
    in_tests = set().union(*(words(read(after[f])) for f in after if cp.TEST.search(f) and after[f] != before.get(f)))
    out, kinds, known, first = {}, Counter(), Counter(), Counter()
    for test, (stage, text, source) in messages(t, folder).items():
        hits, seen = missing(text, source, by_pr, unknown, new_parameters)
        for name in seen:
            known[f"{name} ({'issue' if name in in_issue else 'repo'})"] += 1
        kinds["name nobody was told about" if hits else stage if stage != "test ran" else "wrong behaviour"] += 1
        kinds["(file does not load)"] += stage != "test ran"
        e = [x[1:].strip() for x in text.splitlines() if re.match(r"E  ", x)]
        first[(e[-1] if stage != "test ran" and e else e[0] if e else text.strip()[-150:])[:170]] += 1
        for k, v in hits.items():
            out.setdefault(k, {"kind": v, "targets": 0})["targets"] += 1
    r = {"folder": folder.name, "id": t["id"], "image_id": t["image_id"], "out": bool(out), "names": out, "targets": sum(len(v) for v in t["targets"].values()),
         "why": {k: v for k, v in kinds.items() if v}, "other_new_names_in_tests": sorted(unknown & in_tests - set(out)), "new_but_known_names": dict(known), "first_messages": first.most_common(5), "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (folder / "rule9.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return r


if __name__ == "__main__":
    for x in sys.argv[1:]:
        print(json.dumps(decide(x), ensure_ascii=False)[:1500], flush=True)
