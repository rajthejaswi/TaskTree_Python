"""Filters for the Active tab (formerly the Focus tab): show the tasks that match several filters at once.

Filters are kept in order (settings["focus_filters"], a list of {"key", "values"}): the column header shows
each filter's number (Realm ①, NextDue ②, ...). Inside one filter any chosen value matches; a task must
match every filter; their parents stay visible, greyed, for context. Done tasks are never shown. Dates are matched on the task's own NextDue / Deadline.
"""
from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

# Columns that can be filtered, in the order of the request; title as in the header.
FILTER_KEYS = ("context", "category", "verb", "followup", "complete_by", "assigned_to", "info")
# The Info column filters on whether a task can start now ("Waits for" links, see deps.py).
READY_KEY = "info"
READY_CHOICES = [("ready", "Ready (can start now)"), ("blocked", "Blocked (waits for other tasks)")]
READY_LABEL = dict(READY_CHOICES)
DATE_KEYS = ("followup", "complete_by")
BLANK = ""                                   # the "(blank)" choice for text columns

DATE_CHOICES = [
    ("overdue", "Before today (overdue)"),
    ("today", "Today"),
    ("tomorrow", "Tomorrow"),
    ("this_week", "This week (today to Sunday)"),
    ("next_7", "Next 7 days"),
    ("next_30", "Next 30 days"),
    ("later", "Later than 30 days"),
    ("none", "No date"),
]
DATE_LABEL = dict(DATE_CHOICES)


def number(n: int) -> str:
    """1 -> '①' ... 20 -> '⑳', then '(21)'."""
    return chr(0x2460 + n - 1) if 1 <= n <= 20 else f"({n})"


def date_bucket_match(iso: str, bucket: str, today: date) -> bool:
    if bucket == "none":
        return not iso
    if not iso:
        return False
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return False
    if bucket == "overdue":
        return d < today
    if bucket == "today":
        return d == today
    if bucket == "tomorrow":
        return d == today + timedelta(days=1)
    if bucket == "this_week":
        return today <= d <= today + timedelta(days=6 - today.weekday())
    if bucket == "next_7":
        return today <= d <= today + timedelta(days=7)
    if bucket == "next_30":
        return today <= d <= today + timedelta(days=30)
    if bucket == "later":
        return d > today + timedelta(days=30)
    return False


def value_of(t: dict, key: str) -> str:
    if key == READY_KEY:
        return "blocked" if t.get("blocked") else "ready"
    return (t.get(key) or "").strip()


def matches_one(t: dict, f: dict, today: date) -> bool:
    key, values = f["key"], f.get("values") or []
    if not values:
        return True
    if key in DATE_KEYS:
        return any(date_bucket_match(value_of(t, key), b, today) for b in values)
    v = value_of(t, key).casefold()
    return any(v == x.casefold() for x in values)


def matches(t: dict, filters: list, today: date, skip: int | None = None) -> bool:
    """True if the task passes every filter (except the one at index `skip`, for counting choices)."""
    return all(matches_one(t, f, today) for i, f in enumerate(filters) if i != skip)


def candidates(tasks: dict, view_of) -> list:
    """Tasks the filters can show: not done, and not in the Done tab."""
    return [t for t in tasks.values() if not t["done"] and view_of(t) != "done"]


def choices(key: str, pool: list, filters: list, today: date, known=()) -> list:
    """[(value, label, count)] for the filter dialog. Counts are among tasks matching the other filters."""
    idx = next((i for i, f in enumerate(filters) if f["key"] == key), None)
    chosen = set(next((f["values"] for f in filters if f["key"] == key), []))
    rest = [t for t in pool if matches(t, filters, today, skip=idx)]
    if key in DATE_KEYS:
        return [(b, label, sum(1 for t in rest if date_bucket_match(value_of(t, key), b, today)))
                for b, label in DATE_CHOICES]
    if key == READY_KEY:
        return [(v, label, sum(1 for t in rest if value_of(t, key) == v)) for v, label in READY_CHOICES]
    counts: dict = {}
    names: dict = {}
    for t in rest:
        v = value_of(t, key)
        counts[v.casefold()] = counts.get(v.casefold(), 0) + 1
        names.setdefault(v.casefold(), v)
    for v in list(known) + list(chosen):
        names.setdefault(v.casefold(), v)
    out = [(names[k], names[k] or "(blank)", counts.get(k, 0)) for k in names
           if counts.get(k, 0) or names[k] in chosen]
    out.sort(key=lambda c: (c[0] == BLANK, c[0].casefold()))
    return out


