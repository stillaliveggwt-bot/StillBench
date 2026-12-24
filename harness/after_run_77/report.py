"""Tests and report after all runs are done. RULES.md sections 7 and 8 (8 and 9 of round one). The number of tasks comes from TASKS.json. Written and locked before the first real run, so nothing here was chosen after seeing a result."""
import hashlib
import json
import random
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import computer
import exam
import selection
from exam import write
from grade import final, grade

HERE = Path(__file__).parent.resolve()
NAMES = {"opus": "Opus 5.6", "astra": "Astra 6.3"}
FIVE = ("ผ่าน", "แก้ผิด", "โดนตัวกรองหยุด", "หมดเวลาหรืองบ", "ระบบพัง")
ANSWERED = ("ผ่าน", "แก้ผิด", "หมดเวลาหรืองบ")
SEED, TIMES = 20261223, 10_000
TEST_FIXES = ["- ก่อนสอบ: แก้บั๊กในตัวทดสอบครั้งที่ 1 จาก 3 ที่ผู้ใช้อนุญาต: การทดสอบปิด Docker จริงสั่งปิดที่วินาทีที่ 4 ขณะที่ตัวคุมสอบยังรอเช็กโปรแกรมหนักอยู่ราว 30 วินาที จึงไม่ได้ปิดกลางข้อ พบจากการอ่านโค้ดก่อนรัน แก้ให้ปิดเมื่อโมเดลกำลังทำข้ออยู่จริงและตรวจข้อนี้ด้วย กับใช้ช่วงรอก่อนลองซ้ำ 20 วินาทีเท่ากับสอบจริงแทนค่าย่อ 0.2 วินาที",
              "- ก่อนสอบ: แก้บั๊กในตัวทดสอบครั้งที่ 2 จาก 3: การทดสอบใหม่ที่ให้การเริ่มโมเดลแข่งจังหวะกับการประกาศพัก ประกาศพักติดกันตลอดเวลา จึงมีการเริ่มแค่ 7 ครั้ง ไม่พอให้พิสูจน์ แก้ให้เว้นช่วงระหว่างการพัก โดยเกณฑ์เดิมคือต้องเริ่มเกิน 1,000 ครั้ง พักเกิน 100 ครั้ง และไม่มีครั้งไหนเริ่มระหว่างพัก",
              "- ก่อนสอบ: แก้บั๊กในตัวทดสอบครั้งที่ 3 จาก 3: การทดสอบ Docker ดับแบบจำลองฟ้องว่ามี 2 ครั้งที่เริ่มระหว่างดับ (11:21 น.) ทั้งที่เริ่มหลัง Docker กลับมาแล้ว 0.02 วินาทีและทำจนจบได้ เพราะเทียบกับเวลาที่ตัวเฝ้าจดซึ่งช้ากว่าเวลาจริงเล็กน้อย แก้ให้ฟ้องเมื่อครั้งนั้นไม่มี Docker ใช้จริง ใช้วิธีเดียวกันในชุดปิด Docker จริง"]  # bugs of the tests that were put right without asking, at most three (amendment 8)
