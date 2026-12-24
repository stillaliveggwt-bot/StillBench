"""Two bugs of the earlier hunt for the rehearsal: those that could be built before, from projects that are not in the pilot, one per project, drawn with the pilot's seed."""
import json
import random
import sys
from pathlib import Path
HERE = Path(__file__).parent.parent
built = sorted({p.parent.name for d in sys.argv[1:] for p in Path(d).glob("*/task.json")})
mine = {t["id"].split("__")[1].rsplit("-", 1)[0] for t in json.loads((HERE / "TASKS.json").read_text(encoding="utf-8"))["tasks"]}
first = {}
for b in built:
    if b.rsplit("-", 1)[0] not in mine:
        first.setdefault(b.rsplit("-", 1)[0], b)
print(json.dumps({"built before": built, "drawn from": sorted(first.values()), "picked": random.Random(20261223).sample(sorted(first.values()), 2)}))
