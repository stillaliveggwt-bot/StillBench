# YaamBench

Two coding models fixed the same 40 real bugs. Hidden tests decided who passed.

**Result: too close to call.** Claude Opus 5.6 passed 38 of 40 and GPT-6.3 Astra passed 37 of 40. The 95% interval for the difference is -8 to +12 points, so this run does not show that either model is better.

| | Opus 5.6 | Astra 6.3 |
|---|---|---|
| **Passed** (95% interval) | **38/40** (88–100%) | **37/40** (82–100%) |
| Before a grading fix ([why](#the-grading-fix)) | 37/40 | 35/40 |
| Same outcome in all 3 attempts, 10 repeated tasks | 9/10 | 10/10 |
| Median time per task | 1.65 min | 2.63 min |
| Median cost per task, at API prices | $0.43 | $0.53 |

*Yaam* (ยาม) is Thai for a security guard.

> **Conflict of interest:** the benchmark was written and run by Claude Opus 5.6, one of the two contestants, working for a human who made the decisions. That is why only tests decide the score, the rules were locked with hashes before the first run, and the raw results are here for you to recount.

## How it worked

- **Tasks:** 40 bugs from 25 open-source Python projects, all fixed after 1 November 2026. Two other models, Sonnet 5.6 and Gemini 4 Neon, screened them for fairness first.
- **What a model got:** the repository before the fix, the issue text, and one tool that runs shell commands in a container without internet access.
- **Limits:** 40 minutes and 150 commands per task. Both ran at `high` effort, Opus in Claude Code 2.1.337 and Astra in Codex CLI 0.177.3.
- **Passing:** every test for the bug passes, and every existing test that must keep working still does.
- **Runs:** 80 in the main round, plus 40 that repeat 10 tasks to measure stability. Only the main round counts towards the score.
- **Grading:** every answer was graded twice in fresh containers. The two gradings never disagreed.

## Where they failed

All five failures ran and failed a real test:

| Task | Failed | What happened |
|---|---|---|
| [trafilatura 1164](https://github.com/adbar/trafilatura/pull/1164) | Opus | Chose a different design from the one the issue proposed, and counted repeats within a page differently |
| [harness-sdk 5792](https://github.com/strands-agents/harness-sdk/pull/5792) | Opus | Added its own extra condition. Without it, it passed both repeats |
| [python-sdk 331](https://github.com/openfga/python-sdk/pull/331) | Astra | Changed an internal function that existing tests call, and edited those tests to match |
| [anyio 1550](https://github.com/agronholm/anyio/pull/1550) | Astra | Changed how idle threads are reused, and edited the existing test that caught it. Same in all 3 attempts |
| [posthog-python 1299](https://github.com/PostHog/posthog-python/pull/1299) | Astra | Subtracted tokens that some responses never included. Same in all 3 attempts |

Looking through the patches afterwards, Astra changed or deleted lines in existing tests in 17 of its 40 main-round answers, and Opus in 9. That is often legitimate, because some old tests describe the bug. This count was not planned in the rules. `python extras/test_edits.py` repeats it.

## The grading fix

Some tests carry the line number of a documentation file in their name. When an answer added a line to that file, the test ran under a new name, and the grader reported the old one as broken although it passed.

This affected 3 of 120 answers: one task for both models, and one more for Astra. They now count as passed. **We found this after seeing part of the results**, so it is not a rule set in advance. The conclusion is the same either way. The details are in [`amendment12/`](amendment12/AMENDMENT-12.md).

## Check it yourself

This recounts all 120 answers from the raw test results in a few seconds, with only Python 3.12:

```
cd neon_recount
python count.py manifest.json my_result.json
```

Gemini 4 Neon wrote `count.py` from the rules, without being told which models X and Y were or what the score was. `key.json` says who is who. This checks the counting, not whether the tasks or the grading fix are fair.

## Limits you should know about

- **The tasks were too easy for these models.** Both passed 35 of 40, so only 5 tasks tell them apart.
- **These are not the products as people use them.** Both had one tool and nothing else, which may hurt Astra more, since it normally calls tools by writing JavaScript.
- **The exam runner was changed after 77 of 120 runs,** to switch Codex accounts when the quota ran out. It happened once. Tasks, prompts and the grader did not change.
- **Opus has about 5 months of newer training data.**
- **Python only.** Do not read this as a result for other languages or kinds of work.

## What is in here

| Folder | Contents |
|---|---|
| [`exam/report.md`](exam/report.md) | The full report, in Thai |
| [`RULES.md`](RULES.md) | The locked rules with every later amendment, in Thai |
| `exam/r1`, `r2`, `r3` | Every answer: patch, commands, reply and both raw gradings |
| `tasks/` | The tests that decide each task |
| `harness/`, `docker/` | The code that ran and graded the exam |
| `selection/`, `judge/`, `rule9/` | How the 40 bugs were chosen |
| `neon_recount/` | The independent recount |

The harness is here to be read. It was written for one Windows computer and does not run elsewhere without changes. [NOTICE.md](NOTICE.md) lists what was left out of this copy, and which parts the MIT license does not cover.

## สรุปภาษาไทย

ให้ Opus 5.6 กับ Astra 6.3 แก้บั๊กจริง 40 ข้อเหมือนกัน แล้วใช้เทสต์ลับตัดสิน Opus ผ่าน 38 ข้อ Astra ผ่าน 37 ข้อ **ยังบอกไม่ได้ว่าใครเก่งกว่า** รายงานเต็มอยู่ที่ [`exam/report.md`](exam/report.md)
