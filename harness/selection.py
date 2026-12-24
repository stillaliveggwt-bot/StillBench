"""The table of how the tasks were chosen (RULES.md section 8), counted from walk_log.jsonl. It reads no result of the two models."""
import json
import re
from collections import Counter

CODES = {"0": "commit ไม่ตรงกับ PR", "1": "ติดตั้งไม่ได้", "2": "เทสต์ผ่านอยู่แล้วก่อนแก้", "3": "แก้จริงแล้วเทสต์ยังไม่ผ่าน", "4": "เกินเวลา เกินหน่วยความจำ หรือรันไม่จบ", "5": "issue มีโค้ดที่ PR เพิ่ม หรือตัวตรวจตัดสินโค้ดแก้จริงไม่ถูก",
         "6": "มีไลบรารีตัวเดียวกันอีกชุดใน image", "9": "ชื่อที่เทสต์ต้องใช้ไม่อยู่ใน issue", "10": "มีเทสต์เป้าหมายที่ไม่อยู่ในรายชื่อของกรรมการ"}
WHY = {"fail": "เห็นว่าไม่แฟร์", "unusable": "ไม่มีคำตัดสินที่ใช้ได้", "tool gave data": "เครื่องมือที่ปิดไม่ได้ให้ข้อมูลจริง"}


def table(log, n, added):
    """log: walk_log.jsonl. n: the number of tasks that were locked. added: how many of them are from the projects of amendment 3."""
    rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    done = {(r["event"], r["repo"], r["pr"]): r for r in rows if r["event"] in ("first", "built", "last") and r.get("result") != "ERROR"}  # as walk.py reads it
    of = lambda e: [r for (k, *_), r in done.items() if k == e]
    first, built, last = of("first"), of("built"), of("last")

    def judge(rs):
        no = Counter("PR ไม่ได้เพิ่มหรือแก้ฟังก์ชันเทสต์" if not (m := re.match(r"10 \w+: ([^:]+):", r["result"])) else WHY.get(m[1], m[1]) for r in rs if not r["accepted"])
        return ", ".join(f"{k} {c}" for k, c in no.most_common()) or "-"
    passed = [sum(r["accepted"] for r in first), sum(r["result"] == "PASS" for r in built), sum(r["accepted"] for r in last)]
    codes = Counter(re.match(r"\d+", r["result"])[0] for r in built if r["result"] != "PASS")
    skipped = [r for r in rows if r["event"] == "skipped"]
    o = ["", "## การคัดโจทย์", "", "| ขั้น | บั๊กที่ตรวจ | ผ่าน | ตก | เหตุที่ตก |", "|---|---|---|---|---|"]
    for name, rs, ok, why in (("กรรมการ 1 Sonnet 5.6", first, passed[0], judge(first)), ("Docker และเกณฑ์ข้อ 9", built, passed[1], "ดูตารางถัดไป" if codes else "-"), ("กรรมการ 2 Gemini 4 Neon", last, passed[2], judge(last))):
        o.append(f"| {name} | {len(rs)} | {ok} | {len(rs) - ok} | {why} |")
    o += ["", f"ผ่านครบทุกขั้น {passed[2]} ข้อ ใช้ {n} ข้อแรกตามลำดับที่ล็อกไว้ เป็นโจทย์จากรายชื่อ repo เดิม {n - added} ข้อ จากรายชื่อที่เพิ่มทีหลัง {added} ข้อ"]
    if codes:
        o += ["", "| รหัสที่ตกใน Docker | ความหมาย | จำนวน |", "|---|---|---|"] + [f"| {k} | {CODES.get(k, '-')} | {codes[k]} |" for k in sorted(codes, key=int)]
    return [*o, "", f"repo ที่ถูกข้ามเพราะสภาพแวดล้อมล้มเหลว 2 บั๊กติดกัน: {len(skipped)}" + (f" ({', '.join(r['repo'] for r in skipped)})" if skipped else "")]