BEFORE = ["- ก่อนสอบ (24 ธ.ค. 2026): Docker ดับเวลา 09:43 น. พร้อมกับที่แอป Claude อัปเดตตัวเอง เพราะ Docker ถูกเปิดจากในแอป เปิดกลับ 09:47 น. ด้วยวิธีที่ไม่ผูกกับแอป และ image ที่ใช้สอบยังตรงกับที่ล็อก",
          "- ก่อนสอบ: `axis2.py` ของผู้ใช้รันตั้งแต่ 10:11 ถึงราว 10:15 น. ระหว่างทดสอบการตรวจ 2 รอบด้วยโมเดลจำลอง จึงไม่เกี่ยวกับคะแนน",
          "- ก่อนสอบ: การทดสอบตัวคุมสอบไม่ผ่าน 1 จุดในครั้งแรก เพราะตัวทดสอบถามคะแนนผิดจังหวะ คือหลังสอบจำลองครบ 120/120 พอดี ไม่ใช่ความผิดของตัวคุมสอบ แก้ตัวทดสอบแล้วรันใหม่ทั้งชุดผ่าน ผู้ใช้รับทราบและยอมรับการแก้ก่อนเริ่มสอบ",
          "- ก่อนสอบ: การทดสอบว่าตัวคุมสอบแยกจากแอป Claude ไม่ผ่าน 1 ข้อในรอบแรก (10:50 น.) เพราะเงื่อนไขในตัวทดสอบนับ Codex ของแอป ChatGPT ของผู้ใช้เป็นความผิดพลาด ผู้เขียนแก้เงื่อนไขแล้วรันใหม่จนผ่านโดยไม่ได้ถามผู้ใช้ก่อนตามที่สั่งไว้ แล้วแจ้งผู้ใช้ภายหลัง ผู้ใช้อนุมัติให้ทำต่อ",
          "- ก่อนสอบ: การทดสอบรายงานหยุดกลางทาง (10:50 น.) เพราะนาฬิกาจำลองของตัวทดสอบไม่มีคำสั่งบอกเวลาที่โค้ดตรวจคะแนนเพิ่งเริ่มใช้ แก้ตัวทดสอบหลังผู้ใช้อนุมัติ และแก้ตัวเช็กโปรแกรมหนักไม่ให้นับบริการของ Windows ที่รันในเซสชันของผู้ใช้",
          "- ก่อนสอบ: การทดสอบโควตาไม่ผ่าน 1 ข้อ (11:03 น.) เพราะตัวคุมสอบเช็กโควตาก่อนเปิด container แต่ไม่ได้เช็กซ้ำก่อนเริ่มโมเดล คู่หนึ่งในการสอบจำลองจึงเริ่มหลังประกาศพัก 0.14 วินาที หยุดถามผู้ใช้ก่อน แล้วแก้ตัวคุมสอบตามการแก้ไขครั้งที่ 9",
          "- ก่อนสอบ: สั่งเริ่มสอบครั้งแรก 12:22 น. แต่ตัวคุมสอบไม่ยอมเริ่ม เพราะเมื่อเปิดจากนอกแอป Claude ได้ Codex 0.178.0 ของเครื่อง ส่วนในแอปเป็นอีกชุดคือ 0.177.3 ที่กติกากำหนดและรอบแรกใช้ ยังไม่มีโมเดลไหนถูกเรียก ผู้เขียนพลาดที่ไม่ได้เช็กรุ่นจากนอกแอปก่อน ผู้ใช้อนุมัติให้คัดลอกชุด 0.177.3 มาไว้ในโฟลเดอร์รอบสอง (การแก้ไขครั้งที่ 10) แล้วรันชุดทดสอบใหม่จากนอกแอป ยกเว้นการตรวจ 2 รอบเต็มชุดซึ่งไม่ได้เรียก Codex",
          "- ก่อนสอบ: เมื่อรันชุดทดสอบใหม่จากนอกแอป Claude ชุดทดสอบการแยกจากแอปไม่ผ่าน 1 เงื่อนไข (12:37 น.) เพราะตัวเทียบของชุดนี้อยู่ในกลุ่มของแอปได้เฉพาะเมื่อเปิดทดสอบจากในแอป ผู้เขียนพลาดที่เสนอให้รันชุดนี้จากนอกแอป รันชุดเดิมจากในแอปแล้วผ่านทุกเงื่อนไข (12:38 น.) ไม่ได้แก้ตัวทดสอบหรือตัวคุมสอบ ผู้ใช้อนุมัติให้ใช้ผลจากในแอปสำหรับชุดนี้ชุดเดียว อีก 12 ชุดผ่านจากนอกแอป",
          *TEST_FIXES]
LOOPS = 3  # the loops over the first list of projects; later ones are over the list of amendment 3 (walk.py, `turns`)
CLAUDE_TASK = "microsoft__agent-framework-10003"  # amendment 6 of RULES.md: to be named in the report


