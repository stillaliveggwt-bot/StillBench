"""Builds the main report from the corrected results with the unchanged report.py of the harness. The raw results and exam/results.json are only read."""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent.resolve()
BASE = HERE.parent
sys.path.insert(0, str(BASE / "harness"))
sys.path.insert(0, str(HERE))
import exam_run
import report
from grade import final

sha = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
old_text = (HERE / "original" / "report.md").read_text(encoding="utf-8")
rows = json.loads((HERE / "original" / "results.json").read_text(encoding="utf-8"))
assert (BASE / "exam" / "results.json").read_bytes() == (HERE / "original" / "results.json").read_bytes()
ex = exam_run.Exam(exam_run.ROOT, exam_run.order(), BASE / "tasks")
assert report.page(rows, ex) == old_text, "the generator does not give the original report again"

found = {}
for x in json.loads((HERE / "findings.json").read_text(encoding="utf-8")):
    found.setdefault((x["round"], x["number"], x["model"]), []).append(x)
new, changed = [], []
for r in rows:
    f = sorted(found[r["round"], r["number"], r["model"]], key=lambda x: x["check"])
    assert [x["verdict"] for x in f] == r["checks"]
    checks = [x["corrected"] for x in f]
    assert len(checks) == 2 and not report.differ(checks)  # no third round is needed after the correction either
    if checks == r["checks"]:
        new.append(r)
        continue
    v = report.settled(checks)
    kind, why = final("answered", (BASE / "exam" / f"r{r['round']}" / f"{r['number']:02d}-{r['model']}" / r["try"] / "patch.diff").read_bytes(), v)
    new.append({**r, "result": kind, "why": why, "tests": v, "checks": checks})
    changed.append((r, new[-1]))
assert all(a["result"] == "แก้ผิด" and a["why"] == "ทำของเดิมพัง" and b["result"] == "ผ่าน" and a["round"] == 1 for a, b in changed)
report.write(HERE / "results_amended.json", new)

NAMES = report.NAMES
cells = lambda rs: [c.strip() for c in report.line("x", report.compare(report.pairs(rs))).strip("|").split("|")][2:]
was, now = cells(rows), cells(new)
where = {}
for a, _ in changed:
    where.setdefault((a["number"], a["task"].replace("__", "/")), []).append(NAMES[a["model"]])
left = {}
for r in new:
    if r["result"] == "แก้ผิด":
        left.setdefault((r["task"].replace("__", "/"), NAMES[r["model"]]), []).append(r)
again = {r["task"].replace("__", "/") for r in new if r["round"] > 1}
kept = ", ".join(f"{t} ของ {m}" + (f" ({len(v)} ครั้งที่สอบ)" if len(v) > 1 else " (รอบแรก)" if t in again and v[0]["round"] == 1 else "") for (t, m), v in sorted(left.items(), key=lambda x: x[0][1]))  # Astra's first, then those of Opus
lead = lambda t: next(l for l in t.splitlines() if l.startswith("**สรุป:")).split("**")[1].removeprefix("สรุป: ")
body = report.page(new, ex)
top = [f"> **แก้ผลที่ตัวตรวจอ่านผิดแล้ว {len(changed)} คำตอบ จากทั้งหมด {len(rows)}** ตามการแก้ไขกติกาครั้งที่ 12 ที่ผู้ใช้อนุมัติ 24 ธ.ค. 2026 คะแนนทุกตัวด้านล่างเป็นคะแนนหลังแก้", ">",
       "> ทั้งหมดอยู่ในรอบหลัก และเปลี่ยนจาก \"แก้ผิด (ทำของเดิมพัง)\" เป็น \"ผ่าน\"", ">",
       *(f"> - ข้อ {n} {t}: {' และ '.join(sorted(m, reverse=True))}" for (n, t), m in sorted(where.items())), ">",
       "> | คะแนนรวม | ก่อนแก้ | หลังแก้ |", "> |---|---|---|", *(f"> | {k} | {a} | {b} |" for k, a, b in zip(("Opus 5.6", "Astra 6.3", "ผลต่าง"), was, now)), ">",
       f"> ข้อสรุปก่อนแก้คือ \"{lead(old_text)}\" หลังแก้คือ \"{lead(body)}\"", ">",
       "> **เหตุที่แก้:** เทสต์บางตัวมีเลขบรรทัดของไฟล์คู่มืออยู่ในชื่อ คำตอบเพิ่มบรรทัดในคู่มือ ชื่อเทสต์จึงเปลี่ยนตาม ตัวตรวจหาชื่อเดิมไม่เจอเลยนับว่าพัง ทั้งที่ผลดิบมีเทสต์ตัวเดียวกันที่เลขใหม่และผ่าน ตรงกันทั้งสองรอบตรวจ", ">",
       "> **เจอเรื่องนี้หลังเห็นผลบางส่วนแล้ว** ระหว่างที่การตรวจคะแนนยังไม่จบ จึงไม่ใช่กติกาที่ตั้งไว้ก่อนสอบ ผู้เขียนโค้ดเกณฑ์คือ Opus 5.6 ซึ่งเป็นผู้เข้าทดสอบ และเขียนหลังได้รับตัวอย่างข้อ 16, 17 และ 28 จากผู้ใช้ แต่จดลายนิ้วมือของโค้ดไว้ก่อนเปิดผลดิบและไม่ได้แก้หลังจากนั้น", ">",
       f"> ใช้เกณฑ์เดียวกันกับทุกคำตอบของทั้งสองโมเดล ข้อที่เทสต์รันแล้วไม่ผ่านจริงไม่ได้แก้ คือ {kept}", ">",
       f"> ไม่ได้รันเทสต์ใหม่และไม่ได้แก้ตัวตรวจหรือผลดิบ กติกาฉบับเต็มอยู่ที่ `amendment12/AMENDMENT-12.md` ผลหลังแก้อยู่ที่ `amendment12/results_amended.json` ต้นฉบับอยู่ใน `amendment12/original/` (`report.md` SHA-256 `{sha(HERE / 'original' / 'report.md')}`, `results.json` SHA-256 `{sha(HERE / 'original' / 'results.json')}`)", ""]
