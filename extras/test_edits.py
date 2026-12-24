"""How often did each model change or delete lines in the project's own existing tests?
Exploratory: written after the exam, not part of the locked rules. Import lines and new files do not count.
Run from the top folder: python extras/test_edits.py"""
import re
from pathlib import Path
TEST = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_|_tests?\.py$")
root = Path(__file__).resolve().parents[1] / "exam"
for m in ("opus", "astra"):
    main = total = 0
    for a in sorted(root.glob(f"r[123]/*-{m}")):
        p = [x for x in sorted(a.glob("try*/patch.diff")) if x.stat().st_size]
        if not p:
            continue
        n = 0
        for f in re.split(r"(?m)^diff --git ", p[-1].read_text(encoding="utf-8", errors="replace"))[1:]:
            name = f.split("\n")[0].split(" b/")[-1]
            if TEST.search(name) and name.endswith(".py") and "new file mode" not in f[:300]:
                n += sum(1 for l in re.findall(r"(?m)^-(?!--)(.*)$", f) if l.strip() and not re.match(r"\s*(from|import)\b", l))
        if n:
            total += 1
            main += a.parent.name == "r1"
    print(f"{m}: {main} of 40 answers in the main round, {total} of 60 in all rounds")