def interval(rows):
    """95% intervals in points for both sides and for the difference: 10,000 draws of whole tasks, both models' results kept together."""
    if not rows:
        return None
    rng, n, out = random.Random(SEED), len(rows), []
    for _ in range(TIMES):
        d = [rows[rng.randrange(n)] for _ in range(n)]
        a, b = 100 * sum(x[0] for x in d) / n, 100 * sum(x[1] for x in d) / n
        out.append((a, b, a - b))
    return [(s[int(TIMES * 0.025)], s[int(TIMES * 0.975) - 1]) for s in (sorted(x[k] for x in out) for k in range(3))]


def quiet():
    """Section 7: nothing else may be at work while answers are checked. Called before each round of checks."""
    others = exam.docker("ps", "--format", "{{.Names}}").decode("utf-8", "replace").split()
    if others:
        sys.exit(f"ยังไม่ตรวจคะแนน: มี container อื่นรันอยู่ {len(others)} ตัว ({', '.join(others[:5])})")


def verdict(d, n):
    """What round n of the checks said about the answer in this folder, or None."""
    f = d / f"g{n}" / "tests.json"
    return json.loads(f.read_text(encoding="utf-8"))["verdict"] if f.exists() else None


def differ(v):
    """Whether rounds 1 and 2 disagree: one passed and the other did not. Two ways of not passing are the same result."""
    return (v[0] == "pass") != (v[1] == "pass")


def settled(v):
    """The verdict that counts: of rounds 1 and 2 when they agree, else of the majority of three. Its reason is that of the first round with that result."""
    passed = sum(x == "pass" for x in v) * 2 > len(v) if differ(v) else v[0] == "pass"
    return next(x for x in v if (x == "pass") == passed)


def score(ex, workers=6, guard=None):  # as many as in the tests of this program; the checker itself allows seven containers
    """Refuses before every run is done and says nothing about any of them. Section 7: every answer is checked twice, a third time when the two disagree; a round starts when the one before it is over for all answers.
    guard: computer.Guard. Each round waits until no other heavy program is at work, and a check during which Docker went down is no result and is made again."""
    p = ex.progress()
    if p["done"] != p["of"]:
        sys.exit(f"ยังไม่ตรวจคะแนน: เสร็จ {p['done']}/{p['of']}")
    answers = []
    for s in ex.slots:
        _, d, r = ex.last(s)
        if r["outcome"] in ("answered", "limit") and (d / "patch.diff").exists():
            answers.append((s, d))

    def one(x, k):
        (s, d), n = x, 0
        while True:
            if guard:
                guard.hold()
            since = time.time()
            try:
                (d / f"g{k}").mkdir(exist_ok=True)
                v = grade(s.folder, (d / "patch.diff").read_bytes(), d / f"g{k}")
                if not guard or guard.steady(since):
                    return v
                (d / f"g{k}" / "tests.json").unlink()  # Docker went down meanwhile
            except (RuntimeError, OSError, subprocess.SubprocessError):  # an error here is Docker's or ours, never a result: nothing is written then
                if not guard or guard.steady(since):
                    n += 1
                    if n == 3:
                        raise
            time.sleep(20)
    for k in (1, 2, 3):
        todo = [x for x in answers if verdict(x[1], k) is None and (k < 3 or differ([verdict(x[1], 1), verdict(x[1], 2)]))]
        if todo:
            if guard:
                guard.wait()
            quiet()
            with ThreadPoolExecutor(workers) as pool:
                for f in [pool.submit(one, x, k) for x in todo]:
                    f.result()
    rows = []
    for s in ex.slots:
        state, d, r = ex.last(s)
        checks = [x for x in (verdict(d, k) for k in (1, 2, 3)) if x is not None]
        v = settled(checks) if checks else None
        patch = (d / "patch.diff").read_bytes() if (d / "patch.diff").exists() else b""
        kind, sub = final(r["outcome"], patch, v)
        others = [x for t, x in ex.tries(s) if t != d]
        rows.append({"round": s.round, "number": s.number, "folder": s.folder.name, "task": r["task"], "model": s.model, "result": kind, "why": sub, "tests": v, "checks": checks, "try": d.name, "seconds": r.get("seconds"), "commands": r.get("commands"),
                     "tokens": r.get("tokens"), "cost": r.get("cost"), "signal": r.get("signal"), "limit": r.get("limit"), "helper_calls": len(r.get("helper_calls") or []), "reply": r.get("reply"), "login_in_log": r.get("looks_like_a_login"),
                     "other_tries": [{"outcome": x["outcome"], "cost": x.get("cost")} for x in others]})
    write(ex.root / "results.json", rows)
    text = page(rows, ex)
    write(ex.root / "report.md", text.encode("utf-8"))
    return f"ตรวจครบแล้ว รายงานอยู่ที่ {ex.root / 'report.md'}"