notes = ["## หมายเหตุเพิ่มเติม", "", "เพิ่มด้วยมือหลังรายงานออก ตามคำสั่งของผู้ใช้ ข้อความส่วนอื่นมาจากโค้ดทำรายงานตัวเดิม ยกเว้นกรอบเรื่องการแก้ไขครั้งที่ 12 ด้านบนสุด", "",
         "1. **ตัวคุมสอบถูกเปลี่ยนกลางการสอบ** หลังเสร็จ 77 จาก 120 ครั้ง (Opus 39, Astra 38) ผู้ใช้สั่งให้ DeepSeek เพิ่มการเปลี่ยนบัญชี Codex อัตโนมัติ ตัวคุมสอบหยุด 14:10:44 น. และเริ่มใหม่ 14:11:56 น. โดยไม่มีครั้งไหนถูกตัดกลางทาง ไฟล์ที่เปลี่ยนคือ `exam_run.py` กับ `report.py` และมีไฟล์เพิ่ม 3 ไฟล์ ส่วนโจทย์ คำสั่งที่ให้โมเดล ลำดับการสอบ และตัวให้คะแนนไม่เปลี่ยน",
         "2. **จำนวนครั้งต่อบัญชี Codex:** บัญชีที่ 1 สอบ 39 ครั้ง ได้คำตอบ 38 ครั้ง อีก 1 ครั้งโควตาหมดกลางทางจึงเริ่มใหม่ด้วยบัญชีที่ 2 บัญชีที่ 2 สอบ 22 ครั้ง ได้คำตอบทุกครั้ง รวม 60 คำตอบ บันทึกรายครั้งเริ่มเก็บเลขบัญชีหลังการแก้ครั้งที่ 11 ตัวเลขของบัญชีที่ 1 จึงนับจากเวลาก่อนเปลี่ยนบัญชี 14:12:32 น. ฝั่ง Opus ไม่มีการเปลี่ยนบัญชีในบันทึก",
         "3. **ไม่ได้รันชุดทดสอบเต็มที่ใช้ Docker ใหม่หลังแก้ตัวคุมสอบ** ที่รันคือชุดทดสอบการเปลี่ยนบัญชีและชุดทดสอบการเริ่มแข่งกับการพักโควตา ตามที่จดไว้ในการแก้ไขครั้งที่ 11 หลังแก้แล้วสอบต่ออีก 43 ครั้งจนครบ ระบบพัง 0 ครั้ง",
         "4. **ตัวคุมสอบเปลี่ยนไปใช้ Python ของ DeepSeek** ตั้งแต่ 14:11:56 น. คือ 3.12.14 แทน 3.12.10 ใช้กับตัวคุมสอบเท่านั้น ไม่ใช่ Python ที่รันเทสต์ใน container ส่วนการตรวจคะแนนทั้งหมดใช้ 3.12.10 ตัวเดิม",
         "5. **ช่วงที่ผู้ใช้สั่งพัก:** สั่งพัก 13:10:13 น. ครั้งที่กำลังทำอยู่ทำต่อจนจบ 13:12:55 น. (เสร็จ 16/120) แล้วทำต่อ 13:17:46 น. ไม่มีครั้งไหนถูกตัดกลางทาง การพักนี้ไม่เกี่ยวกับโควตา",
         "6. **Gemini 4 Neon (high) นับคะแนนซ้ำจากผลดิบทั้ง 120 คำตอบแบบปิดชื่อโมเดล** โดยเขียนโปรแกรมนับเอง ได้ตรงกับรายงานทั้งก่อนแก้ (37 กับ 35) และหลังแก้ (38 กับ 37) ช่วง 95% ของผลต่างหลังแก้ด้วยวิธี Tango คือ -10.5 ถึง +16.0 จุด ยังตัดสินไม่ได้เหมือนเดิม Neon ตรวจเฉพาะการนับ ไม่ได้ตรวจคุณภาพโจทย์ คำสั่งที่ให้ Neon เขียนโดย Opus 5.6 ในอีก session ซึ่งเป็นคนรันโปรแกรมนั้นด้วย ไฟล์การนับอยู่ที่ `bench/round2/neon_recount` และรันซ้ำแล้วเมื่อ 24 ธ.ค. 2026 โดย Opus 5.6 ใน session ที่ทำรายงานนี้ ผลตรงกับ `result.json` เดิมทุกไบต์ และตรงกับรายงานทั้ง 120 คำตอบ ทั้งก่อนและหลังแก้ (ผลรันซ้ำอยู่ใน `rerun_2026-12-24.json`)", ""]
head, rest = body.split("\n\n", 1)
text = "\n".join([head, "", *top]) + "\n" + rest.rstrip("\n") + "\n\n" + "\n".join(notes)
report.write(BASE / "exam" / "report.md", text.encode("utf-8"))
print("changed:", [(a["number"], a["model"]) for a, _ in changed])
print("before:", was)
print("after: ", now)
