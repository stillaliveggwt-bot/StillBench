"""Runs as root inside a container of a task image: looks for lines and names of the fix, or of its tests, in every file, also inside archives, compiled Python files and git."""
import gzip
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile

job = json.load(sys.stdin)
answer = {f: {k: {x.encode() for x in v} for k, v in d.items()} for f, d in job["files"].items()}
new_lines, new_names = set().union(*(d["new_lines"] for d in answer.values())), set().union(*(d["new_names"] for d in answer.values()))
found, everyday, unread, files = {}, set(), [], 0
all_names = set().union(*(d["all_names"] for d in answer.values()))


def look(path, data, depth=0):
    """Is this a copy of a changed file as it is after the fix? It is, if it holds something new and half of the whole file, or two and a third of what is new."""
    if new_names and (path.split("!")[-1].endswith((".pyc", ".so")) or b"\0" in data[:4096]):
        kind, here = "names", {x for x in new_names if x in data}  # searched as they stand: in compiled files a name can touch the next letter
        hit = here
        here = {x for x in all_names if x in data} if hit else here
    else:
        kind, here = "lines", {x.strip() for x in data.split(b"\n")}
        hit = here & new_lines
    if hit:
        for f, d in answer.items():
            new, whole = here & d["new_" + kind], here & d["all_" + kind]
            if new and (len(whole) >= max(3, len(d["all_" + kind]) / 2) or len(new) >= max(2, len(d["new_" + kind]) / 3) or path.startswith("git:")):
                found.setdefault(path, {})[f] = [kind, len(new), len(d["new_" + kind]), len(whole), len(d["all_" + kind])]
        if path not in found and kind == "lines":
            everyday.update(x.decode("utf-8", "replace") for x in hit)
    if depth < 2:
        try:
            if data[:2] == b"\x1f\x8b":
                look(path + "!gz", gzip.decompress(data), depth + 1)
            elif data[:4] == b"PK\x03\x04":
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for n in z.namelist():
                        look(f"{path}!{n}", z.read(n), depth + 1)
            elif data[257:262] == b"ustar":
                with tarfile.open(fileobj=io.BytesIO(data)) as t:
                    for m in t:
                        if m.isfile():
                            look(f"{path}!{m.name}", t.extractfile(m).read(), depth + 1)
        except Exception:
            pass  # not really an archive


for top, dirs, fs in os.walk("/"):
    dirs[:] = [d for d in dirs if os.path.join(top, d) not in ("/proc", "/sys", "/dev") and not os.path.islink(os.path.join(top, d))]
    for f in fs:
        p = os.path.join(top, f)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        try:
            files += 1
            if os.path.getsize(p) > 400_000_000:
                unread.append(p)
                continue
            with open(p, "rb") as h:
                look(p, h.read())
        except OSError:
            unread.append(p)
g = lambda *a, **k: subprocess.run(["git", "-c", "safe.directory=*", "-C", "/work", *a], capture_output=True, check=True, **k).stdout
every = g("cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
reached = {x.split()[0] for x in g("rev-list", "--objects", "--all", "--no-object-names").splitlines()}
for o in every:
    look(f"git:{o.decode()}", g("cat-file", "-p", o.decode())) if o not in reached else None
print(json.dumps({"files": files, "unread": unread, "commits": len(g("rev-list", "--all").split()), "remotes": len(g("remote").split()), "stash_or_notes": len(g("for-each-ref").splitlines()),
                  "objects_outside_the_commit": sum(o not in reached for o in every), "found": found, "everyday": sorted(everyday)[:30]}))