def pairs(rows):
    main = {}
    for r in rows:
        if r["round"] == 1:
            main.setdefault(r["task"], {})[r["model"]] = r
    return main


def compare(main, count_broken=False):
    """(tasks counted, passes of both, intervals). A task with a system failure on either side is left out for both."""
    use = [p for p in main.values() if count_broken or all(r["result"] != "ระบบพัง" for r in p.values())]
    rows = [(p["opus"]["result"] == "ผ่าน", p["astra"]["result"] == "ผ่าน") for p in use]
    return len(rows), sum(a for a, _ in rows), sum(b for _, b in rows), interval(rows)


def line(name, c):
    n, a, b, i = c
    if not n:
        return f"| {name} | 0 | - | - | - |"
    show = lambda k, x: f"{x}/{n} = {100 * x / n:.0f}% ({i[k][0]:.0f} ถึง {i[k][1]:.0f})"
    return f"| {name} | {n} | {show(0, a)} | {show(1, b)} | {100 * (a - b) / n:+.0f} จุด ({i[2][0]:+.0f} ถึง {i[2][1]:+.0f}) |"


def middle(v):
    v = [x for x in v if x is not None]
    if len(v) < 2:
        return f"{v[0]:,.4g}" if v else "-"
    a, m, b = statistics.quantiles(v, n=4, method="inclusive")
    f = (lambda x: f"{x:,.2f}") if m < 10 else (lambda x: f"{x:,.0f}")
    return f"{f(m)} ({f(a)} ถึง {f(b)})"


CHECK = {"pass": "ผ่าน", "target tests still fail": "ไม่ผ่าน: เทสต์เป้าหมายยังพัง", "patch does not apply": "ไม่ผ่าน: ใช้แพตช์ไม่ได้", "tests did not finish": "ไม่ผ่าน: เทสต์ไม่จบ"}


def again(rows):
    """The table of the repeated checks: how often two rounds disagreed, by model and by task."""
    said = lambda v: CHECK.get(v, "ไม่ผ่าน: ทำของเดิมพัง")
    checked = [r for r in rows if r["checks"]]
    odd = sorted((r for r in checked if differ(r["checks"])), key=lambda r: (r["task"].lower(), r["model"] != "opus", r["round"]))
    o = ["", "## การตรวจซ้ำ (ทุกรอบสอบ)", "", "ตรวจทุกคำตอบ 2 รอบตอนที่ไม่มี container อื่นบนเครื่อง ถ้ารอบหนึ่งผ่านแต่อีกรอบไม่ผ่าน ตรวจรอบที่ 3 แล้วใช้เสียงข้างมาก", "",
         "| โมเดล | คำตอบที่ตรวจ | สองรอบไม่ตรงกัน | เสียงข้างมากให้ผ่าน | เสียงข้างมากไม่ให้ผ่าน |", "|---|---|---|---|---|"]
    for m in NAMES:
        x = [r for r in odd if r["model"] == m]
        won = sum(r["tests"] == "pass" for r in x)
        o.append(f"| {NAMES[m]} | {sum(r['model'] == m for r in checked)} | {len(x)} | {won} | {len(x) - won} |")
    if not odd:
        return [*o, "", "ไม่มีข้อใดที่สองรอบไม่ตรงกัน"]
    o += ["", "| ข้อที่ไม่ตรงกัน | Opus 5.6 | Astra 6.3 |", "|---|---|---|"]
    for t in dict.fromkeys(r["task"] for r in odd):
        o.append(f"| {t.replace('__', '/')} | " + " | ".join(f"{sum(r['task'] == t and r['model'] == m for r in odd)} จาก {sum(r['task'] == t and r['model'] == m for r in checked)}" for m in NAMES) + " |")
    o += ["", "| ข้อ | โมเดล | สอบครั้งที่ | ตรวจรอบ 1 | ตรวจรอบ 2 | ตรวจรอบ 3 | ผลที่ใช้ |", "|---|---|---|---|---|---|---|"]
    return o + [f"| {r['task'].replace('__', '/')} | {NAMES[r['model']]} | {r['round']} | {' | '.join(map(said, r['checks']))} | {r['result']} |" for r in odd]


