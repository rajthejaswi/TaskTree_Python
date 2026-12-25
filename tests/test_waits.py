"""Run: python -m pytest tests/test_waits.py  (same cases as the phone app's WaitsTest.kt)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import deps  # noqa: E402

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "waits_cases.json"), encoding="utf-8"))


def test_blocked():
    for c in CASES["cases"]:
        tasks = {t["id"]: t for t in c["tasks"]}
        got = {str(k): sorted(v) for k, v in deps.blocked_by(tasks, c["links"]).items()}
        assert got == c["blocked"], c["name"]


def test_cycles():
    links = CASES["cycles"]["links"]
    for task, waits_for, expect in CASES["cycles"]["checks"]:
        assert deps.would_cycle(links, task, waits_for) is expect, (task, waits_for)