def describe(f: dict) -> str:
    vals = f.get("values") or []
    if f["key"] in DATE_KEYS:
        words = [DATE_LABEL.get(v, v) for v in vals]
    elif f["key"] == READY_KEY:
        words = [READY_LABEL.get(v, v).split(" (")[0] for v in vals]
    else:
        words = [v or "(blank)" for v in vals]
    text = ", ".join(words)
    return text if len(text) <= 40 else text[:38] + "…"


def set_filter(filters: list, key: str, values: list) -> list:
    """Return the new filter list: a new filter goes last; changing one keeps its place; none removes it."""
    out = [dict(f) for f in filters]
    i = next((k for k, f in enumerate(out) if f["key"] == key), None)
    if not values:
        if i is not None:
            out.pop(i)
        return out
    if i is None:
        out.append({"key": key, "values": list(values)})
    else:
        out[i]["values"] = list(values)
    return out


# ============================================================================ widgets
class FocusFilterDialog(QDialog):
    """Tick the values to show for one column. Also offers sorting by that column."""

    def __init__(self, parent, title: str, opts: list, chosen: list, order_no: int | None):
        super().__init__(parent)
        self.setWindowTitle(f"Filter: {title}")
        self.sort_request = None                 # "asc" / "desc" if a sort button was pressed
        lay = QVBoxLayout(self)
        head = (f"Filter {number(order_no)} on {title}" if order_no else f"Filter on {title}")
        lay.addWidget(QLabel(f"<b>{head}</b><br>Show tasks matching any ticked choice "
                             "(and every other filter). Counts are for the other filters."))
        self.list = QListWidget(self)
        sel = set(chosen)
        for value, label, count in opts:
            it = QListWidgetItem(f"{label}   ({count})")
            it.setData(Qt.ItemDataRole.UserRole, value)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if value in sel else Qt.CheckState.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        if not opts:
            lay.addWidget(QLabel("No tasks to choose from with the other filters."))

        row = QHBoxLayout()
        for text, how in (("Sort A\u2192Z", "asc"), ("Sort Z\u2192A", "desc")):
            b = QPushButton(text, self)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, h=how: self._sort(h))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        clear = bb.addButton("Clear this filter", QDialogButtonBox.ButtonRole.ResetRole)
        clear.clicked.connect(self._clear)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(360, min(520, 170 + 26 * max(3, len(opts))))

    def _clear(self):
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.CheckState.Unchecked)
        self.accept()

    def _sort(self, how):
        self.sort_request = how
        self.reject()

    def values(self) -> list:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]


class FocusBar(QWidget):
    """The filters in order, above the tabs: click one to change it, ✕ to remove it."""
    editRequested = Signal(str)
    removeRequested = Signal(str)
    clearRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(2, 2, 2, 2)
        self.lay.setSpacing(4)

    def show_filters(self, filters: list, titles: dict, shown: int, total: int, what: str = "open tasks"):
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w is not None:
                w.hide()                   # gone from view at once; deleted at the next event loop pass
                w.deleteLater()
        if not filters:
            self.lay.addWidget(QLabel(
                "Click a column name (Realm, Category, Verb, NextDue, Deadline, Assigned; Info for Ready / Blocked) to filter; "
                "click the small arrow area at its right end to sort. "
                "A task must match every filter; the header shows the order they were added."))
            self.lay.addStretch(1)
            return
        for n, f in enumerate(filters, 1):
            b = QToolButton(self)
            b.setText(f"{number(n)} {titles[f['key']]}: {describe(f)}")
            b.setToolTip("Change this filter")
            b.clicked.connect(lambda _=False, k=f["key"]: self.editRequested.emit(k))
            self.lay.addWidget(b)
            x = QToolButton(self)
            x.setText("\u2715")
            x.setToolTip("Remove this filter")
            x.setAutoRaise(True)
            x.clicked.connect(lambda _=False, k=f["key"]: self.removeRequested.emit(k))
            self.lay.addWidget(x)
        self.lay.addStretch(1)
        self.lay.addWidget(QLabel(f"{shown} of {total} {what}"))
        c = QPushButton("Clear all", self)
        c.setAutoDefault(False)
        c.clicked.connect(self.clearRequested.emit)
        self.lay.addWidget(c)