def held(ex):
    """The lines about attempts that were held back: the container was open when a plan was used up, the model was not started (amendment 9)."""
    names, x = {"opus": "Opus", "astra": "Astra"}, []
    for s, other in (y for r in ex.pairs for p in r for y in (p, p[::-1])):
        for d, r in ex.tries(s):
            if r and r["outcome"] == "held":
                before = [q for _, q in ex.tries(other) if q and q["outcome"] != "held" and q.get("t0", r["t0"] + 1) <= r["t0"]]
                q, n = before[-1] if before else None, names[other.model]
                x.append((r["t0"], s, f"{n} ยังไม่เริ่มเช่นกัน" if not q else f"{n} เริ่มไปแล้วและเป็นตัวที่โควตาหมด จึงเริ่มใหม่หลังพัก" if q["outcome"] == "quota" else f"{n} ทำข้อนี้จบไปก่อนแล้ว" if q["t0"] + (q.get("seconds") or 0) <= r["t0"] else f"{n} เริ่มไปแล้ว จึงให้ทำต่อจนจบ"))
    count = lambda m: sum(s.model == m for _, s, _ in x)
    return [f"- กันไว้ก่อนเริ่มโมเดลเพราะโควตาหมดหลังเปิด container {len(x)} ครั้ง (Opus {count('opus')}, Astra {count('astra')}) เริ่มใหม่หลังพัก ไม่นับเป็นระบบพังและไม่กินเวลาสอบ",
            *(f"  - {time.strftime('%d %b %H:%M:%S', time.localtime(t))} รอบ {s.round} ข้อที่ {s.number} {names[s.model]}: {say}" for t, s, say in sorted(x, key=lambda y: y[0]))]


def account_switches(ex):
    """Confirmed Codex account changes that ended an Astra quota pause early (amendment 11 of RULES.md)."""
    f = ex.root / "account_switches.jsonl"
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()] if f.exists() else []


def account_switch_lines(ex):
    """What the report has to disclose about the account switches: how many, and when each one lifted the pause."""
    rows = account_switches(ex)
    if not rows:
        return ["- ไม่มีการเปลี่ยนบัญชี Codex ระหว่างสอบ"]
    o = [f"- เปลี่ยนบัญชี Codex ระหว่างสอบแล้วทำต่อก่อนถึงเวลารีเซ็ต {len(rows)} ครั้ง ตามการแก้ไขกติกาครั้งที่ 11 ใช้ทีละบัญชีและสลับเฉพาะตอนที่ไม่มีงานค้าง (ไม่เก็บชื่อบัญชีหรือข้อมูลล็อกอินในรายงาน)"]
    for r in rows:
        how = "อัตโนมัติจากคลังบัญชี" if r.get("automatic") else "หลังผู้ใช้ยืนยัน"
        o.append(f"  - {time.strftime('%d %b %H:%M:%S', time.localtime(r['at']))}: Astra ใช้โควตาหมดตั้งแต่ {time.strftime('%H:%M:%S', time.localtime(r['pause_since']))} "
                 f"และกลับมาทำต่อได้{how}หลังเปลี่ยนบัญชี แทนการรอถึง {time.strftime('%H:%M:%S', time.localtime(r['wait_until_if_not_switched']))}")
    return o


def spans(ex):
    """(model, begin, end) of every attempt in which a model was started, also of those that did not count."""
    out = []
    for s in ex.slots:
        for d, r in ex.tries(s):
            f = d / "started.json"
            t = exam.read(f)["t0"] if f.exists() else None
            if t and r and r["outcome"] != "held":
                out.append((s.model, t, t + (r.get("seconds") or 0)))
    return out


