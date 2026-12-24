"""Runs pytest like `python -m pytest`, and writes each test's outcome as one JSON line.
Usage: run_tests.py <out.jsonl> <0, or 1 to add the full message of every failure> <pytest args>"""
import json
import os
import sys


class Report:
    def __init__(self, path, full):
        self.out, self.encode, self.stopped, self.full = open(path, "a", buffering=1, encoding="utf-8", errors="replace"), json.JSONEncoder().encode, False, full
        self.write = self.out.write  # both taken now: a test may replace json.dumps while a report is written

    def line(self, **d):
        self.write(self.encode(d) + "\n")

    def text(self, report):
        if not (self.full and report.outcome == "failed"):
            return {}
        return {"text": str(getattr(report, "longreprtext", "") or "")[-400000:], "printed": "\n".join(str(v) for _, v in getattr(report, "sections", []))[-400000:]}

    def pytest_runtest_logreport(self, report):
        self.line(id=report.nodeid, when=report.when, outcome=report.outcome, x=hasattr(report, "wasxfail"), **self.text(report))

    def pytest_collectreport(self, report):
        if report.failed:
            self.line(collect=report.nodeid, **self.text(report))

    def pytest_keyboard_interrupt(self):  # Ctrl-C and pytest.exit()
        self.stopped = True

    def pytest_internalerror(self):
        self.stopped = True

    def pytest_sessionfinish(self, session, exitstatus):
        self.line(done=int(exitstatus), stopped=bool(self.stopped or getattr(session, "shouldstop", False) or getattr(session, "shouldfail", False)))


if __name__ == "__main__":  # processes that a test starts load this file again and must not run this part
    import pytest  # before the project's folder is on the path: a file named pytest.py there must not take its place
    sys.path[0] = os.getcwd()
    report = Report(sys.argv[1], sys.argv[2] == "1")
    code = pytest.main(sys.argv[3:], plugins=[report])
    report.line(exit=int(code))
    sys.exit(int(code))
