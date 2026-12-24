```python
#!/usr/bin/env python3
"""Independent recounter for a coding benchmark under RULE A and RULE B."""

from __future__ import annotations

import json
import math
import posixpath
import re
import statistics
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_MANIFEST_KEYS = (
    "round",
    "number",
    "model",
    "task_id",
    "task",
    "check1",
    "check2",
    "patch",
)
VALID_ROUNDS = {1, 2, 3}
VALID_MODELS = {"X", "Y"}
VALID_PARTS = {"pr", "suite"}
VALID_STATUSES = {"P", "F", "S"}

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
TEST_LINE_RE = re.compile(
    r"^(?P<prefix>.*\[)(?P<filepath>[^:\[\]]+):(?P<start>\d+)(?:-(?P<end>\d+))?\]$"
)
BRACKET_RE = re.compile(r"\[([^\[\]]+)\]$")

SINGLE_CHAR_ESCAPES = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    "\\": 0x5C,
    '"': 0x22,
}


@dataclass
class FileDiff:
    old_path: str | None = None
    new_path: str | None = None
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False
    is_renamed: bool = False
    corrupt: bool = False
    deleted_old_lines: set[int] = field(default_factory=set)
    insertions: list[tuple[int, int]] = field(default_factory=list)
    hunk_count: int = 0

    def map_range(self, start: int, end: int) -> tuple[bool, int | None, str]:
        if self.corrupt:
            return False, None, "patch diff for file is malformed"
        if self.is_binary:
            return False, None, "file is binary in patch"
        if self.is_deleted:
            return False, None, "file is deleted by patch"
        if self.is_new:
            return False, None, "file is newly created by patch"
        if self.is_renamed or self.old_path != self.new_path:
            return False, None, "file is renamed by patch"
        if self.hunk_count == 0:
            return False, None, "patch has no line hunks for file"

        hit_del = sorted(ln for ln in self.deleted_old_lines if start <= ln <= end)
        if hit_del:
            return (
                False,
                None,
                f"numbered line(s) deleted/modified by patch: {hit_del}",
            )

        hit_ins = sorted(
            {
                before_old
                for before_old, cnt in self.insertions
                if cnt > 0 and start < before_old <= end
            }
        )
        if hit_ins:
            return (
                False,
                None,
                f"lines inserted inside numbered range before old line(s): {hit_ins}",
            )

        del_before = sum(1 for ln in self.deleted_old_lines if ln < start)
        ins_before = sum(
            cnt for before_old, cnt in self.insertions if before_old <= start
        )
        shift = ins_before - del_before
        if start + shift < 1:
            return False, None, f"invalid shifted line number {start + shift}"
        return True, shift, f"shift {shift:+d}"


def resolve_path(path_str: str, manifest_dir: Path) -> Path:
    p = Path(path_str)
    if p.is_absolute():
        return p
    candidate = manifest_dir / p
    if candidate.exists():
        return candidate
    return p


def normalize_rel_path(path_str: str) -> str:
    p = path_str.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p:
        return ""
    norm = posixpath.normpath(p)
    return "" if norm == "." else norm


def unescape_git_quoted(quoted: str) -> str:
    inner = quoted[1:-1]
    out = bytearray()
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt in SINGLE_CHAR_ESCAPES:
                out.append(SINGLE_CHAR_ESCAPES[nxt])
                i += 2
            elif "0" <= nxt <= "7":
                j = i + 1
                while j < n and j < i + 4 and "0" <= inner[j] <= "7":
                    j += 1
                out.append(int(inner[i + 1 : j], 8) & 0xFF)
                i = j
            else:
                out.extend(nxt.encode("utf-8"))
                i += 2
        else:
            out.extend(ch.encode("utf-8"))
            i += 1
    return out.decode("utf-8", errors="replace")


def scan_quoted_token(text: str, start: int = 0) -> tuple[str, int]:
    """Read a C-quoted string starting at text[start] == '\"'."""
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == '"':
            return unescape_git_quoted(text[start : i + 1]), i + 1
        i += 1
    return unescape_git_quoted(text[start:] + '"'), n


def parse_header_path(raw: str, prefix: str | None) -> str | None:
    if raw == "/dev/null" or raw.startswith("/dev/null\t"):
        return None
    if raw.startswith('"'):
        path, _ = scan_quoted_token(raw, 0)
    else:
        path = raw.split("\t", 1)[0]
    if prefix and path.startswith(prefix):
        path = path[len(prefix) :]
    return normalize_rel_path(path)


def parse_diff_git_line(line: str) -> tuple[str | None, str | None]:
    rest = line[len("diff --git ") :]
    if '"' in rest:
        if rest.startswith('"'):
            tok1, idx = scan_quoted_token(rest, 0)
            while idx < len(rest) and rest[idx] == " ":
                idx += 1
            if idx < len(rest) and rest[idx] == '"':
                tok2, _ = scan_quoted_token(rest, idx)
            else:
                tok2 = rest[idx:]
        else:
            split_idx = rest.find(' "')
            if split_idx != -1:
                tok1 = rest[:split_idx]
                tok2, _ = scan_quoted_token(rest, split_idx + 1)
            else:
                parts = rest.split(" ", 1)
                tok1 = parts[0]
                tok2 = parts[1] if len(parts) > 1 else ""
        old_p = tok1[2:] if tok1.startswith("a/") else tok1
        new_p = tok2[2:] if tok2.startswith("b/") else tok2
        return normalize_rel_path(old_p), normalize_rel_path(new_p)

    # Unquoted paths: handle spaces cleanly when old_path == new_path.
    n = len(rest)
    if n % 2 == 1:
        mid = n // 2
        if (
            rest[mid] == " "
            and rest[:mid].startswith("a/")
            and rest[mid + 1 :].startswith("b/")
            and rest[2:mid] == rest[mid + 3 :]
        ):
            p = normalize_rel_path(rest[2:mid])
            return p, p

    if rest.startswith("a/") and rest.count(" b/") == 1:
        left, right = rest.split(" b/", 1)
        return normalize_rel_path(left[2:]), normalize_rel_path(right)

    parts = rest.split(" ", 1)
    if len(parts) == 2:
        left, right = parts
        old_p = left[2:] if left.startswith("a/") else left
        new_p = right[2:] if right.startswith("b/") else right
        return normalize_rel_path(old_p), normalize_rel_path(new_p)
    return None, None


def parse_patch(
    patch_path: Path, ctx: str, problems: list[str]
) -> dict[str, list[FileDiff]]:
    try:
        with open(
            patch_path, "r", encoding="utf-8", errors="replace", newline="\n"
        ) as f:
            content = f.read()
    except OSError as exc:
        problems.append(f"{ctx}: failed to read patch '{patch_path}': {exc}")
        return {}

    raw_lines = content.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in raw_lines]

    parsed_files: list[FileDiff] = []
    cur: FileDiff | None = None
    state = "IDLE"
    old_cur = 0
    new_cur = 0
    old_rem = 0
    new_rem = 0
    cum_delta = 0
    prev_hunk_old_end = 0
    warned_preamble = False
    warned_trailing = False

    def finalize_cur() -> None:
        nonlocal cur
        if cur is not None:
            parsed_files.append(cur)
            cur = None

    def start_new_file(old_p: str | None, new_p: str | None) -> None:
        nonlocal cur, state, cum_delta, prev_hunk_old_end
        finalize_cur()
        cur = FileDiff(old_path=old_p, new_path=new_p)
        state = "HEADER"
        cum_delta = 0
        prev_hunk_old_end = 0

    def start_hunk(line_no: int, line: str) -> None:
        nonlocal state, old_cur, new_cur, old_rem, new_rem, prev_hunk_old_end
        assert cur is not None
        m = HUNK_HEADER_RE.match(line)
        if not m:
            cur.corrupt = True
            problems.append(
                f"{ctx}: malformed hunk header at patch line {line_no}: {line!r}"
            )
            state = "BETWEEN_HUNKS"
            return

        old_start = int(m.group(1))
        old_count = int(m.group(2)) if m.group(2) is not None else 1
        new_start = int(m.group(3))
        new_count = int(m.group(4)) if m.group(4) is not None else 1

        hunk_old_cur = old_start if old_count > 0 else old_start + 1
        hunk_new_cur = new_start if new_count > 0 else new_start + 1

        if cur.hunk_count > 0 and hunk_old_cur < prev_hunk_old_end:
            cur.corrupt = True
            problems.append(
                f"{ctx}: overlapping or out-of-order hunk in '{cur.old_path or cur.new_path}' "
                f"at patch line {line_no}: {line!r}"
            )

        if old_count > 0 and new_count > 0:
            expected_delta = new_start - old_start
        elif old_count == 0 and new_count > 0:
            expected_delta = new_start - (old_start + 1)
        elif old_count > 0 and new_count == 0:
            expected_delta = (new_start + 1) - old_start
        else:
            expected_delta = cum_delta

        if expected_delta != cum_delta:
            cur.corrupt = True
            problems.append(
                f"{ctx}: hunk offset mismatch in '{cur.old_path or cur.new_path}' "
                f"at patch line {line_no} (expected delta {cum_delta:+d}, got {expected_delta:+d})"
            )

        old_cur = hunk_old_cur
        new_cur = hunk_new_cur
        old_rem = old_count
        new_rem = new_count
        prev_hunk_old_end = hunk_old_cur + old_count
        cur.hunk_count += 1
        state = "HUNK" if (old_rem > 0 or new_rem > 0) else "BETWEEN_HUNKS"

    for idx, line in enumerate(lines, start=1):
        reprocess = True
        while reprocess:
            reprocess = False

            if state == "HUNK":
                assert cur is not None
                if line.startswith(" "):
                    old_rem -= 1
                    new_rem -= 1
                    old_cur += 1
                    new_cur += 1
                elif line == "" and old_rem > 0 and new_rem > 0:
                    old_rem -= 1
                    new_rem -= 1
                    old_cur += 1
                    new_cur += 1
                elif line.startswith("-"):
                    cur.deleted_old_lines.add(old_cur)
                    old_rem -= 1
                    old_cur += 1
                    cum_delta -= 1
                elif line.startswith("+"):
                    cur.insertions.append((old_cur, 1))
                    new_rem -= 1
                    new_cur += 1
                    cum_delta += 1
                elif line.startswith("\\"):
                    pass
                else:
                    cur.corrupt = True
                    problems.append(
                        f"{ctx}: unexpected line inside hunk for '{cur.old_path or cur.new_path}' "
                        f"at patch line {idx} (remaining old={old_rem}, new={new_rem})"
                    )
                    state = "BETWEEN_HUNKS"
                    reprocess = True
                    continue

                if old_rem < 0 or new_rem < 0:
                    cur.corrupt = True
                    problems.append(
                        f"{ctx}: hunk line count exceeded for '{cur.old_path or cur.new_path}' "
                        f"at patch line {idx}"
                    )
                    state = "BETWEEN_HUNKS"
                elif old_rem == 0 and new_rem == 0:
                    state = "BETWEEN_HUNKS"
                continue

            if state == "BINARY":
                if line.startswith("diff --git "):
                    old_p, new_p = parse_diff_git_line(line)
                    start_new_file(old_p, new_p)
                elif line.startswith("diff --cc ") or line.startswith(
                    "diff --combined "
                ):
                    problems.append(
                        f"{ctx}: unsupported combined diff header at patch line {idx}"
                    )
                    start_new_file(None, None)
                    assert cur is not None
                    cur.corrupt = True
                continue

            if state == "IDLE":
                if line.startswith("diff --git "):
                    old_p, new_p = parse_diff_git_line(line)
                    start_new_file(old_p, new_p)
                elif line.startswith("diff --cc ") or line.startswith(
                    "diff --combined "
                ):
                    problems.append(
                        f"{ctx}: unsupported combined diff header at patch line {idx}"
                    )
                    start_new_file(None, None)
                    assert cur is not None
                    cur.corrupt = True
                elif line.startswith("--- "):
                    problems.append(
                        f"{ctx}: patch starts with '--- ' without 'diff --git' header at line {idx}"
                    )
                    old_p = parse_header_path(line[4:], "a/")
                    start_new_file(old_p, None)
                    if old_p is None and cur is not None:
                        cur.is_new = True
                elif line == "":
                    pass
                else:
                    if not warned_preamble:
                        problems.append(
                            f"{ctx}: unexpected text before first diff header at patch line {idx}: {line[:80]!r}"
                        )
                        warned_preamble = True
                continue

            if state == "HEADER":
                assert cur is not None
                if line.startswith("diff --git "):
                    old_p, new_p = parse_diff_git_line(line)
                    start_new_file(old_p, new_p)
                elif line.startswith("diff --cc ") or line.startswith(
                    "diff --combined "
                ):
                    problems.append(
                        f"{ctx}: unsupported combined diff header at patch line {idx}"
                    )
                    start_new_file(None, None)
                    assert cur is not None
                    cur.corrupt = True
                elif line.startswith("new file mode "):
                    cur.is_new = True
                elif line.startswith("deleted file mode "):
                    cur.is_deleted = True
                elif line.startswith("rename from "):
                    cur.is_renamed = True
                    cur.old_path = parse_header_path(line[len("rename from ") :], None)
                elif line.startswith("rename to "):
                    cur.is_renamed = True
                    cur.new_path = parse_header_path(line[len("rename to ") :], None)
                elif line.startswith("copy from "):
                    cur.is_new = True
                elif line.startswith("copy to "):
                    cur.is_new = True
                    cur.new_path = parse_header_path(line[len("copy to ") :], None)
                elif line == "GIT binary patch" or (
                    line.startswith("Binary files ") and line.endswith(" differ")
                ):
                    cur.is_binary = True
                    state = "BINARY"
                elif line.startswith("--- "):
                    old_p = parse_header_path(line[4:], "a/")
                    if old_p is None:
                        cur.is_new = True
                        cur.old_path = None
                    else:
                        cur.old_path = old_p
                elif line.startswith("+++ "):
                    new_p = parse_header_path(line[4:], "b/")
                    if new_p is None:
                        cur.is_deleted = True
                        cur.new_path = None
                    else:
                        cur.new_path = new_p
                elif line.startswith("@@ "):
                    start_hunk(idx, line)
                elif line.startswith(
                    (
                        "index ",
                        "old mode ",
                        "new mode ",
                        "similarity index ",
                        "dissimilarity index ",
                        "mode ",
                    )
                ) or line == "":
                    pass
                else:
                    problems.append(
                        f"{ctx}: unrecognized diff header line at patch line {idx}: {line[:80]!r}"
                    )
                continue

            if state == "BETWEEN_HUNKS":
                assert cur is not None
                if line.startswith("\\"):
                    pass
                elif line.startswith("@@ "):
                    start_hunk(idx, line)
                elif line.startswith("diff --git "):
                    old_p, new_p = parse_diff_git_line(line)
                    start_new_file(old_p, new_p)
                elif line.startswith("diff --cc ") or line.startswith(
                    "diff --combined "
                ):
                    problems.append(
                        f"{ctx}: unsupported combined diff header at patch line {idx}"
                    )
                    start_new_file(None, None)
                    assert cur is not None
                    cur.corrupt = True
                elif line.startswith("--- "):
                    old_p = parse_header_path(line[4:], "a/")
                    start_new_file(old_p, None)
                    if old_p is None and cur is not None:
                        cur.is_new = True
                elif line == "":
                    pass
                else:
                    if not warned_trailing:
                        problems.append(
                            f"{ctx}: unexpected line outside hunk at patch line {idx}: {line[:80]!r}"
                        )
                        warned_trailing = True
                continue

    if state == "HUNK" and cur is not None:
        cur.corrupt = True
        problems.append(
            f"{ctx}: truncated hunk at EOF for '{cur.old_path or cur.new_path}' "
            f"(remaining old={old_rem}, new={new_rem})"
        )
    finalize_cur()

    by_path: dict[str, list[FileDiff]] = {}
    for fd in parsed_files:
        key = fd.old_path if fd.old_path is not None else fd.new_path
        if not key:
            problems.append(f"{ctx}: patch section has no identifiable file path")
            continue
        by_path.setdefault(key, []).append(fd)

    for key, fds in by_path.items():
        if len(fds) > 1:
            problems.append(
                f"{ctx}: file '{key}' appears {len(fds)} times in patch"
            )
    return by_path


def load_task_file(
    task_path: Path, ctx: str, problems: list[str]
) -> tuple[bool, dict[str, list[str]], dict[str, list[str]]]:
    try:
        with open(task_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        problems.append(f"{ctx}: failed to load task '{task_path}': {exc}")
        return False, {}, {}

    if not isinstance(data, dict):
        problems.append(f"{ctx}: task '{task_path}' root is not a JSON object")
        return False, {}, {}

    valid = True
    parsed: dict[str, dict[str, list[str]]] = {"targets": {}, "keep": {}}
    for field_name in ("targets", "keep"):
        section = data.get(field_name)
        if not isinstance(section, dict):
            problems.append(
                f"{ctx}: task '{task_path}' missing or non-object '{field_name}'"
            )
            valid = False
            continue
        for part, tests in section.items():
            if part not in VALID_PARTS:
                problems.append(
                    f"{ctx}: task '{task_path}' has unexpected part '{part}' in '{field_name}'"
                )
            if not isinstance(tests, list) or not all(
                isinstance(t, str) for t in tests
            ):
                problems.append(
                    f"{ctx}: task '{task_path}' {field_name}[{part!r}] is not a list of strings"
                )
                valid = False
                continue
            deduped: list[str] = []
            seen: set[str] = set()
            for t in tests:
                if t in seen:
                    problems.append(
                        f"{ctx}: duplicate test id {t!r} in task {field_name}[{part!r}]"
                    )
                else:
                    seen.add(t)
                    deduped.append(t)
            parsed[field_name][part] = deduped

    for part in set(parsed["targets"]) & set(parsed["keep"]):
        overlap = set(parsed["targets"][part]) & set(parsed["keep"][part])
        if overlap:
            problems.append(
                f"{ctx}: test id(s) appear in both targets and keep for part '{part}': {sorted(overlap)}"
            )

    total_targets = sum(len(v) for v in parsed["targets"].values())
    if valid and total_targets == 0:
        problems.append(f"{ctx}: task '{task_path}' has 0 target tests")

    return valid, parsed["targets"], parsed["keep"]


def load_check_archive(
    archive_path: Path, check_name: str, ctx: str, problems: list[str]
) -> tuple[bool, dict[str, dict[str, str]]]:
    try:
        with tarfile.open(archive_path, "r:gz") as tf:
            members = tf.getmembers()
            matches = [
                m for m in members if m.isfile() and m.name.endswith("/result.json")
            ]
            chosen = None
            if len(matches) == 1:
                chosen = matches[0]
            elif len(matches) > 1:
                names = sorted(m.name for m in matches)
                problems.append(
                    f"{ctx}: {check_name} '{archive_path}' has {len(matches)} files ending in '/result.json': {names}"
                )
                chosen = sorted(matches, key=lambda m: m.name)[0]
            else:
                fallback = [
                    m for m in members if m.isfile() and m.name == "result.json"
                ]
                if len(fallback) == 1:
                    problems.append(
                        f"{ctx}: {check_name} '{archive_path}' has 'result.json' at archive root (no leading '/')"
                    )
                    chosen = fallback[0]
                else:
                    problems.append(
                        f"{ctx}: {check_name} '{archive_path}' has no file ending in '/result.json'"
                    )
                    return False, {}

            extracted = tf.extractfile(chosen)
            if extracted is None:
                problems.append(
                    f"{ctx}: {check_name} '{archive_path}' could not extract '{chosen.name}'"
                )
                return False, {}
            raw_bytes = extracted.read()
    except (OSError, tarfile.TarError) as exc:
        problems.append(
            f"{ctx}: failed to read {check_name} archive '{archive_path}': {exc}"
        )
        return False, {}

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        problems.append(
            f"{ctx}: invalid JSON in {check_name} '{archive_path}': {exc}"
        )
        return False, {}

    if not isinstance(data, dict) or not isinstance(data.get("parts"), dict):
        problems.append(
            f"{ctx}: {check_name} '{archive_path}' missing 'parts' object"
        )
        return False, {}

    result_parts: dict[str, dict[str, str]] = {}
    for part, part_obj in data["parts"].items():
        if not isinstance(part_obj, dict) or not isinstance(
            part_obj.get("tests"), dict
        ):
            problems.append(
                f"{ctx}: {check_name} '{archive_path}' parts[{part!r}] missing 'tests' object"
            )
            continue
        tests_map: dict[str, str] = {}
        bad_codes: set[str] = set()
        for tid, code in part_obj["tests"].items():
            if not isinstance(tid, str):
                problems.append(
                    f"{ctx}: {check_name} parts[{part!r}] has non-string test id {tid!r}"
                )
                continue
            code_str = code if isinstance(code, str) else repr(code)
            if code_str not in VALID_STATUSES:
                bad_codes.add(code_str)
            tests_map[tid] = code_str
        if bad_codes:
            problems.append(
                f"{ctx}: {check_name} parts[{part!r}] has unexpected status code(s): {sorted(bad_codes)}"
            )
        result_parts[part] = tests_map

    return True, result_parts


def evaluate_rule_a_check(
    check_valid: bool,
    task_valid: bool,
    targets: dict[str, list[str]],
    keep: dict[str, list[str]],
    check_parts: dict[str, dict[str, str]],
) -> tuple[bool, dict[tuple[str, str, str], str]]:
    statuses: dict[tuple[str, str, str], str] = {}
    all_pass = check_valid and task_valid
    for role, mapping in (("target", targets), ("keep", keep)):
        for part, tids in mapping.items():
            part_tests = check_parts.get(part, {})
            for tid in tids:
                code = part_tests.get(tid, "absent")
                statuses[(role, part, tid)] = code
                if code != "P":
                    all_pass = False
    return all_pass, statuses


def evaluate_rule_b_check(
    check_valid: bool,
    task_valid: bool,
    targets: dict[str, list[str]],
    keep: dict[str, list[str]],
    check_parts: dict[str, dict[str, str]],
    patch_files: dict[str, list[FileDiff]],
    check_name: str,
    ctx: str,
    problems: list[str],
) -> tuple[bool, list[str], list[str]]:
    """Return (passed, failure_reasons, shift_descriptions)."""
    if not task_valid:
        return False, ["task definition is invalid"], []
    if not check_valid:
        return False, [f"{check_name} archive/result.json is invalid"], []

    failures: list[str] = []
    shifts: list[str] = []

    # Condition 1: every target test is "P"
    for part, tids in targets.items():
        part_tests = check_parts.get(part, {})
        for tid in tids:
            code = part_tests.get(tid, "absent")
            if code != "P":
                failures.append(
                    f"target test {part}:{tid} is {code} in {check_name}"
                )

    # Conditions 2, 3, 4: every non-"P" keep test must be absent, shifted, and "P" at shifted id
    for part, tids in keep.items():
        part_tests = check_parts.get(part, {})
        for tid in tids:
            code = part_tests.get(tid, "absent")
            if code == "P":
                continue
            if code != "absent":
                failures.append(
                    f"keep test {part}:{tid} is {code} (not absent) in {check_name}"
                )
                continue

            m = TEST_LINE_RE.match(tid)
            if not m:
                bm = BRACKET_RE.search(tid)
                if bm:
                    inside = bm.group(1)
                    for pf in patch_files:
                        if f"{pf}:" in inside:
                            problems.append(
                                f"{ctx}: absent keep test {tid!r} contains patched file '{pf}:' "
                                f"inside brackets in non-standard format"
                            )
                            break
                failures.append(
                    f"absent keep test {part}:{tid} has no [file:line] id"
                )
                continue

            prefix = m.group("prefix")
            filepath = m.group("filepath")
            start = int(m.group("start"))
            end_str = m.group("end")
            end = int(end_str) if end_str is not None else None
            range_end = end if end is not None else start

            if start < 1 or range_end < start:
                problems.append(
                    f"{ctx}: invalid line range in test id {tid!r}"
                )
                failures.append(
                    f"absent keep test {part}:{tid} has invalid line range"
                )
                continue

            norm_fp = normalize_rel_path(filepath)
            file_diffs = patch_files.get(norm_fp)
            if not file_diffs:
                suffix_hits = [
                    pf for pf in patch_files if pf.endswith("/" + norm_fp)
                ]
                if suffix_hits:
                    problems.append(
                        f"{ctx}: absent keep test {tid!r} file '{norm_fp}' did not match patch "
                        f"exactly, but matched suffix of {suffix_hits}"
                    )
                failures.append(
                    f"absent keep test {part}:{tid} file '{filepath}' not changed by patch"
                )
                continue

            cur_start, cur_end = start, range_end
            mapped_ok = True
            fail_msg = ""
            for fd in file_diffs:
                ok, step_shift, reason = fd.map_range(cur_start, cur_end)
                if not ok or step_shift is None:
                    mapped_ok = False
                    fail_msg = reason
                    break
                cur_start += step_shift
                cur_end += step_shift

            if not mapped_ok:
                failures.append(
                    f"absent keep test {part}:{tid} lines not untouched/shiftable ({fail_msg})"
                )
                continue

            total_shift = cur_start - start
            if total_shift == 0:
                failures.append(
                    f"absent keep test {part}:{tid} numbered lines did not shift (net shift 0)"
                )
                continue

            if end is not None:
                shifted_tid = f"{prefix}{filepath}:{cur_start}-{cur_end}]"
            else:
                shifted_tid = f"{prefix}{filepath}:{cur_start}]"

            shifted_code = part_tests.get(shifted_tid, "absent")
            if shifted_code == "P":
                shifts.append(
                    f"{part}:{tid} -> {shifted_tid} (shift {total_shift:+d})"
                )
            else:
                failures.append(
                    f"shifted keep test {part}:{shifted_tid} (from {tid}, shift {total_shift:+d}) "
                    f"is {shifted_code} in {check_name}"
                )

    return len(failures) == 0, failures, shifts


def tango_paired_ci(
    n10: int, n01: int, n: int, alpha: float = 0.05
) -> tuple[float | None, float | None]:
    """Tango (1998) asymptotic score CI for paired binomial difference (p_X - p_Y)."""
    if n <= 0:
        return None, None
    z = statistics.NormalDist().inv_cdf(1.0 - alpha / 2.0)
    d_hat = (n10 - n01) / n

    def score_z(delta: float) -> float:
        a = 2.0 * n
        b = -(n10 + n01) + (2.0 * n - n10 + n01) * delta
        c = -n01 * delta * (1.0 - delta)
        disc = max(0.0, b * b - 4.0 * a * c)
        q = (-b + math.sqrt(disc)) / (2.0 * a)
        var = n * (2.0 * q + delta * (1.0 - delta))
        if var <= 0.0:
            return math.inf if delta < d_hat else -math.inf
        return (n10 - n01 - n * delta) / math.sqrt(var)

    if n01 == n:
        lo = -1.0
    else:
        left, right = -1.0, d_hat
        for _ in range(80):
            mid = (left + right) / 2.0
            if score_z(mid) > z:
                left = mid
            else:
                right = mid
        lo = (left + right) / 2.0

    if n10 == n:
        hi = 1.0
    else:
        left, right = d_hat, 1.0
        for _ in range(80):
            mid = (left + right) / 2.0
            if score_z(mid) < -z:
                right = mid
            else:
                left = mid
        hi = (left + right) / 2.0

    return lo, hi


def compute_paired_difference(
    round1_outcomes: dict[str, dict[str, bool]],
    rule_label: str,
    problems: list[str],
) -> dict[str, Any]:
    method = (
        "Tango (1998) asymptotic score 95% confidence interval "
        "for paired binomial proportions"
    )
    both_pass = 0
    x_only = 0
    y_only = 0
    neither = 0

    for task_id in sorted(round1_outcomes):
        outcomes = round1_outcomes[task_id]
        if "X" not in outcomes or "Y" not in outcomes:
            problems.append(
                f"Round 1 task '{task_id}' missing model outcome for paired difference ({rule_label})"
            )
            continue
        x_pass = outcomes["X"]
        y_pass = outcomes["Y"]
        if x_pass and y_pass:
            both_pass += 1
        elif x_pass and not y_pass:
            x_only += 1
        elif not x_pass and y_pass:
            y_only += 1
        else:
            neither += 1

    n = both_pass + x_only + y_only + neither
    if n == 0:
        return {
            "method": method,
            "x_minus_y_pp": None,
            "ci_95_pp": [None, None],
            "paired_counts": {
                "n": 0,
                "both_pass": 0,
                "x_only": 0,
                "y_only": 0,
                "neither": 0,
            },
        }

    diff_pp = 100.0 * (x_only - y_only) / n
    lo, hi = tango_paired_ci(x_only, y_only, n, alpha=0.05)
    ci_pp = [
        round(100.0 * lo, 4) if lo is not None else None,
        round(100.0 * hi, 4) if hi is not None else None,
    ]
    return {
        "method": method,
        "x_minus_y_pp": round(diff_pp, 4),
        "ci_95_pp": ci_pp,
        "paired_counts": {
            "n": n,
            "both_pass": both_pass,
            "x_only": x_only,
            "y_only": y_only,
            "neither": neither,
        },
    }


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"Usage: {argv[0]} <manifest.json> <output.json>", file=sys.stderr)
        return 2

    manifest_path = Path(argv[1])
    output_path = Path(argv[2])
    manifest_dir = manifest_path.parent
    problems: list[str] = []

    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        print(f"Fatal: could not read manifest '{manifest_path}': {exc}", file=sys.stderr)
        return 1

    if not isinstance(manifest, list):
        problems.append("manifest.json root is not a list")
        manifest = []
    elif len(manifest) != 120:
        problems.append(f"manifest.json has {len(manifest)} entries, expected 120")

    # Validate manifest structure and collect entries.
    valid_entries: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, str, str]] = set()
    tasks_by_round: dict[int, dict[str, set[str]]] = {1: {}, 2: {}, 3: {}}

    for idx, entry in enumerate(manifest):
        if not isinstance(entry, dict):
            problems.append(f"manifest[{idx}] is not a JSON object")
            continue

        missing = [k for k in REQUIRED_MANIFEST_KEYS if k not in entry]
        if missing:
            problems.append(f"manifest[{idx}] missing keys: {missing}")
            continue

        rnd = entry["round"]
        num = entry["number"]
        model = entry["model"]
        task_id = entry["task_id"]
        if isinstance(rnd, bool) or rnd not in VALID_ROUNDS:
            problems.append(f"manifest[{idx}] invalid round: {rnd!r}")
            continue
        if isinstance(num, bool) or not isinstance(num, int):
            problems.append(f"manifest[{idx}] invalid number: {num!r}")
            continue
        if model not in VALID_MODELS:
            problems.append(f"manifest[{idx}] invalid model: {model!r}")
            continue
        if not isinstance(task_id, str) or not task_id:
            problems.append(f"manifest[{idx}] invalid task_id: {task_id!r}")
            continue
        if not all(
            isinstance(entry[k], str) and entry[k]
            for k in ("task", "check1", "check2", "patch")
        ):
            problems.append(f"manifest[{idx}] has non-string or empty file path")
            continue

        key = (rnd, task_id, model)
        if key in seen_keys:
            problems.append(
                f"manifest[{idx}] duplicate entry for round={rnd}, task_id={task_id!r}, model={model!r}"
            )
            continue
        seen_keys.add(key)
        tasks_by_round[rnd].setdefault(task_id, set()).add(model)
        valid_entries.append(entry)

    # Check round/task/model design invariants.
    r1_tasks = set(tasks_by_round[1])
    r2_tasks = set(tasks_by_round[2])
    r3_tasks = set(tasks_by_round[3])
    if len(r1_tasks) != 40:
        problems.append(f"Round 1 has {len(r1_tasks)} distinct tasks, expected 40")
    if len(r2_tasks) != 10:
        problems.append(f"Round 2 has {len(r2_tasks)} distinct tasks, expected 10")
    if len(r3_tasks) != 10:
        problems.append(f"Round 3 has {len(r3_tasks)} distinct tasks, expected 10")
    if not r2_tasks.issubset(r1_tasks):
        problems.append(
            f"Round 2 contains tasks not in Round 1: {sorted(r2_tasks - r1_tasks)}"
        )
    if not r3_tasks.issubset(r1_tasks):
        problems.append(
            f"Round 3 contains tasks not in Round 1: {sorted(r3_tasks - r1_tasks)}"
        )
    if r2_tasks != r3_tasks:
        problems.append(
            f"Round 2 and Round 3 task sets differ: only_r2={sorted(r2_tasks - r3_tasks)}, "
            f"only_r3={sorted(r3_tasks - r2_tasks)}"
        )
    for rnd in (1, 2, 3):
        for tid, models in sorted(tasks_by_round[rnd].items()):
            if models != VALID_MODELS:
                problems.append(
                    f"Round {rnd} task '{tid}' has models {sorted(models)}, expected ['X', 'Y']"
                )

    # Evaluate every answer.
    task_definitions_seen: dict[str, tuple[dict[str, list[str]], dict[str, list[str]]]] = {}
    round1_rule_a: dict[str, dict[str, bool]] = {}
    round1_rule_b: dict[str, dict[str, bool]] = {}
    all_rule_b: dict[tuple[int, str, str], bool] = {}

    not_passed: list[dict[str, Any]] = []
    checks_disagree: list[dict[str, Any]] = []

    sorted_entries = sorted(
        valid_entries,
        key=lambda e: (e["round"], e["number"], e["model"], e["task_id"]),
    )

    for entry in sorted_entries:
        rnd: int = entry["round"]
        num: int = entry["number"]
        model: str = entry["model"]
        task_id: str = entry["task_id"]
        ctx = f"[round={rnd} number={num} model={model} task_id={task_id}]"

        task_path = resolve_path(entry["task"], manifest_dir)
        check1_path = resolve_path(entry["check1"], manifest_dir)
        check2_path = resolve_path(entry["check2"], manifest_dir)
        patch_path = resolve_path(entry["patch"], manifest_dir)

        if check1_path.resolve() == check2_path.resolve():
            problems.append(
                f"{ctx}: check1 and check2 point to the same file '{check1_path}'"
            )

        task_valid, targets, keep = load_task_file(task_path, ctx, problems)
        if task_valid:
            prev_def = task_definitions_seen.get(task_id)
            if prev_def is None:
                task_definitions_seen[task_id] = (targets, keep)
            elif prev_def != (targets, keep):
                problems.append(
                    f"{ctx}: task definition for '{task_id}' differs from earlier entry"
                )

        c1_valid, c1_parts = load_check_archive(check1_path, "check1", ctx, problems)
        c2_valid, c2_parts = load_check_archive(check2_path, "check2", ctx, problems)

        # Verify expected parts exist in checks when task requires tests in those parts.
        needed_parts = {
            part
            for mapping in (targets, keep)
            for part, tids in mapping.items()
            if tids
        }
        for cname, cvalid, cparts in (
            ("check1", c1_valid, c1_parts),
            ("check2", c2_valid, c2_parts),
        ):
            if cvalid:
                for part in sorted(needed_parts):
                    if part not in cparts:
                        problems.append(
                            f"{ctx}: {cname} missing expected part '{part}'"
                        )

        c1_pass_a, c1_statuses = evaluate_rule_a_check(
            c1_valid, task_valid, targets, keep, c1_parts
        )
        c2_pass_a, c2_statuses = evaluate_rule_a_check(
            c2_valid, task_valid, targets, keep, c2_parts
        )
        pass_a = c1_pass_a and c2_pass_a

        # Always parse the patch if RULE A fails on either check (and also validate
        # patch readability on all entries so data problems are never hidden).
        patch_files = parse_patch(patch_path, ctx, problems)

        if c1_pass_a:
            c1_pass_b, c1_b_failures, c1_b_shifts = True, [], []
        else:
            c1_pass_b, c1_b_failures, c1_b_shifts = evaluate_rule_b_check(
                c1_valid,
                task_valid,
                targets,
                keep,
                c1_parts,
                patch_files,
                "check1",
                ctx,
                problems,
            )

        if c2_pass_a:
            c2_pass_b, c2_b_failures, c2_b_shifts = True, [], []
        else:
            c2_pass_b, c2_b_failures, c2_b_shifts = evaluate_rule_b_check(
                c2_valid,
                task_valid,
                targets,
                keep,
                c2_parts,
                patch_files,
                "check2",
                ctx,
                problems,
            )

        pass_b = c1_pass_b and c2_pass_b

        if rnd == 1:
            round1_rule_a.setdefault(task_id, {})[model] = pass_a
            round1_rule_b.setdefault(task_id, {})[model] = pass_b
        all_rule_b[(rnd, task_id, model)] = pass_b

        if c1_pass_a != c2_pass_a or c1_pass_b != c2_pass_b:
            differing: list[dict[str, str]] = []
            for key_triple in c1_statuses:
                role, part, tid = key_triple
                s1 = c1_statuses[key_triple]
                s2 = c2_statuses.get(key_triple, "absent")
                if s1 != s2:
                    differing.append(
                        {
                            "role": role,
                            "part": part,
                            "test_id": tid,
                            "check1": s1,
                            "check2": s2,
                        }
                    )
            checks_disagree.append(
                {
                    "round": rnd,
                    "number": num,
                    "task_id": task_id,
                    "model": model,
                    "rule_a": {
                        "check1": "passed" if c1_pass_a else "not_passed",
                        "check2": "passed" if c2_pass_a else "not_passed",
                    },
                    "rule_b": {
                        "check1": "passed" if c1_pass_b else "not_passed",
                        "check2": "passed" if c2_pass_b else "not_passed",
                    },
                    "differing_required_tests": differing,
                }
            )

        if not pass_a:
            non_passing_tests: list[dict[str, str]] = []
            for key_triple in c1_statuses:
                role, part, tid = key_triple
                s1 = c1_statuses[key_triple]
                s2 = c2_statuses.get(key_triple, "absent")
                if s1 != "P" or s2 != "P":
                    non_passing_tests.append(
                        {
                            "role": role,
                            "part": part,
                            "test_id": tid,
                            "check1": s1,
                            "check2": s2,
                        }
                    )

            if pass_b:
                unique_shifts = list(dict.fromkeys(c1_b_shifts + c2_b_shifts))
                if unique_shifts:
                    rule_b_reason = (
                        "all target tests passed in both checks; all non-P keep tests "
                        "were absent and verified at exact shifted line numbers with status P "
                        f"in both checks: {'; '.join(unique_shifts)}"
                    )
                else:
                    rule_b_reason = (
                        "passed RULE B conditions in both checks"
                    )
            else:
                all_failures = list(dict.fromkeys(c1_b_failures + c2_b_failures))
                rule_b_reason = "; ".join(all_failures) if all_failures else "failed RULE B"

            not_passed.append(
                {
                    "round": rnd,
                    "number": num,
                    "task_id": task_id,
                    "model": model,
                    "non_passing_tests": non_passing_tests,
                    "rule_b": "passed" if pass_b else "not_passed",
                    "rule_b_reason": rule_b_reason,
                }
            )

    # Main round (Round 1) scores.
    r1_total = len(r1_tasks)
    main_summary: dict[str, Any] = {"total_tasks": r1_total}
    for model in ("X", "Y"):
        a_passed = sum(
            1 for tid in r1_tasks if round1_rule_a.get(tid, {}).get(model, False)
        )
        b_passed = sum(
            1 for tid in r1_tasks if round1_rule_b.get(tid, {}).get(model, False)
        )
        main_summary[model] = {
            "rule_a": {
                "passed": a_passed,
                "total": r1_total,
                "percent": round(100.0 * a_passed / r1_total, 4) if r1_total else None,
            },
            "rule_b": {
                "passed": b_passed,
                "total": r1_total,
                "percent": round(100.0 * b_passed / r1_total, 4) if r1_total else None,
            },
        }

    # Paired differences (X minus Y) under RULE A and RULE B.
    diff_a = compute_paired_difference(round1_rule_a, "RULE A", problems)
    diff_b = compute_paired_difference(round1_rule_b, "RULE B", problems)
    difference_summary = {
        "method": diff_a["method"],
        "rule_a": diff_a,
        "rule_b": diff_b,
    }

    # Repeats summary (RULE B across rounds 1, 2, 3 for repeated tasks).
    repeated_tasks = sorted(r2_tasks | r3_tasks)
    repeats_summary: dict[str, Any] = {}
    for tid in repeated_tasks:
        task_entry: dict[str, Any] = {}
        for model in ("X", "Y"):
            outcomes: dict[str, str] = {}
            vals: list[bool] = []
            for rnd in (1, 2, 3):
                key = (rnd, tid, model)
                if key in all_rule_b:
                    val = all_rule_b[key]
                    outcomes[f"round_{rnd}"] = "passed" if val else "not_passed"
                    vals.append(val)
                else:
                    outcomes[f"round_{rnd}"] = "missing"
            task_entry[model] = {
                **outcomes,
                "consistent": len(vals) == 3 and len(set(vals)) == 1,
            }
        repeats_summary[tid] = task_entry

    output = {
        "main": main_summary,
        "difference": difference_summary,
        "repeats": repeats_summary,
        "not_passed": not_passed,
        "checks_disagree": checks_disagree,
        "problems": problems,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, allow_nan=False)
        f.write("\n")

    # Print short readable summary to stdout.
    print(f"Main Round (Round 1, {r1_total} tasks)")
    for rule_key, rule_name in (("rule_a", "RULE A"), ("rule_b", "RULE B")):
        x_info = main_summary["X"][rule_key]
        y_info = main_summary["Y"][rule_key]
        d_info = difference_summary[rule_key]
        diff_str = (
            f"{d_info['x_minus_y_pp']:+.2f} pp"
            if d_info["x_minus_y_pp"] is not None
            else "N/A"
        )
        ci = d_info["ci_95_pp"]
        ci_str = (
            f"[{ci[0]:+.2f}, {ci[1]:+.2f}] pp"
            if ci[0] is not None and ci[1] is not None
            else "N/A"
        )
        pc = d_info["paired_counts"]
        print(
            f"  {rule_name}: X = {x_info['passed']}/{x_info['total']} "
            f"({x_info['percent']:.1f}%), Y = {y_info['passed']}/{y_info['total']} "
            f"({y_info['percent']:.1f}%) | X - Y = {diff_str}, 95% CI = {ci_str} "
            f"(both={pc['both_pass']}, X-only={pc['x_only']}, Y-only={pc['y_only']}, neither={pc['neither']})"
        )
    print(f"  CI method: {difference_summary['method']}")

    flipped = sum(1 for item in not_passed if item["rule_b"] == "passed")
    print(
        f"\nNot passed under RULE A: {len(not_passed)} answers "
        f"({flipped} turned to passed under RULE B)"
    )

    print(f"\nRepeats ({len(repeated_tasks)} tasks, RULE B across rounds 1/2/3):")
    for model in ("X", "Y"):
        consistent_count = sum(
            1 for tid in repeated_tasks if repeats_summary[tid][model]["consistent"]
        )
        print(f"  Model {model}: {consistent_count}/{len(repeated_tasks)} consistent")
    for tid in repeated_tasks:
        def fmt(m: str) -> str:
            code_map = {"passed": "P", "not_passed": "F", "missing": "?"}
            return "/".join(
                code_map[repeats_summary[tid][m][f"round_{r}"]] for r in (1, 2, 3)
            )
        print(f"    {tid}: X={fmt('X')}  Y={fmt('Y')}")

    print(f"\nChecks disagree: {len(checks_disagree)}")
    for item in checks_disagree:
        print(
            f"  round={item['round']} number={item['number']} model={item['model']} "
            f"task_id={item['task_id']} "
            f"rule_a=({item['rule_a']['check1']}/{item['rule_a']['check2']}) "
            f"rule_b=({item['rule_b']['check1']}/{item['rule_b']['check2']})"
        )

    print(f"\nProblems recorded: {len(problems)}")
    for prob in problems[:20]:
        print(f"  - {prob}")
    if len(problems) > 20:
        print(f"  ... and {len(problems) - 20} more (see output JSON)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
```