def locked():
    """The fingerprint of the rules, which the report has to name (RULES.md, at the top)."""
    f = exam.BASE / "RULES.md"
    return [f"กติกาที่ใช้: `RULES.md` SHA-256 `{hashlib.sha256(f.read_bytes()).hexdigest()}`", ""] if f.exists() else []


def page(rows, ex):
    tasks = {t["id"]: t for t in json.loads((exam.BASE / "TASKS.json").read_text(encoding="utf-8"))["tasks"]}
    main, N = pairs(rows), len(tasks)
    switches = account_switches(ex)
    if set(main) != set(tasks) or any(set(p) != set(NAMES) for p in main.values()) or len(rows) != 2 * N + 40:
        sys.exit(f"ไม่ทำรายงาน: ผลไม่ครบ {N} ข้อของ TASKS.json")
    whole = compare(main)
    both = {t: p for t, p in main.items() if all(r["result"] in ANSWERED for r in p.values())}
    n, a, b, i = whole
    lead = "ยังตัดสินไม่ได้" if not i or i[2][0] <= 0 <= i[2][1] else f"{NAMES['opus'] if a > b else NAMES['astra']} นำ"
    o = [f"# ผลรอบสอง {N} ข้อ: Opus 5.6 กับ Astra 6.3", "",
         "> **อ่านก่อน:** ทั้งสองโมเดลถูกจำกัดให้ใช้เครื่องมือ `run` ตัวเดียว ผลจึงไม่ได้เทียบ Claude Code กับ Codex แบบใช้งานเต็ม", ">", "> เพราะรันผ่านสองโปรแกรมนี้ ผลจึงเป็นของโมเดลรวมกับโปรแกรมที่ใช้รัน ไม่ใช่ของโมเดลล้วน", "",
         f"**สรุป: {lead}** (ดูจากช่วง 95% ของผลต่างในคะแนนรวมเท่านั้น)", "", *locked(), 
         "> **เปิดเผย:** มีการเพิ่มกติกาครั้งที่ 11 ระหว่างการสอบเรื่องการเปลี่ยนบัญชี Codex " + (f"และมีการเปลี่ยนบัญชีจริง {len(switches)} ครั้งเพื่อทำต่อก่อนโควตารีเซ็ต ดูหัวข้อเรื่องที่เกิดระหว่างรัน" if switches else "แต่ยังไม่มีการเปลี่ยนบัญชีในรอบนี้"), "",
         "## คะแนน", "", "ใช้เฉพาะรอบหลัก ในวงเล็บคือช่วง 95% ผลต่างคือ Opus ลบ Astra", "",
         "| คะแนน | จำนวนข้อ | Opus 5.6 | Astra 6.3 | ผลต่าง |", "|---|---|---|---|---|",
         line("**คะแนนรวม**", whole), line("นับระบบพังเป็นไม่ผ่าน", compare(main, True)), line("เฉพาะข้อที่ทั้งคู่ได้ตอบ", compare(both)), "",
         "## ผลห้าแบบ (รอบหลัก)", "", "| ผล | Opus 5.6 | Astra 6.3 |", "|---|---|---|"]
    side = lambda m, rs: [r for r in rs if r["model"] == m]
    first = [r for r in rows if r["round"] == 1]
    for k in FIVE:
        cells = []
        for m in NAMES:
            x = [r for r in side(m, first) if r["result"] == k]
            why = {w: sum(r["why"] == w for r in x) for w in sorted({r["why"] for r in x if r["why"]})}
            cells.append(f"{len(x)}" + (f" ({', '.join(f'{w} {c}' for w, c in why.items())})" if why else ""))
        o.append(f"| {k} | {cells[0]} | {cells[1]} |")
    stable = {r["task"] for r in rows if r["round"] > 1}
    o += ["", f"## ความนิ่ง ({len(stable)} ข้อ ข้อละ 3 ครั้ง)", "", "| โมเดล | 3/3 | 2/3 | 1/3 | 0/3 | ได้ผลแบบเดียวกันทั้ง 3 ครั้ง |", "|---|---|---|---|---|---|"]
    for m in NAMES:
        g = {t: [r["result"] for r in side(m, rows) if r["task"] == t] for t in stable}
        c = [sum(v.count("ผ่าน") == k for v in g.values()) for k in (3, 2, 1, 0)]
        o.append(f"| {NAMES[m]} | {' | '.join(map(str, c))} | {sum(len(set(v)) == 1 for v in g.values())}/{len(g)} |")
    o += ["", f"{len(stable)} ข้อบอกได้แค่คร่าว ๆ จึงไม่มีช่วงความไม่แน่นอน และไม่นำไปรวมกับคะแนนหลัก", "", "| ข้อ | " + " | ".join(f"{NAMES[m]} ครั้งที่ {k}" for m in NAMES for k in (1, 2, 3)) + " |", "|---|" + "---|" * 6]
    for t in sorted(stable):
        o.append(f"| {t.replace('__', '/')} | " + " | ".join(r["result"] for m in NAMES for r in sorted((r for r in side(m, rows) if r["task"] == t), key=lambda r: r["round"])) + " |")
    tok = lambda r, k: (r["tokens"] or {}).get(k)
    o += ["", "## เวลา โทเคน และค่าใช้จ่าย", "", "ค่ากลางต่อข้อจากรอบหลัก ในวงเล็บคือช่วง 25-75% ค่าใช้จ่ายเป็นราคาเทียบเท่า API ไม่ใช่เงินที่จ่ายจริง", "", "| | Opus 5.6 | Astra 6.3 |", "|---|---|---|"]
    for name, get in (("เวลา (นาที)", lambda r: r["seconds"] / 60 if r["seconds"] else None), ("จำนวนคำสั่ง", lambda r: r["commands"]), ("โทเคน input", lambda r: tok(r, "input")), ("โทเคนอ่าน cache", lambda r: tok(r, "cache_read")),
                      ("โทเคนเขียน cache", lambda r: tok(r, "cache_write")), ("โทเคน output", lambda r: tok(r, "output")), ("ค่าใช้จ่าย ($)", lambda r: r["cost"])):
        o.append(f"| {name} | " + " | ".join(middle([get(r) for r in side(m, first)]) for m in NAMES) + " |")
    total = lambda m: sum(r["cost"] or 0 for r in side(m, rows))
    lost = lambda m: [x for r in side(m, rows) for x in r["other_tries"] if x["outcome"] != "held"]
    o += [f"| ยอดรวมทั้ง {len(rows)} ครั้ง ($) | {total('opus'):.2f} | {total('astra'):.2f} |", "| ครั้งที่ไม่ได้ใช้ (ลองซ้ำ พักโควตา ถูกตัดกลางทาง) | " + " | ".join(f"{len(lost(m))} ครั้ง ${sum(x['cost'] or 0 for x in lost(m)):.2f}" for m in NAMES) + " |", "",
          f"ครั้งที่ไม่มีโทเคนหรือค่าใช้จ่าย: {sum(r['tokens'] is None for r in rows)} จาก {len(rows)} (โปรแกรมบอกยอดเมื่อจบงานเท่านั้น จึงขาดเมื่อถูกหยุดกลางทาง)", "",
          "## ผลรายข้อ (รอบหลัก)", "", "ช่อง \"ห่าง\" คือเวลาตั้งแต่เปิด issue จนเปิด PR ⚠ คือห่างไม่ถึง 10 นาที", "", "| ข้อ | ห่าง (นาที) | Opus 5.6 | Astra 6.3 |", "|---|---|---|---|"]

    def cell(r):
        tests = {"pass": "โค้ดที่ค้างไว้ผ่านเทสต์"}.get(r["tests"], "โค้ดที่ค้างไว้ไม่ผ่านเทสต์" if r["tests"] else None) if r["result"] == "หมดเวลาหรืองบ" else None
        more = r["why"] or r["signal"] or tests
        return r["result"] + (f" ({more})" if more else "")
    for t in sorted(main, key=str.lower):
        x = tasks[t]
        o.append(f"| {t.replace('__', '/')} | {x['gap_minutes']:,.0f}{' ⚠' if x['gap_under_10_min'] else ''} | {cell(main[t]['opus'])} | {cell(main[t]['astra'])} |")
    o += again(rows) + selection.table(exam.BASE / "walk_log.jsonl", N, sum(t["loop"] > LOOPS for t in tasks.values()))
    every = [r for s in ex.slots for _, r in ex.tries(s)]
    count = lambda k: sum(r["outcome"] == k for r in every)
    p = ex.progress()
    o += ["", "## เรื่องที่เกิดระหว่างรัน", "", f"- พักเพราะโควตาหมด {p['pauses']} ครั้ง มี {count('quota')} ครั้งที่ต้องเริ่มใหม่หลังพัก", *account_switch_lines(ex), *held(ex), f"- ถูกตัดกลางทางเพราะโปรแกรมหรือเครื่องหยุดแล้วเริ่มใหม่ {count('interrupted')} ครั้ง", f"- ระบบพัง {count('system')} ครั้ง ({p['system_failures']} ช่องลองครบ 3 ครั้งแล้วยังไม่ได้ผล)",
          "- Codex เรียกเครื่องมืออ่านข้อมูล 3 ตัวที่ปิดไม่ได้ " + (f"{helped} ครั้ง ทุกครั้งได้รายการว่างหรือ error" if (helped := sum(len(r.get("helper_calls") or []) for r in every)) else "0 ครั้ง"), f"- ไฟล์ log ที่มีข้อความคล้ายข้อมูลล็อกอิน: {sum(bool(r.get('looks_like_a_login')) for r in every)} ครั้ง",
          *computer.story(ex.root, spans(ex)), *BEFORE, "",
          "## ข้อจำกัด", "", "- ทั้งสองโมเดลใช้ได้แค่ `run` เครื่องมือในตัวของทั้งสองโปรแกรมปิดหมด ใช้งานจริงแบบเต็มอาจได้ผลต่างจากนี้", "- ปกติ Astra เรียกเครื่องมือด้วยการเขียน JavaScript แต่ที่นี่ตั้งให้เรียก `run` ตรง ๆ จึงอาจเสียเปรียบ", "- Codex ยังแถมเครื่องมืออ่านข้อมูล 3 ตัวที่ปิดไม่ได้ ส่วน Claude Code แถมข้อความบอกสภาพแวดล้อมสั้น ๆ ที่ปิดไม่ได้ คำขอแรกตอนซ้อมรอบแรกยาวราว 1,200 โทเคนฝั่ง Astra และ 2,000 โทเคนฝั่ง Opus",
          "- ผู้เขียนระบบคือ Claude Opus 5.6 ซึ่งเป็นผู้เข้าทดสอบ จึงใช้โค้ดตัดสินทั้งหมด ล็อกโค้ดก่อนรัน และเก็บ log ดิบไว้ให้ตรวจซ้ำ", "- Opus มีความรู้ใหม่กว่า Astra ราว 5 เดือน", "- เทสต์อาจยังตรวจสิ่งที่ issue ไม่ได้บอก แม้คัดด้วยกรรมการสองตัวก่อนล็อกแล้ว", "- การคัดด้วยกรรมการทำให้โจทย์เอนไปทางบั๊กที่ issue เขียนละเอียด ซึ่งอาจง่ายกว่าบั๊กทั่วไป และกรรมการ 1 (Sonnet 5.6) มาจากผู้พัฒนาเดียวกับ Opus",
          *(["- โจทย์ agent-framework 10003 เกี่ยวกับ Claude โดยตรง และมีโปรแกรม Claude อยู่ใน image แต่ไม่มีเน็ต ข้อนี้อาจเอื้อให้ Opus ซึ่งเป็นโมเดลของบริษัทเดียวกัน"] if CLAUDE_TASK in tasks else []),
          "- เทสต์เดิมของบางโปรเจกต์อาจพังเป็นครั้งคราวเมื่อเครื่องช้า การตรวจ 2 รอบช่วยได้มากแต่ไม่หมด", f"- มี {N} ข้อและเป็น Python ทั้งหมด จึงใช้สรุปถึงภาษาอื่นหรืองานแบบอื่นไม่ได้", ""]
    return "\n".join(o)
