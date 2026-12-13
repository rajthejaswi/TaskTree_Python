"""Repeat dialog: choose how a task repeats (see recur.py for the rules)."""
from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout,
                               QHBoxLayout, QLabel, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

import recur

CUSTOM = "custom"
ORDINALS = [("1st", 1), ("2nd", 2), ("3rd", 3), ("4th", 4), ("last", -1)]


def strip_from(rule: str) -> str:
    return ";".join(p for p in (rule or "").split(";") if p and p.upper() != "FROM=DONE")


def first_date_for(rule: str, nextdue_iso: str, today: date | None = None) -> str:
    """NextDue to use when a repeat is set: the task's own, else the rule's first date from today."""
    if nextdue_iso:
        return nextdue_iso
    r = recur.parse(rule)
    return recur.first_on_or_after(r, today or date.today()).isoformat() if r else ""


class RepeatDialog(QDialog):
    """Pick a repeat rule. `base` is the task's NextDue (or today): the presets are worded from it."""

    def __init__(self, parent, rule: str, base: date):
        super().__init__(parent)
        self.setWindowTitle("Repeat")
        self.base = base
        lay = QVBoxLayout(self)

        self.combo = QComboBox(self)
        self.combo.addItem("Doesn't repeat", "")
        for label, r in recur.presets(base):
            self.combo.addItem(label, r)
        self.combo.addItem("Custom…", CUSTOM)
        lay.addWidget(self.combo)

        # ---- custom
        self.custom = QWidget(self)
        g = QGridLayout(self.custom)
        g.setContentsMargins(0, 4, 0, 0)
        g.addWidget(QLabel("Every"), 0, 0)
        self.every = QSpinBox(self.custom)
        self.every.setRange(1, 99)
        g.addWidget(self.every, 0, 1)
        self.unit = QComboBox(self.custom)
        for f in recur.FREQS:
            self.unit.addItem(recur.UNIT[f][1], f)
        g.addWidget(self.unit, 0, 2)

        self.days_box = QWidget(self.custom)
        dh = QHBoxLayout(self.days_box)
        dh.setContentsMargins(0, 0, 0, 0)
        self.day_checks = []
        for name in recur.DAY_NAMES:
            cb = QCheckBox(name, self.days_box)
            cb.toggled.connect(self._update)
            dh.addWidget(cb)
            self.day_checks.append(cb)
        g.addWidget(self.days_box, 1, 0, 1, 4)

        self.month_box = QWidget(self.custom)
        mg = QGridLayout(self.month_box)
        mg.setContentsMargins(0, 0, 0, 0)
        self.on_day = QRadioButton("On day", self.month_box)
        self.on_nth = QRadioButton("On the", self.month_box)
        grp = QButtonGroup(self.month_box)
        grp.addButton(self.on_day)
        grp.addButton(self.on_nth)
        self.mday = QSpinBox(self.month_box)
        self.mday.setRange(1, 31)
        self.nth = QComboBox(self.month_box)
        for label, n in ORDINALS:
            self.nth.addItem(label, n)
        self.nth_day = QComboBox(self.month_box)
        for i, name in enumerate(recur.DAY_NAMES):
            self.nth_day.addItem(name, recur.DAYS[i])
        mg.addWidget(self.on_day, 0, 0)
        mg.addWidget(self.mday, 0, 1)
        mg.addWidget(QLabel("(the last day in shorter months)"), 0, 2, 1, 2)
        mg.addWidget(self.on_nth, 1, 0)
        mg.addWidget(self.nth, 1, 1)
        mg.addWidget(self.nth_day, 1, 2)
        g.addWidget(self.month_box, 2, 0, 1, 4)
        lay.addWidget(self.custom)

        self.from_done = QCheckBox("Count from when I tick it done (instead of from its NextDue)", self)
        lay.addWidget(self.from_done)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._load(rule)
        for w in (self.combo, self.unit, self.nth, self.nth_day):
            w.currentIndexChanged.connect(self._update)
        for w in (self.every, self.mday):
            w.valueChanged.connect(self._update)
        for w in (self.on_day, self.on_nth, self.from_done):
            w.toggled.connect(self._update)
        self._update()

    # ---- load the current rule into the controls
    def _load(self, rule: str):
        r = recur.parse(rule)
        self.from_done.setChecked(bool(r and r["FROM_DONE"]))
        wd = self.base.weekday()
        self.every.setValue(1)
        self.unit.setCurrentIndex(1)                       # weeks
        for i, cb in enumerate(self.day_checks):
            cb.setChecked(i == wd)
        self.on_day.setChecked(True)
        self.mday.setValue(self.base.day)
        n = (self.base.day - 1) // 7 + 1
        self.nth.setCurrentIndex(min(n, 4) - 1 if n <= 4 else 4)
        self.nth_day.setCurrentIndex(wd)
        if not r:
            self.combo.setCurrentIndex(0)
            return
        i = self.combo.findData(strip_from(rule).upper())
        if i < 0:
            i = self.combo.findData(CUSTOM)
        self.combo.setCurrentIndex(i)
        self.every.setValue(r["INTERVAL"])
        self.unit.setCurrentIndex(recur.FREQS.index(r["FREQ"]))
        if r["FREQ"] == "WEEKLY" and r["BYDAY"]:
            days = {c[-2:] for c in r["BYDAY"]}
            for i, cb in enumerate(self.day_checks):
                cb.setChecked(recur.DAYS[i] in days)
        if r["FREQ"] == "MONTHLY":
            nth = [c for c in r["BYDAY"] if c[:-2]]
            if nth:
                self.on_nth.setChecked(True)
                self.nth.setCurrentIndex(max(0, self.nth.findData(int(nth[0][:-2]))))
                self.nth_day.setCurrentIndex(recur.DAYS.index(nth[0][-2:]))
            elif r["BYMONTHDAY"]:
                self.mday.setValue(r["BYMONTHDAY"])

    # ---- the rule the controls describe
    def rule(self) -> str:
        data = self.combo.currentData()
        if data == "":
            return ""
        fd = self.from_done.isChecked()
        if data != CUSTOM:
            return data + (";FROM=DONE" if fd else "")
        f = self.unit.currentData()
        k = self.every.value()
        if f == "WEEKLY":
            days = [recur.DAYS[i] for i, cb in enumerate(self.day_checks) if cb.isChecked()]
            return recur.build(f, k, byday=days or None, from_done=fd)
        if f == "MONTHLY":
            if self.on_nth.isChecked():
                return recur.build(f, k, byday=[f"{self.nth.currentData()}{self.nth_day.currentData()}"], from_done=fd)
            return recur.build(f, k, bymonthday=self.mday.value(), from_done=fd)
        return recur.build(f, k, from_done=fd)

    def _update(self, *_):
        custom = self.combo.currentData() == CUSTOM
        self.custom.setVisible(custom)
        f = self.unit.currentData()
        self.days_box.setVisible(custom and f == "WEEKLY")
        self.month_box.setVisible(custom and f == "MONTHLY")
        repeats = self.combo.currentData() != ""
        self.from_done.setEnabled(repeats)
        rule = self.rule()
        r = recur.parse(rule)
        if not r:
            self.summary.setText("This task doesn't repeat.")
        else:
            d, nxt = self.base, []
            for _ in range(3):
                d = recur.next_after(r, d)
                nxt.append(f"{recur.DAY_NAMES[d.weekday()]} {d.day} {recur.MONTH_NAMES[d.month - 1]} {d.year}")
            how = ("Ticking it done moves NextDue on from the day you tick it."
                   if r["FROM_DONE"] else "Ticking it done moves NextDue to the next date after today.")
            self.summary.setText(f"<b>{recur.describe(rule)}</b><br>After "
                                 f"{self.base.isoformat()}: {', '.join(nxt)}<br>{how}")
        self.adjustSize()
