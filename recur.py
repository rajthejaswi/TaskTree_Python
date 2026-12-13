"""Repeating tasks: the repeat rule and the next NextDue date.

A rule is stored in tasks.recur as a small subset of the calendar standard (RFC 5545 RRULE),
the same text in the desktop and phone apps ('' = doesn't repeat):

    FREQ=DAILY;INTERVAL=2                     every 2 days
    FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,TH        every week on Monday and Thursday
    FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=15     every month on the 15th (the last day in shorter months)
    FREQ=MONTHLY;INTERVAL=1;BYDAY=2TU         every month on the 2nd Tuesday (-1TU = the last Tuesday)
    FREQ=YEARLY;INTERVAL=1                    every year on the same day as the current NextDue
    ...;FROM=DONE                             count from the day it is ticked, not from its NextDue

The phone app has the same logic in data/Recur.kt; tests/recur_cases.json keeps the two in step.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]          # index = date.weekday()
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
UNIT = {"DAILY": ("day", "days"), "WEEKLY": ("week", "weeks"),
        "MONTHLY": ("month", "months"), "YEARLY": ("year", "years")}


def parse(rule: str) -> dict | None:
    """'FREQ=WEEKLY;BYDAY=MO' -> {'FREQ': 'WEEKLY', 'INTERVAL': 1, 'BYDAY': ['MO'], ...}; None if no rule."""
    if not rule or not rule.strip():
        return None
    r: dict = {}
    for part in rule.strip().upper().split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            r[k.strip()] = v.strip()
    if r.get("FREQ") not in FREQS:
        return None
    try:
        r["INTERVAL"] = max(1, min(999, int(r.get("INTERVAL", "1"))))
    except ValueError:
        r["INTERVAL"] = 1
    days = [d for d in r.get("BYDAY", "").split(",") if d]
    r["BYDAY"] = days
    try:
        r["BYMONTHDAY"] = int(r["BYMONTHDAY"]) if r.get("BYMONTHDAY") else None
    except ValueError:
        r["BYMONTHDAY"] = None
    r["FROM_DONE"] = r.get("FROM") == "DONE"
    return r


def build(freq: str, interval: int = 1, byday=None, bymonthday: int | None = None,
          from_done: bool = False) -> str:
    parts = [f"FREQ={freq}", f"INTERVAL={max(1, int(interval))}"]
    if byday:
        parts.append("BYDAY=" + ",".join(byday))
    if bymonthday:
        parts.append(f"BYMONTHDAY={bymonthday}")
    if from_done:
        parts.append("FROM=DONE")
    return ";".join(parts)


# ------------------------------------------------------------------ dates
def _add_months(y: int, m: int, k: int) -> tuple[int, int]:
    n = y * 12 + (m - 1) + k
    return n // 12, n % 12 + 1


def _clamp(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def _nth_weekday(y: int, m: int, n: int, wd: int) -> date | None:
    """n-th (1..5, or -1 = last) weekday wd of a month; None if that month has no such day."""
    if n == -1:
        last = date(y, m, calendar.monthrange(y, m)[1])
        return last - timedelta(days=(last.weekday() - wd) % 7)
    first = date(y, m, 1)
    d = first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))
    return d if d.month == m else None


def _split_byday(code: str) -> tuple[int | None, int]:
    """'2TU' -> (2, 1); '-1FR' -> (-1, 4); 'MO' -> (None, 0)."""
    wd = DAYS.index(code[-2:])
    n = code[:-2]
    return (int(n) if n else None), wd


def next_after(rule: dict, base: date) -> date:
    """The first date the rule gives strictly after `base`, with `base` as the anchor
    (week / month / year count, and the day used when the rule doesn't name one)."""
    f, k = rule["FREQ"], rule["INTERVAL"]
    if f == "DAILY":
        return base + timedelta(days=k)
    if f == "WEEKLY":
        days = sorted({DAYS.index(c[-2:]) for c in rule["BYDAY"] if c[-2:] in DAYS})
        if not days:
            return base + timedelta(weeks=k)
        week0 = base - timedelta(days=base.weekday())
        for i in range(1, 7 * k + 8):
            d = base + timedelta(days=i)
            weeks = ((d - timedelta(days=d.weekday())) - week0).days // 7
            if weeks % k == 0 and d.weekday() in days:
                return d
        return base + timedelta(weeks=k)                    # not reached
    if f == "MONTHLY":
        nth = [c for c in rule["BYDAY"] if c[:-2]]
        for step in range(0, 12 * k * 5 + 1, k):            # this month first, then every k months
            y, m = _add_months(base.year, base.month, step)
            if nth:
                n, wd = _split_byday(nth[0])
                d = _nth_weekday(y, m, n, wd)
                if d is None:                               # e.g. no 5th Tuesday this month
                    continue
            else:
                d = _clamp(y, m, rule["BYMONTHDAY"] or base.day)
            if d > base:
                return d
        return base + timedelta(days=30 * k)                # not reached
    # YEARLY: the same month and day as base (29 Feb -> 28 Feb in other years)
    return _clamp(base.year + k, base.month, base.day)


def first_on_or_after(rule: dict, start: date) -> date:
    """First date the rule gives on or after `start` (when a repeat is set on a task with no NextDue)."""
    if rule["FREQ"] in ("DAILY", "YEARLY") or (rule["FREQ"] == "WEEKLY" and not rule["BYDAY"]):
        return start
    if rule["FREQ"] == "MONTHLY" and not rule["BYDAY"] and not rule["BYMONTHDAY"]:
        return start
    return next_after(rule, start - timedelta(days=1))


def advance(rule: dict, nextdue: date | None, today: date, skip: bool = False) -> date:
    """The new NextDue when the task is ticked done today (or skipped).

    From the due date: the next date after the current NextDue, jumping past any missed ones so the
    result is after today. From when done: the next date after today. A skip always moves on from
    the current NextDue (it isn't a completion)."""
    if rule["FROM_DONE"] and not skip:
        return next_after(rule, today)
    d = next_after(rule, nextdue or today)
    guard = 0
    while d <= today and guard < 10000:
        d = next_after(rule, d)
        guard += 1
    return d


# ------------------------------------------------------------------ words
def _ordinal(n: int) -> str:
    if n == -1:
        return "last"
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def describe(rule_text: str) -> str:
    """'FREQ=WEEKLY;INTERVAL=2;BYDAY=MO' -> 'Every 2 weeks on Mon'."""
    r = parse(rule_text)
    if not r:
        return ""
    f, k = r["FREQ"], r["INTERVAL"]
    one, many = UNIT[f]
    head = {"DAILY": "Daily", "WEEKLY": "Weekly", "MONTHLY": "Monthly", "YEARLY": "Yearly"}[f] \
        if k == 1 else f"Every {k} {many}"
    if f == "WEEKLY" and r["BYDAY"]:
        codes = [c[-2:] for c in r["BYDAY"] if c[-2:] in DAYS]
        if sorted(codes, key=DAYS.index) == DAYS[:5] and k == 1:
            head = "Every weekday"
        else:
            head += " on " + ", ".join(DAY_NAMES[DAYS.index(c)] for c in sorted(codes, key=DAYS.index))
    elif f == "MONTHLY":
        nth = [c for c in r["BYDAY"] if c[:-2]]
        if nth:
            n, wd = _split_byday(nth[0])
            head += f" on the {_ordinal(n)} {DAY_NAMES[wd]}"
        elif r["BYMONTHDAY"]:
            head += f" on the {_ordinal(r['BYMONTHDAY'])}"
    if r["FROM_DONE"]:
        head += ", counted from when done"
    return head


def presets(d: date) -> list[tuple[str, str]]:
    """Common choices for a task whose NextDue is d: [(label, rule)]."""
    wd = DAYS[d.weekday()]
    nth = (d.day - 1) // 7 + 1
    last = d.day + 7 > calendar.monthrange(d.year, d.month)[1]
    out = [("Daily", build("DAILY")),
           ("Every weekday (Mon–Fri)", build("WEEKLY", byday=DAYS[:5])),
           (f"Weekly on {DAY_NAMES[d.weekday()]}", build("WEEKLY", byday=[wd])),
           (f"Every 2 weeks on {DAY_NAMES[d.weekday()]}", build("WEEKLY", 2, byday=[wd])),
           (f"Monthly on the {_ordinal(d.day)}", build("MONTHLY", bymonthday=d.day))]
    if nth <= 4:
        out.append((f"Monthly on the {_ordinal(nth)} {DAY_NAMES[d.weekday()]}",
                    build("MONTHLY", byday=[f"{nth}{wd}"])))
    if last:
        out.append((f"Monthly on the last {DAY_NAMES[d.weekday()]}", build("MONTHLY", byday=[f"-1{wd}"])))
    out.append((f"Yearly on {MONTH_NAMES[d.month - 1]} {d.day}", build("YEARLY")))
    return out
