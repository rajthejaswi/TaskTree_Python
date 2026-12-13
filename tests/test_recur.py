"""Checks recur.py against tests/recur_cases.json (the phone app checks data/Recur.kt against the same file).

Run:  python -m pytest tests   or   python tests/test_recur.py
"""
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import recur  # noqa: E402

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "recur_cases.json"), encoding="utf-8"))


def _d(s):
    return date.fromisoformat(s) if s else None


def test_advance():
    for c in CASES["advance"]:
        got = recur.advance(recur.parse(c["rule"]), _d(c["nextdue"]), _d(c["today"]), c["skip"])
        assert got.isoformat() == c["want"], c


def test_describe():
    for c in CASES["describe"]:
        assert recur.describe(c["rule"]) == c["want"], c


def test_first_on_or_after():
    for c in CASES["first"]:
        assert recur.first_on_or_after(recur.parse(c["rule"]), _d(c["start"])).isoformat() == c["want"], c


def test_presets():
    for c in CASES["presets"]:
        assert [list(p) for p in recur.presets(_d(c["date"]))] == c["want"], c


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all recur cases pass")
