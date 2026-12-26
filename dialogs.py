"""Task detail dialog and Settings dialog."""
from __future__ import annotations

import copy
import os
import re
import socket
import tempfile
from datetime import date

from PySide6.QtCore import QByteArray, QUrl, Qt, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QKeySequence,
                           QShortcut, QTextCharFormat, QTextListFormat)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QCompleter,
                               QDialog, QDialogButtonBox, QFileDialog,
                               QFontComboBox, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSizePolicy, QSpinBox, QSplitter,
                               QTabWidget, QTextEdit, QToolButton, QVBoxLayout,
                               QWidget)

import cloud
import deps
from db import DONE as DONE_VIEW
import recur
from repeat_ui import RepeatDialog, first_date_for
from version import APP_VERSION
from widgets import (COLUMNS, OLD_COLUMN_KEYS, ICON_ATTACH as ICON_ATT, FileDropList, NullableDateEdit,
                     PrioritySpin, TIME_KEYS, TimeEdit, make_lookup_combo)

DEFAULT_SETTINGS = {
    "app_name": "My Task List",
    "font_family": "Segoe UI",
    "font_size": 9,
    "ui_font_size": 9,
    "banner_font_size": 14,
    "notes_font_size": 10,
    "row_padding": 1,
    "indentation": 16,
    "alt_rows": True,
    "row_lines": False,
    "strike_done": True,
    "focus_filters": [],              # Active-tab filters: [{"key": column, "values": [...]}] in the order added
    "date_format": "yyyy-MM-dd",
    "default_category": "Task",
    "rollup_followup": "earliest",    # blank NextDue on a parent shows its subtasks' earliest
    "rollup_complete_by": "latest",   # blank Deadline on a parent shows its subtasks' latest
    # Not counted in the Active tab's total (e.g. template projects): tasks with these values
    "count_exclude": {"category": [], "verb": [], "status": []},
    "count_exclude_subtasks": True,   # ... and the subtasks under them
    "colors": {
        "banner_bg": "#2b4c7e",
        "banner_fg": "#ffffff",
        "window_bg": "#f3f4f6",
        "window_fg": "#1f2328",
        "list_bg": "#ffffff",
        "list_fg": "#1f2328",
        "alt_bg": "#f6f8fb",
        "sel_bg": "#cfe0fb",
        "sel_fg": "#0b1d3a",
        "header_bg": "#e4e8ee",
        "header_fg": "#1f2328",
        "row_line": "#e6e8eb",
        "done_fg": "#8a8f98",
        "overdue_fg": "#c62828",
        "followup_fg": "#d17a00",
        "link_fg": "#1a5fb4",
    },
    "column_widths": None,
    "column_keys": None,       # column order the widths / sort_col were saved with
    "sort_col": -1,
    "sort_desc": False,
}

COLOR_LABELS = [
    ("banner_bg", "Banner background"), ("banner_fg", "Banner text"),
    ("window_bg", "Window background"), ("window_fg", "Window text"),
    ("list_bg", "List background"), ("list_fg", "List text"),
    ("alt_bg", "Alternate row background"), ("row_line", "Row separator line"),
    ("sel_bg", "Selection background"), ("sel_fg", "Selection text"),
    ("header_bg", "Column header background"), ("header_fg", "Column header text"),
    ("done_fg", "Done task text"), ("overdue_fg", "Overdue Deadline"),
    ("followup_fg", "NextDue reached"), ("link_fg", "Hyperlinks"),
]

APPEARANCE_KEYS = ["font_family", "font_size", "ui_font_size", "banner_font_size",
                   "notes_font_size", "row_padding", "indentation", "alt_rows",
                   "row_lines", "strike_done", "colors"]

URL_RE = re.compile(r"(https?://\S+|file:///\S+|mailto:\S+|www\.\S+)", re.I)


def merged_settings(stored: dict | None) -> dict:
    s = copy.deepcopy(DEFAULT_SETTINGS)
    if stored:
        for k, v in stored.items():
            if k == "colors" and isinstance(v, dict):
                s["colors"].update(v)
            else:
                s[k] = v
    _remap_columns(s)
    return s


def _remap_columns(s: dict):
    """Column widths and the sorted column are saved by position. If the columns have changed since
    they were saved (e.g. Status was added), move them to the right columns by key."""
    keys = [k for k, _, _ in COLUMNS]
    saved = s.get("column_keys") or OLD_COLUMN_KEYS
    if saved == keys:
        return
    widths = s.get("column_widths")
    if widths and len(widths) == len(saved):
        by_key = dict(zip(saved, widths))
        s["column_widths"] = [by_key.get(k, w) for k, _, w in COLUMNS]
    elif widths:
        s["column_widths"] = None
    col = s.get("sort_col", -1)
    if col is not None and 0 <= col < len(saved) and saved[col] in keys:
        s["sort_col"] = keys.index(saved[col])
    else:
        s["sort_col"] = -1
    s["column_keys"] = keys


def chars_width(widget, n: int) -> int:
    return widget.fontMetrics().averageCharWidth() * n


def ask_text(parent, title, label, text="", multiline=False):
    dlg = QInputDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setLabelText(label)
    dlg.setTextValue(text)
    if multiline:
        dlg.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
    dlg.setMinimumWidth(chars_width(parent, 100))
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return dlg.textValue()
    return None


def ask_link(parent, title, name="", url="", multi=False):
    """Name + URL form. Returns (name, url) or None. With multi=True the URL box takes several
    lines (one link each); the name is then only used when there is a single line."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    form = QFormLayout(dlg)
    name_ed = QLineEdit(name, dlg)
    name_ed.setPlaceholderText("Shown as the link text (optional)")
    form.addRow("Name:", name_ed)
    if multi:
        url_ed = QTextEdit(dlg)
        url_ed.setAcceptRichText(False)
        url_ed.setPlainText(url)
        url_ed.setPlaceholderText("https://…   (several links: one per line)")
        url_ed.setFixedHeight(url_ed.fontMetrics().lineSpacing() * 5 + 12)
        get_url = url_ed.toPlainText
    else:
        url_ed = QLineEdit(url, dlg)
        url_ed.setPlaceholderText("https://…")
        get_url = url_ed.text
    form.addRow("URL:", url_ed)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    form.addRow(bb)
    dlg.setMinimumWidth(chars_width(parent, 90))
    (url_ed if not url else name_ed).setFocus()
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return name_ed.text().strip(), get_url().strip()
    return None


def url_target(text: str) -> str | None:
    m = URL_RE.search(text)
    if m:
        u = m.group(1).rstrip(").,;'\"")
        return "https://" + u if u.lower().startswith("www.") else u
    t = text.strip()
    if t and " " not in t and "." in t:
        return "https://" + t
    if t and os.path.exists(t):
        return QUrl.fromLocalFile(t).toString()
    return None


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


# ====================================================================== notes
class NotesEdit(QTextEdit):
    """Rich-text editor; Ctrl+click opens hyperlinks."""

    def mouseReleaseEvent(self, e):
        anchor = self.anchorAt(e.position().toPoint())
        if anchor and e.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                       | Qt.KeyboardModifier.MetaModifier):
            QDesktopServices.openUrl(QUrl(anchor))
            return
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        anchor = self.anchorAt(e.position().toPoint())
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if anchor
                                  else Qt.CursorShape.IBeamCursor)
        super().mouseMoveEvent(e)


class NotesPanel(QWidget):
    def __init__(self, parent, font_size: int, link_color: str):
        super().__init__(parent)
        self.link_color = link_color
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        bar = QHBoxLayout()
        bar.setSpacing(2)
        self.edit = NotesEdit(self)
        self.edit.setAcceptRichText(True)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        f = self.edit.font()
        f.setPointSize(font_size)
        self.edit.setFont(f)
        self.edit.document().setDefaultFont(f)
        self.edit.setPlaceholderText("Notes… (Ctrl+click a link to open it)")

        def tb(text, tip, slot, checkable=False, bold=False, italic=False, underline=False):
            b = QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            bf = b.font()
            bf.setBold(bold)
            bf.setItalic(italic)
            bf.setUnderline(underline)
            b.setFont(bf)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        self.b_bold = tb("B", "Bold (Ctrl+B)", self._bold, True, bold=True)
        self.b_ital = tb("I", "Italic (Ctrl+I)", self._italic, True, italic=True)
        self.b_und = tb("U", "Underline (Ctrl+U)", self._underline, True, underline=True)
        tb("S̶", "Strike-through", self._strike)
        tb("• List", "Bulleted list", lambda: self._list(QTextListFormat.Style.ListDisc))
        tb("1. List", "Numbered list", lambda: self._list(QTextListFormat.Style.ListDecimal))
        tb("A̲", "Text colour", self._color)
        tb("▓", "Highlight colour", self._highlight)
        self.size_box = QComboBox(self)
        self.size_box.setToolTip("Font size")
        self.size_box.addItems([str(s) for s in (8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 36)])
        self.size_box.setCurrentText(str(font_size))
        self.size_box.textActivated.connect(self._size)
        bar.addWidget(self.size_box)
        tb("\U0001F517 Link", "Insert / make hyperlink", self._link)
        tb("Clear", "Clear formatting of selection", self._clear)
        bar.addStretch(1)
        lay.addLayout(bar)
        lay.addWidget(self.edit, 1)

        for seq, fn in (("Ctrl+B", self._bold_toggle), ("Ctrl+I", self._ital_toggle),
                        ("Ctrl+U", self._und_toggle)):
            sc = QShortcut(QKeySequence(seq), self.edit)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)
        self.edit.currentCharFormatChanged.connect(self._sync_buttons)

    def _merge(self, fmt: QTextCharFormat):
        self.edit.mergeCurrentCharFormat(fmt)
        self.edit.setFocus()

    def _bold(self):
        f = QTextCharFormat()
        f.setFontWeight(700 if self.b_bold.isChecked() else 400)
        self._merge(f)

    def _italic(self):
        f = QTextCharFormat()
        f.setFontItalic(self.b_ital.isChecked())
        self._merge(f)

    def _underline(self):
        f = QTextCharFormat()
        f.setFontUnderline(self.b_und.isChecked())
        self._merge(f)

    def _bold_toggle(self):
        self.b_bold.toggle()
        self._bold()

    def _ital_toggle(self):
        self.b_ital.toggle()
        self._italic()

    def _und_toggle(self):
        self.b_und.toggle()
        self._underline()

    def _strike(self):
        f = QTextCharFormat()
        f.setFontStrikeOut(not self.edit.currentCharFormat().fontStrikeOut())
        self._merge(f)

    def _list(self, style):
        cur = self.edit.textCursor()
        lst = cur.currentList()
        if lst and lst.format().style() == style:
            # remove list formatting
            bf = cur.blockFormat()
            for i in range(lst.count() - 1, -1, -1):
                lst.remove(lst.item(i))
            bf.setIndent(0)
            cur.setBlockFormat(bf)
        else:
            lf = QTextListFormat()
            lf.setStyle(style)
            cur.createList(lf)
        self.edit.setFocus()

    def _color(self):
        c = QColorDialog.getColor(self.edit.textColor(), self, "Text colour")
        if c.isValid():
            f = QTextCharFormat()
            f.setForeground(c)
            self._merge(f)

    def _highlight(self):
        c = QColorDialog.getColor(QColor("#fff59d"), self, "Highlight colour")
        if c.isValid():
            f = QTextCharFormat()
            f.setBackground(c)
            self._merge(f)

    def _size(self, text):
        try:
            sz = float(text)
        except ValueError:
            return
        f = QTextCharFormat()
        f.setFontPointSize(sz)
        self._merge(f)

    def _link(self):
        cur = self.edit.textCursor()
        sel = cur.selectedText()
        url = ask_text(self, "Hyperlink", "URL:", sel if URL_RE.match(sel or "") else "https://")
        if not url:
            return
        label = sel or url
        cur.insertHtml(f'<a href="{url}" style="color:{self.link_color}">{label}</a>&nbsp;')
        self.edit.setFocus()

    def _clear(self):
        cur = self.edit.textCursor()
        if cur.hasSelection():
            cur.setCharFormat(QTextCharFormat())
        else:
            self.edit.setCurrentCharFormat(QTextCharFormat())
        self.edit.setFocus()

    def _sync_buttons(self, fmt: QTextCharFormat):
        self.b_bold.setChecked(int(fmt.fontWeight()) >= 600)
        self.b_ital.setChecked(fmt.fontItalic())
        self.b_und.setChecked(fmt.fontUnderline())
        if fmt.fontPointSize() > 0:
            self.size_box.setCurrentText(str(int(fmt.fontPointSize())))

    # data
    def set_html(self, html: str):
        if html:
            self.edit.setHtml(html)
        else:
            self.edit.clear()

    def html(self) -> str:
        return self.edit.toHtml() if self.edit.toPlainText().strip() else ""

    def plain(self) -> str:
        return self.edit.toPlainText().strip()


# ====================================================================== bulk edit
class BulkEditDialog(QDialog):
    """Edit the shared fields of several tasks at once.

    Each field shows the value when every selected task has the same one, or
    "(mixed)" when they differ. Only the fields you change are saved, to all
    the tasks. Task name, notes, URLs and attachments are not offered here.
    """
    MIXED = "(mixed)"

    def __init__(self, win, tasks: list[dict]):
        super().__init__(win)
        self.win = win
        self.db = win.db
        s = win.settings
        self.setWindowTitle(f"Edit {len(tasks)} tasks")
        self._dirty: set[str] = set()

        def common(key):
            vals = {("" if t.get(key) in (None, "") else t.get(key)) for t in tasks}
            return (vals.pop(), False) if len(vals) == 1 else ("", True)

        root = QVBoxLayout(self)
        head = QLabel(f"Changes apply to all {len(tasks)} selected tasks. "
                      f"Fields you leave alone keep each task's own value.", self)
        head.setWordWrap(True)
        root.addWidget(head)
        form = QFormLayout()
        root.addLayout(form)
        self.mixed: dict[str, bool] = {}
        self.times: dict[str, TimeEdit] = {}
        self.fields: dict[str, QWidget] = {}

        def mark(key):
            return lambda *_: self._dirty.add(key)

        for key, label in (("context", "Realm"), ("category", "Category"), ("verb", "Verb"), ("status", "Status")):
            val, mixed = common(key)
            cb = make_lookup_combo(self, self.db.get_lookup(key), val)
            if mixed:
                cb.lineEdit().setPlaceholderText(self.MIXED)
            cb.currentTextChanged.connect(mark(key))
            form.addRow(label, cb)
            self.fields[key], self.mixed[key] = cb, mixed

        val, mixed = common("priority")
        self.priority = PrioritySpin(self)
        self.priority.set_priority(val)
        if mixed:
            self.priority.setSpecialValueText(self.MIXED)
        self.priority.valueChanged.connect(mark("priority"))
        form.addRow("Priority", self.priority)
        self.fields["priority"], self.mixed["priority"] = self.priority, mixed

        for key, label in (("followup", "NextDue"), ("complete_by", "Deadline")):
            val, mixed = common(key)
            de = NullableDateEdit(self, s["date_format"])
            de.set_iso(val)
            if mixed:
                de.setSpecialValueText(self.MIXED)
            w = QWidget(self)
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(2)
            h.addWidget(de, 1)
            b = QToolButton(w)
            b.setText("✕")
            b.setToolTip("Clear this date on all selected tasks")
            b.clicked.connect(de.clear_date)
            b.clicked.connect(lambda _=False, de=de: de.setSpecialValueText(" "))
            tkey = TIME_KEYS[key]
            tval, tmixed = common(tkey)
            te = TimeEdit(w, tval)
            if tmixed:
                te.setPlaceholderText(self.MIXED)
            te.textEdited.connect(mark(tkey))
            b.clicked.connect(te.clear)
            b.clicked.connect(mark(tkey))
            b.setToolTip("Clear this date and time on all selected tasks")
            h.addWidget(te)
            self.times[tkey] = te
            h.addWidget(b)
            form.addRow(label, w)
            self.fields[key], self.mixed[key] = de, mixed

        val, mixed = common("assigned_to")
        self.assigned = QLineEdit(val, self)
        if mixed:
            self.assigned.setPlaceholderText(self.MIXED)
        comp = QCompleter(self.db.distinct_values("assigned_to"), self.assigned)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.assigned.setCompleter(comp)
        self.assigned.textEdited.connect(mark("assigned_to"))
        form.addRow("Assigned", self.assigned)
        self.fields["assigned_to"], self.mixed["assigned_to"] = self.assigned, mixed

        # Waits for (deps.py): add links to every selected task, or take links off all of them.
        self.ids = [t["id"] for t in tasks]
        self.wait_add: list = []
        self.wait_remove: list = []
        wrow = QWidget(self)
        wh = QHBoxLayout(wrow)
        wh.setContentsMargins(0, 0, 0, 0)
        self.b_wait_add = QPushButton("Add to all\u2026", wrow)
        self.b_wait_add.setToolTip("Pick tasks that all the selected tasks must wait for")
        self.b_wait_add.clicked.connect(self._add_waits)
        self.b_wait_rem = QPushButton("Remove from all\u2026", wrow)
        self.b_wait_rem.setToolTip("Take links off all the selected tasks")
        self.b_wait_rem.clicked.connect(self._remove_waits)
        self.b_wait_rem.setEnabled(any(l[0] in self.ids for l in win._waits))
        wh.addWidget(self.b_wait_add)
        wh.addWidget(self.b_wait_rem)
        wh.addStretch(1)
        form.addRow("Waits for", wrow)
        self.wait_lbl = QLabel(self)
        self.wait_lbl.setWordWrap(True)
        self.wait_lbl.hide()
        form.addRow("", self.wait_lbl)

        note = QLabel("Changing Realm also changes it on the subtasks.", self)
        note.setStyleSheet("color: gray;")
        root.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                              | QDialogButtonBox.StandardButton.Cancel, self)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)
        self.setMinimumWidth(chars_width(self, 50))

    def _ok(self):
        for tkey, te in self.times.items():
            if tkey in self._dirty and te.time() is None:
                QMessageBox.warning(self, "Time", "Type the time as hh:mm (24-hour), e.g. 09:00 or 17:30.")
                te.setFocus()
                return
        self.accept()

    def _name(self, tid) -> str:
        t = self.win._tasks.get(tid)
        return f"\u201c{t['task']}\u201d" if t else "(deleted)"

    def _show_waits(self):
        parts = []
        if self.wait_add:
            parts.append("Will wait for: " + ", ".join(self._name(w) for w in self.wait_add))
        if self.wait_remove:
            parts.append("Will stop waiting for: " + ", ".join(self._name(w) for w in self.wait_remove))
        self.wait_lbl.setText("\n".join(parts))
        self.wait_lbl.setVisible(bool(parts))

    def _add_waits(self):
        ids = set(self.ids)
        pairs = {(l[0], l[1]) for l in self.win._waits}
        have = [w for w in {l[1] for l in self.win._waits if l[0] in ids}
                if all((i, w) in pairs for i in ids)]          # links every selected task already has
        dlg = WaitsPicker(self, self.win, None, None, have + self.wait_add, many=self.ids)
        if dlg.exec():
            for w in dlg.chosen():
                if w not in self.wait_add:
                    self.wait_add.append(w)
                if w in self.wait_remove:
                    self.wait_remove.remove(w)
            self._show_waits()

    def _remove_waits(self):
        ids = set(self.ids)
        counts: dict = {}
        for a, w, _ in self.win._waits:
            if a in ids:
                counts[w] = counts.get(w, 0) + 1
        dlg = QDialog(self)
        dlg.setWindowTitle("Remove from all")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Tick the links to take off all the selected tasks."))
        lw = QListWidget(dlg)
        order = getattr(self.win, "_tree_order", {})
        for w in sorted(counts, key=lambda w: order.get(w, 10 ** 9)):
            it = QListWidgetItem(f"{self._name(w)}   \u2014 {counts[w]} of {len(ids)} wait for it")
            it.setData(Qt.ItemDataRole.UserRole, w)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if w in self.wait_remove else Qt.CheckState.Unchecked)
            lw.addItem(it)
        lay.addWidget(lw, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.resize(chars_width(dlg, 60), 320)
        self.remove_list = lw          # for tests
        if dlg.exec():
            self.wait_remove = [lw.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lw.count())
                                if lw.item(i).checkState() == Qt.CheckState.Checked]
            self.wait_add = [w for w in self.wait_add if w not in self.wait_remove]
            self._show_waits()

    def changes(self) -> dict:
        """The fields the user changed, with their new values."""
        out = {}
        for tkey, te in self.times.items():
            if tkey in self._dirty:
                out[tkey] = te.time() or ""
        for key, w in self.fields.items():
            if key in ("followup", "complete_by"):
                if w._touched:            # picked a date, typed one, or pressed ✕
                    out[key] = w.iso()
                continue
            if key not in self._dirty:
                continue
            if key == "priority":
                out[key] = w.priority()
            elif key == "assigned_to":
                out[key] = w.text().strip()
            else:
                out[key] = w.currentText().strip()
        return out


# ====================================================================== detail
class DetailDialog(QDialog):
    VISIBLE_ROWS = 5

    def __init__(self, win, task_id=None, parent_id=None, after_id=None, defaults=None):
        super().__init__(win)
        self.win = win
        self.db = win.db
        self.task_id = task_id
        self.parent_id = parent_id
        self.after_id = after_id
        s = win.settings
        self.link_color = s["colors"]["link_fg"]
        t = self.db.get_task(task_id) if task_id else None
        t = t or dict(defaults or {})
        self.setWindowTitle(("Edit task" if task_id else "New task") +
                            (f" – {t.get('task')}" if t.get("task") else ""))
        self.setSizeGripEnabled(True)

        root = QVBoxLayout(self)
        root.setSpacing(6)

        # ---------------- fields
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self.context = make_lookup_combo(self, self.db.get_lookup("context"), t.get("context", ""))
        self.priority = PrioritySpin(self)
        self.priority.set_priority(t.get("priority"))
        self.category = make_lookup_combo(self, self.db.get_lookup("category"),
                                          t.get("category") or s["default_category"])
        self.verb = make_lookup_combo(self, self.db.get_lookup("verb"), t.get("verb", ""))
        self.status = make_lookup_combo(self, self.db.get_lookup("status"), t.get("status", ""))
        self.task = QLineEdit(t.get("task", ""), self)
        self.task.setPlaceholderText("What needs to be done?")
        self.followup = NullableDateEdit(self, s["date_format"])
        self.followup.set_iso(t.get("followup", ""))
        self.followup_time = TimeEdit(self, t.get("followup_time", ""))
        self.complete_by = NullableDateEdit(self, s["date_format"])
        self.complete_by.set_iso(t.get("complete_by", ""))
        self.complete_by_time = TimeEdit(self, t.get("complete_by_time", ""))
        self.assigned = QLineEdit(t.get("assigned_to", ""), self)
        comp = QCompleter(self.db.distinct_values("assigned_to"), self.assigned)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.assigned.setCompleter(comp)

        def lab(text):
            l = QLabel(text, self)
            l.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return l

        def date_box(edit, time_edit=None):
            w = QWidget(self)
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(2)
            h.addWidget(edit, 1)
            if time_edit is not None:      # optional hh:mm next to the date
                h.addWidget(time_edit)
            b = QToolButton(w)
            b.setText("✕")
            b.setToolTip("Clear date" + (" and time" if time_edit is not None else ""))
            b.clicked.connect(edit.clear_date)
            if time_edit is not None:
                b.clicked.connect(time_edit.clear)
            h.addWidget(b)
            return w

        grid.addWidget(lab("Realm"), 0, 0)
        grid.addWidget(self.context, 0, 1)
        grid.addWidget(lab("Priority"), 0, 2)
        grid.addWidget(self.priority, 0, 3)
        grid.addWidget(lab("Category"), 0, 4)
        grid.addWidget(self.category, 0, 5)
        grid.addWidget(lab("Verb"), 0, 6)
        grid.addWidget(self.verb, 0, 7)
        grid.addWidget(lab("Task"), 1, 0)
        grid.addWidget(self.task, 1, 1, 1, 7)
        grid.addWidget(lab("NextDue"), 2, 0)
        grid.addWidget(date_box(self.followup, self.followup_time), 2, 1)
        grid.addWidget(lab("Deadline"), 2, 2)
        grid.addWidget(date_box(self.complete_by, self.complete_by_time), 2, 3)
        grid.addWidget(lab("Status"), 2, 4)
        grid.addWidget(self.status, 2, 5)
        grid.addWidget(lab("Assigned"), 2, 6)
        grid.addWidget(self.assigned, 2, 7)
        # Repeat: a button showing the rule; click to change it.
        self.recur = t.get("recur", "") or ""
        self.repeat_btn = QPushButton(self)
        self.repeat_btn.setToolTip("Make this task repeat: ticking it done moves its NextDue to the next date")
        self.repeat_btn.clicked.connect(self._pick_repeat)
        last = (t.get("last_done") or "").replace("T", " ")[:16]
        self.last_done_lbl = QLabel(f"Last done {last}" if last else "", self)
        grid.addWidget(lab("Repeat"), 3, 0)
        grid.addWidget(self.repeat_btn, 3, 1, 1, 3)
        grid.addWidget(self.last_done_lbl, 3, 4, 1, 4)
        self._show_repeat()
        for c in (1, 3, 5, 7):
            grid.setColumnStretch(c, 1)
        root.addLayout(grid)

        # ---------------- waits for (deps.py): this task can't start until these are done
        g_wait = QGroupBox("Waits for (greyed with \U0001F512 in the list until these are done)", self)
        wl = QHBoxLayout(g_wait)
        wl.setContentsMargins(6, 4, 6, 6)
        self.wait_list = QListWidget(g_wait)
        self.wait_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.wait_list.itemDoubleClicked.connect(lambda it: self._open_waited(it))
        rows2 = (self.wait_list.fontMetrics().height() + 4) * 2 + 2 * self.wait_list.frameWidth() + 4
        self.wait_list.setFixedHeight(rows2)                  # two entries, then it scrolls
        wl.addWidget(self.wait_list, 1)
        wl.addLayout(self._button_column([("Add…", self._add_waits), ("Remove", self._remove_waits)]))
        g_wait.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root.addWidget(g_wait)
        for w in (self.db.get_waits(task_id) if task_id else []):
            self._append_wait(w)
        waiters = [r[0] for r in self.db.conn.execute(
            "SELECT task_id FROM task_waits WHERE waits_for=?", (task_id,))] if task_id else []
        names = [self._task_label(w) for w in waiters]
        self.blocks_text = f"Blocks {len(names)} task(s): " + ", ".join(names) if names else ""
        if names:     # the other direction, in the box's title so it costs no height
            short = ", ".join(names) if len(", ".join(names)) <= 60 else ", ".join(names)[:58] + "\u2026"
            g_wait.setTitle(g_wait.title() + f"   \u00b7   Blocks {len(names)}: {short}")
            g_wait.setToolTip(self.blocks_text)

        # ---------------- notes / urls / attachments
        # URLs and Attachments are just tall enough for their buttons; Notes takes the rest.
        split = QVBoxLayout()
        split.setSpacing(6)

        g_notes = QGroupBox("Notes", self)
        vl = QVBoxLayout(g_notes)
        vl.setContentsMargins(6, 4, 6, 6)
        self.notes = NotesPanel(g_notes, s["notes_font_size"], self.link_color)
        self.notes.set_html(t.get("notes_html", ""))
        self.notes.edit.setMinimumHeight(self.notes.edit.fontMetrics().lineSpacing() * 6)
        vl.addWidget(self.notes)
        split.addWidget(g_notes, 1)

        # URLs
        g_urls = QGroupBox("URLs", self)
        hl = QHBoxLayout(g_urls)
        hl.setContentsMargins(6, 4, 6, 6)
        self.url_list = QListWidget(g_urls)
        self.url_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.url_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.url_list.itemDoubleClicked.connect(lambda it: self._open_url(self._url_of(it)))
        self._fit_to_buttons(self.url_list)
        hl.addWidget(self.url_list, 1)
        hl.addLayout(self._button_column([
            ("Add…", self._add_url), ("Edit…", self._edit_url),
            ("Open", self._open_selected_url), ("Remove", self._remove_url),
            ("▲", lambda: self._shift(self.url_list, -1)),
            ("▼", lambda: self._shift(self.url_list, 1))]))
        for u in (self.db.get_urls(task_id) if task_id else []):
            self._append_url(u["url"], u["title"])
        g_urls.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        split.addWidget(g_urls)

        # Attachments
        g_att = QGroupBox("Attachments (stored in the database – drop files here)", self)
        hl = QHBoxLayout(g_att)
        hl.setContentsMargins(6, 4, 6, 6)
        self.att_list = QListWidget(g_att)
        self.att_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.att_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.att_list.itemDoubleClicked.connect(lambda it: self._open_attachment(it))
        self._fit_to_buttons(self.att_list)
        FileDropList.install(self.att_list, self._add_files)
        hl.addWidget(self.att_list, 1)
        hl.addLayout(self._button_column([
            ("Add…", self._add_attachment), ("Name…", self._name_attachment),
            ("Open", self._open_selected_attachment),
            ("Save As…", self._save_attachment), ("Remove", self._remove_attachment),
            ("▲", lambda: self._shift(self.att_list, -1)),
            ("▼", lambda: self._shift(self.att_list, 1))]))
        for a in (self.db.list_attachments(task_id) if task_id else []):
            self._append_attachment({"id": a["id"], "filename": a["filename"], "title": a.get("title") or "",
                                     "size": a["size"], "data": None})
        g_att.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        split.addWidget(g_att)
        root.addLayout(split, 1)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                              | QDialogButtonBox.StandardButton.Cancel, self)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self._save)

        # at least ~100 characters wide for notes / URLs / attachments
        self.setMinimumWidth(chars_width(self.url_list, 100) + 160)
        self.resize(max(self.minimumWidth(), chars_width(self, 120)), 760)
        geo = self.db.get_setting(self.geometry_key())     # last size and place, on this computer
        if geo:
            try:
                self.restoreGeometry(QByteArray.fromBase64(str(geo).encode()))
            except Exception:      # noqa: BLE001 - fall back to the default size
                pass
        self.task.setFocus()
        self._baseline = self._snapshot()       # to tell whether anything changed

    # ---- waits for
    def _task_label(self, tid) -> str:
        t = self.db.get_task(tid)
        return f"\u201c{t['task']}\u201d" if t else "(deleted)"

    def _wait_ids(self) -> list:
        return [self.wait_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.wait_list.count())]

    def _append_wait(self, tid):
        t = self.db.get_task(tid)
        if not t:
            return
        made = {w: c for a, w, c in getattr(self.win, "_waits", []) if a == self.task_id}
        finished = deps.satisfied(made.get(tid, "9999"), t)      # a link not saved yet counts as new
        mark = "\u2713 " if finished else "\U0001F512 "
        it = QListWidgetItem(mark + t["task"] + ("   (done)" if t["done"] else "   (ticked since)" if finished else ""))
        it.setData(Qt.ItemDataRole.UserRole, tid)
        it.setToolTip("Double-click to open this task" +
                      ("\nRepeats: ticking it done counts as finished" if t.get("recur") and not t["done"] else ""))
        self.wait_list.addItem(it)

    def _add_waits(self):
        dlg = WaitsPicker(self, self.win, self.task_id, self.parent_id, self._wait_ids())
        if dlg.exec():
            for tid in dlg.chosen():
                if tid not in self._wait_ids():
                    self._append_wait(tid)

    def _remove_waits(self):
        for it in self.wait_list.selectedItems():
            self.wait_list.takeItem(self.wait_list.row(it))

    def _open_waited(self, it):
        tid = it.data(Qt.ItemDataRole.UserRole)
        if tid is not None and tid != self.task_id:
            DetailDialog(self.win, tid).exec()

    # ---- helpers
    @staticmethod
    def geometry_key() -> str:
        """Settings key for this window's size and place: per computer, since screens differ."""
        return "detail_geometry@" + (socket.gethostname() or "pc")

    def done(self, r):
        """Remember the size and place whichever way the window closes (Save, Cancel, X, Escape)."""
        try:
            self.db.set_setting(self.geometry_key(), bytes(self.saveGeometry().toBase64()).decode())
        except Exception:          # noqa: BLE001 - never block closing
            pass
        super().done(r)

    @staticmethod
    def _fit_to_buttons(lw: QListWidget):
        """Let the list take whatever height its buttons need, rather than asking for its own."""
        lw.setMinimumHeight(lw.fontMetrics().height() * 2 + 2 * lw.frameWidth() + 8)
        lw.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)

    def _rows_height(self, lw: QListWidget) -> int:
        row = lw.fontMetrics().height() + 6
        return row * self.VISIBLE_ROWS + 2 * lw.frameWidth() + 2

    def _button_column(self, specs):
        """The buttons in two columns, with ▲ ▼ sharing one cell, so the box stays short."""
        g = QGridLayout()
        g.setSpacing(3)
        cells = []
        arrows = None
        for text, slot in specs:
            b = QPushButton(text, self)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            if text in ("\u25b2", "\u25bc"):
                if arrows is None:
                    arrows = QHBoxLayout()
                    arrows.setSpacing(3)
                    cells.append(arrows)
                arrows.addWidget(b)
            else:
                cells.append(b)
        wide = max((c.sizeHint().width() for c in cells if isinstance(c, QPushButton)), default=60)
        if arrows is not None:          # the two arrows together are as wide as one button
            for i in range(arrows.count()):
                ab = arrows.itemAt(i).widget()
                ab.setMinimumWidth(0)
                ab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for c in (0, 1):
            g.setColumnMinimumWidth(c, wide)
            g.setColumnStretch(c, 1)
        for i, cell in enumerate(cells):
            if isinstance(cell, QHBoxLayout):
                g.addLayout(cell, i // 2, i % 2)
            else:
                g.addWidget(cell, i // 2, i % 2)
        g.setRowStretch((len(cells) + 1) // 2, 1)
        return g

    @staticmethod
    def _shift(lw: QListWidget, delta: int):
        row = lw.currentRow()
        new = row + delta
        if row < 0 or new < 0 or new >= lw.count():
            return
        it = lw.takeItem(row)
        lw.insertItem(new, it)
        lw.setCurrentRow(new)

    # ---- URLs
    URL_ROLE = Qt.ItemDataRole.UserRole           # the address (or text containing a link)
    TITLE_ROLE = Qt.ItemDataRole.UserRole + 1     # optional name shown as the link text

    @classmethod
    def _url_of(cls, it) -> str:
        return it.data(cls.URL_ROLE) or ""

    @classmethod
    def _title_of(cls, it) -> str:
        return it.data(cls.TITLE_ROLE) or ""

    def _style_url_item(self, it, url, title=""):
        it.setData(self.URL_ROLE, url)
        it.setData(self.TITLE_ROLE, title)
        it.setText(title or url)
        is_link = bool(url_target(url))
        f = it.font()
        f.setUnderline(is_link)
        it.setFont(f)
        if is_link:
            it.setForeground(QColor(self.link_color))
        else:
            it.setData(Qt.ItemDataRole.ForegroundRole, None)
        it.setToolTip((f"{title}\n{url}" if title else url) + "\nDouble-click to open")

    def _append_url(self, url, title=""):
        it = QListWidgetItem()
        self._style_url_item(it, url, title)
        self.url_list.addItem(it)

    def _add_url(self):
        r = ask_link(self, "Add link", multi=True)
        if not r:
            return
        name, text = r
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for ln in lines:
            self._append_url(ln, name if len(lines) == 1 else "")

    def _edit_url(self):
        it = self.url_list.currentItem()
        if not it:
            return
        r = ask_link(self, "Edit link", self._title_of(it), self._url_of(it))
        if r and r[1]:
            self._style_url_item(it, r[1], r[0])

    def _remove_url(self):
        for it in self.url_list.selectedItems():
            self.url_list.takeItem(self.url_list.row(it))

    def _open_url(self, text):
        target = url_target(text)
        if target:
            QDesktopServices.openUrl(QUrl(target))
        else:
            QMessageBox.information(self, "Open URL", "No link found in this entry.")

    def _open_selected_url(self):
        for it in self.url_list.selectedItems():
            self._open_url(self._url_of(it))

    # ---- attachments
    def _style_attachment(self, it, rec):
        label = rec.get("title") or rec["filename"]
        it.setText(f"{ICON_ATT} {label}    ({human_size(rec['size'])})")
        it.setData(Qt.ItemDataRole.UserRole, rec)
        f = it.font()
        f.setUnderline(True)
        it.setFont(f)
        it.setForeground(QColor(self.link_color))
        it.setToolTip((f"{rec['title']}\nFile: {rec['filename']}" if rec.get("title") else rec["filename"])
                      + "\nDouble-click to open")

    def _append_attachment(self, rec):
        it = QListWidgetItem()
        self._style_attachment(it, rec)
        self.att_list.addItem(it)

    def _name_attachment(self):
        it = self.att_list.currentItem()
        if not it:
            return
        rec = dict(it.data(Qt.ItemDataRole.UserRole))
        name = ask_text(self, "Attachment name", f"Name shown for {rec['filename']} (blank = file name):",
                        rec.get("title") or "")
        if name is not None:
            rec["title"] = name.strip()
            self._style_attachment(it, rec)

    def _add_files(self, paths):
        for p in paths:
            if not os.path.isfile(p):
                continue
            size = os.path.getsize(p)
            if size > 50 * 1024 * 1024:
                r = QMessageBox.question(
                    self, "Large file",
                    f"{os.path.basename(p)} is {human_size(size)}. Store it in the database anyway?")
                if r != QMessageBox.StandardButton.Yes:
                    continue
            with open(p, "rb") as fh:
                data = fh.read()
            self._append_attachment({"id": None, "filename": os.path.basename(p), "title": "",
                                     "size": len(data), "data": data})

    def _add_attachment(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add attachments")
        self._add_files(paths)

    def _data_for(self, rec) -> bytes:
        return rec["data"] if rec.get("data") is not None else self.db.attachment_data(rec["id"])

    def _open_attachment(self, it):
        rec = it.data(Qt.ItemDataRole.UserRole)
        folder = os.path.join(tempfile.gettempdir(), "tasklist_attachments")
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r'[\\/:*?"<>|]', "_", rec["filename"])
        path = os.path.join(folder, f"{rec.get('id') or 'new'}_{safe}")
        with open(path, "wb") as fh:
            fh.write(self._data_for(rec))
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_selected_attachment(self):
        for it in self.att_list.selectedItems():
            self._open_attachment(it)

    def _save_attachment(self):
        it = self.att_list.currentItem()
        if not it:
            return
        rec = it.data(Qt.ItemDataRole.UserRole)
        path, _ = QFileDialog.getSaveFileName(self, "Save attachment as", rec["filename"])
        if path:
            with open(path, "wb") as fh:
                fh.write(self._data_for(rec))

    def _remove_attachment(self):
        items = self.att_list.selectedItems()
        if not items:
            return
        if QMessageBox.question(self, "Remove attachments",
                                f"Remove {len(items)} attachment(s)?") != QMessageBox.StandardButton.Yes:
            return
        for it in items:
            self.att_list.takeItem(self.att_list.row(it))

    # ---- repeat
    def _show_repeat(self):
        self.repeat_btn.setText("\u21bb " + recur.describe(self.recur) if self.recur else "Doesn't repeat")

    def _pick_repeat(self):
        iso = self.followup.iso()
        base = date.fromisoformat(iso) if iso else date.today()
        dlg = RepeatDialog(self, self.recur, base)
        if dlg.exec():
            self.recur = dlg.rule()
            self._show_repeat()
            if self.recur and not iso:              # a repeating task needs a NextDue
                self.followup.set_iso(first_date_for(self.recur, ""))
                self.followup._touched = True

    # ---- unsaved changes
    def _snapshot(self):
        """Everything the user can change, to compare against when closing."""
        atts = [self.att_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.att_list.count())]
        return (
            self.context.currentText().strip(), self.priority.priority(), self.category.currentText().strip(),
            self.task.text().strip(), self.verb.currentText().strip(), self.status.currentText().strip(),
            self.followup.iso(),
            self.followup_time.text().strip(),
            self.complete_by.iso(), self.complete_by_time.text().strip(),
            self.assigned.text().strip(), self.notes.html(), self.recur,
            tuple((self._url_of(self.url_list.item(i)), self._title_of(self.url_list.item(i)))
                  for i in range(self.url_list.count())),
            tuple((a.get("id"), a.get("filename"), a.get("title") or "") for a in atts if a),
            tuple(self._wait_ids()),
        )

    def reject(self):
        """Escape, Cancel or the window's X: ask Save / Discard only if something changed."""
        if getattr(self, "_baseline", None) is not None and self._snapshot() != self._baseline:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Unsaved changes")
            box.setText("You've changed this task.")
            box.setInformativeText("Save the changes, or discard them?")
            save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
            discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Keep editing", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(save)
            box.exec()
            if box.clickedButton() is save:
                self._save()             # closes the window when the save succeeds
                return
            if box.clickedButton() is not discard:
                return                   # keep editing (also what Escape does here)
        super().reject()

    # ---- save
    def _save(self):
        name = self.task.text().strip()
        if not name:
            QMessageBox.warning(self, "Task", "Please enter the task description.")
            self.task.setFocus()
            return
        times = {}
        for label, date_ed, time_ed, tkey in (("NextDue", self.followup, self.followup_time, "followup_time"),
                                             ("Deadline", self.complete_by, self.complete_by_time, "complete_by_time")):
            tm = time_ed.time()
            if tm is None:
                QMessageBox.warning(self, f"{label} time", "Type the time as hh:mm (24-hour), e.g. 09:00 or 17:30.")
                time_ed.setFocus()
                return
            if tm and not date_ed.iso():
                QMessageBox.warning(self, f"{label} time", f"A {label} time needs a {label} date. Pick a date, "
                                    "or clear the time.")
                date_ed.setFocus()
                return
            times[tkey] = tm
        fields = {
            "context": self.context.currentText().strip(),
            "priority": self.priority.priority(),
            "category": self.category.currentText().strip(),
            "task": name,
            "verb": self.verb.currentText().strip(),
            "status": self.status.currentText().strip(),
            "followup": self.followup.iso(),
            "complete_by": self.complete_by.iso(),
            **times,
            "assigned_to": self.assigned.text().strip(),
            "notes_html": self.notes.html(),
            "notes_plain": self.notes.plain(),
            "recur": self.recur,
        }
        if self.recur and not fields["followup"]:
            fields["followup"] = first_date_for(self.recur, "")
        if self.task_id:
            self.db.update_task(self.task_id, **fields)
        else:
            self.task_id = self.db.add_task(fields, self.parent_id, self.after_id)
        self.db.set_urls(self.task_id, [{"url": self._url_of(self.url_list.item(i)),
                                         "title": self._title_of(self.url_list.item(i))}
                                        for i in range(self.url_list.count())])
        recs = [self.att_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.att_list.count())]
        self.db.save_attachments(self.task_id, recs)
        self.db.set_waits(self.task_id, self._wait_ids())
        self.accept()


class WaitsPicker(QDialog):
    """Pick the tasks a task waits for: open tasks, its own project first, with a search box.
    Tasks that would close a loop (A waits for B waits for A) aren't offered."""

    def __init__(self, parent, win, task_id, parent_id, current: list, many: list | None = None):
        """many: the tasks selected in multi-edit; picks are added to all of them (task_id is then None)."""
        super().__init__(parent)
        self.setWindowTitle("Waits for")
        tasks, order = win._tasks, getattr(win, "_tree_order", {})
        me = task_id if task_id is not None else -1
        links = [l for l in win._waits if l[0] != me] + [(me, w, "") for w in current]
        selves = list(many) if many else [me]

        def root_of(tid):
            seen = 0
            while tid in tasks and tasks[tid]["parent_id"] in tasks and seen < 100:
                tid, seen = tasks[tid]["parent_id"], seen + 1
            return tid
        home = root_of(task_id if task_id in tasks else parent_id) if (task_id in tasks or parent_id in tasks) else None
        homes = {root_of(s) for s in many if s in tasks} if many else ({home} if home is not None else set())

        def path(tid):
            names, p = [], tasks[tid]["parent_id"]
            while p in tasks and len(names) < 20:
                names.append(tasks[p]["task"])
                p = tasks[p]["parent_id"]
            return " \u203a ".join(names[::-1])
        self._rows = []
        for tid, t in tasks.items():
            if t["done"] or tid == task_id or tid in current or tid in selves or win.view_of(t) == DONE_VIEW:
                continue
            if any(deps.would_cycle(links, s, tid) for s in selves):     # a loop for any selected task
                continue
            same = root_of(tid) in homes
            self._rows.append((0 if same else 1, order.get(tid, 10 ** 9), tid, t["task"], path(tid), same))
        self._rows.sort()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            (f"Tick the tasks that must be finished before all {len(selves)} selected tasks can start. "
             if many else "Tick the tasks that must be finished before this one can start. ")
            + "Tasks in the same project are listed first."))
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search tasks…")
        self.search.textChanged.connect(self._fill)
        lay.addWidget(self.search)
        self.lw = QListWidget(self)
        lay.addWidget(self.lw, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._ticked: set = set()
        self.lw.itemChanged.connect(self._on_tick)
        self._fill()
        self.resize(chars_width(self, 80), 520)
        self.search.setFocus()

    def _fill(self):
        needle = self.search.text().strip().casefold()
        self.lw.blockSignals(True)
        self.lw.clear()
        shown_other_header = False
        for grp, _, tid, name, where, same in self._rows:
            if needle and needle not in (name + " " + where).casefold():
                continue
            if grp == 1 and not shown_other_header and any(r[0] == 0 for r in self._rows):
                sep = QListWidgetItem("\u2014 Other projects \u2014")
                sep.setFlags(Qt.ItemFlag.NoItemFlags)
                self.lw.addItem(sep)
                shown_other_header = True
            it = QListWidgetItem(name + (f"     \u2014 {where}" if where else ""))
            it.setData(Qt.ItemDataRole.UserRole, tid)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if tid in self._ticked else Qt.CheckState.Unchecked)
            self.lw.addItem(it)
        self.lw.blockSignals(False)

    def _on_tick(self, it):
        tid = it.data(Qt.ItemDataRole.UserRole)
        if tid is None:
            return
        if it.checkState() == Qt.CheckState.Checked:
            self._ticked.add(tid)
        else:
            self._ticked.discard(tid)

    def chosen(self) -> list:
        return [r[2] for r in self._rows if r[2] in self._ticked]


# ==================================================================== settings
class ColorButton(QPushButton):
    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self.setFixedWidth(90)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color: str):
        self.color = QColor(color).name()
        fg = "#000000" if QColor(color).lightness() > 128 else "#ffffff"
        self.setText(self.color)
        self.setStyleSheet(f"QPushButton {{ background:{self.color}; color:{fg};"
                           f" border:1px solid #888; padding:2px; }}")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Choose colour")
        if c.isValid():
            self.set_color(c.name())


class ListEditor(QGroupBox):
    """Add / edit / delete / reorder the entries of a lookup list."""

    def __init__(self, title, names, parent=None):
        super().__init__(title, parent)
        lay = QHBoxLayout(self)
        self.lw = QListWidget(self)
        for n in names:
            it = QListWidgetItem(n)
            it.setData(Qt.ItemDataRole.UserRole, n)   # original name -> detect renames
            self.lw.addItem(it)
        self.lw.itemDoubleClicked.connect(lambda _: self._edit())
        lay.addWidget(self.lw, 1)
        v = QVBoxLayout()
        for text, slot in (("Add…", self._add), ("Edit…", self._edit), ("Delete", self._delete),
                           ("▲ Up", lambda: DetailDialog._shift(self.lw, -1)),
                           ("▼ Down", lambda: DetailDialog._shift(self.lw, 1))):
            b = QPushButton(text, self)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            v.addWidget(b)
        v.addStretch(1)
        lay.addLayout(v)

    def _names(self):
        return [self.lw.item(i).text() for i in range(self.lw.count())]

    def _add(self):
        singular = {"Realms": "realm", "Categories": "category", "Verbs": "verb", "Statuses": "status"}.get(self.title(), "entry")
        name, ok = QInputDialog.getText(self, "Add", f"New {singular}:")
        name = name.strip()
        if ok and name and name not in self._names():
            it = QListWidgetItem(name)
            it.setData(Qt.ItemDataRole.UserRole, None)
            self.lw.addItem(it)
            self.lw.setCurrentItem(it)

    def _edit(self):
        it = self.lw.currentItem()
        if not it:
            return
        name, ok = QInputDialog.getText(self, "Edit", "Name:", QLineEdit.EchoMode.Normal, it.text())
        name = name.strip()
        if ok and name and (name == it.text() or name not in self._names()):
            it.setText(name)

    def _delete(self):
        it = self.lw.currentItem()
        if it and QMessageBox.question(
                self, "Delete", f"Delete '{it.text()}' from the list?\n"
                "(Existing tasks keep their current value.)") == QMessageBox.StandardButton.Yes:
            self.lw.takeItem(self.lw.row(it))

    def result(self):
        names, renames = [], {}
        for i in range(self.lw.count()):
            it = self.lw.item(i)
            names.append(it.text())
            orig = it.data(Qt.ItemDataRole.UserRole)
            if orig and orig != it.text():
                renames[orig] = it.text()
        return names, renames


class SettingsDialog(QDialog):
    resetColumnsRequested = Signal()

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.db = win.db
        self.setWindowTitle("Settings")
        s = win.settings
        root = QVBoxLayout(self)
        tabs = QTabWidget(self)
        root.addWidget(tabs, 1)

        # ---------- General
        gen = QWidget()
        fl = QFormLayout(gen)
        self.app_name = QLineEdit(s["app_name"])
        fl.addRow("Application name (top banner):", self.app_name)
        fl.addRow("", QLabel(f"The banner always adds \u201c- version {APP_VERSION}\u201d after the name "
                                  "(shared with the phone app: the same whole number means the same features)."))
        self.banner_size = QSpinBox()
        self.banner_size.setRange(8, 40)
        self.banner_size.setValue(s["banner_font_size"])
        fl.addRow("Banner font size:", self.banner_size)
        self.ui_size = QSpinBox()
        self.ui_size.setRange(7, 24)
        self.ui_size.setValue(s["ui_font_size"])
        fl.addRow("Dialog / button font size:", self.ui_size)
        self.notes_size = QSpinBox()
        self.notes_size.setRange(7, 36)
        self.notes_size.setValue(s["notes_font_size"])
        fl.addRow("Notes default font size:", self.notes_size)
        self.date_fmt = QComboBox()
        self.date_fmt.setEditable(True)
        self.date_fmt.addItems(["yyyy-MM-dd", "MM/dd/yyyy", "MM/dd/yy", "dd/MM/yyyy",
                                "dd-MMM-yy", "ddd MMM d", "MMM d, yyyy"])
        self.date_fmt.setCurrentText(s["date_format"])
        fl.addRow("Date display format:", self.date_fmt)
        self.def_cat = QComboBox()
        self.def_cat.setEditable(True)
        self.def_cat.addItems(self.db.get_lookup("category"))
        self.def_cat.setCurrentText(s["default_category"])
        fl.addRow("Default category for new tasks:", self.def_cat)
        self.rollup = {}
        for key, label in (("followup", "NextDue"), ("complete_by", "Deadline")):
            cb = QComboBox()
            cb.addItem(f"Earliest {label} of its subtasks", "earliest")
            cb.addItem(f"Latest {label} of its subtasks", "latest")
            cb.addItem("None (leave it blank)", "none")
            cb.setCurrentIndex(max(0, cb.findData(s.get(f"rollup_{key}", "none"))))
            self.rollup[key] = cb
            fl.addRow(f"Parent with no {label} shows:", cb)
        fl.addRow("", QLabel("Shown in grey italics and never saved: a date you enter on the parent always wins."))
        tabs.addTab(gen, "General")

        # ---------- Appearance
        app = QWidget()
        al = QVBoxLayout(app)
        f2 = QFormLayout()
        self.font_family = QFontComboBox()
        self.font_family.setCurrentFont(QFont(s["font_family"]))
        f2.addRow("Task list font:", self.font_family)
        self.font_size = QSpinBox()
        self.font_size.setRange(6, 30)
        self.font_size.setValue(s["font_size"])
        f2.addRow("Task list font size:", self.font_size)
        self.row_pad = QSpinBox()
        self.row_pad.setRange(0, 12)
        self.row_pad.setValue(s["row_padding"])
        self.row_pad.setSuffix(" px")
        f2.addRow("Row padding (0 = tightest):", self.row_pad)
        self.indent = QSpinBox()
        self.indent.setRange(6, 60)
        self.indent.setValue(s["indentation"])
        self.indent.setSuffix(" px")
        f2.addRow("Subtask indentation:", self.indent)
        self.alt_rows = QCheckBox("Alternate row colours")
        self.alt_rows.setChecked(s["alt_rows"])
        self.row_lines = QCheckBox("Separator line between rows")
        self.row_lines.setChecked(s["row_lines"])
        self.strike = QCheckBox("Strike through tasks in the Done tab")
        self.strike.setChecked(s["strike_done"])
        f2.addRow(self.alt_rows)
        f2.addRow(self.row_lines)
        f2.addRow(self.strike)
        al.addLayout(f2)
        cg = QGroupBox("Colours")
        cgl = QGridLayout(cg)
        self.color_btns = {}
        for i, (key, label) in enumerate(COLOR_LABELS):
            r, c = divmod(i, 2)
            cgl.addWidget(QLabel(label + ":"), r, c * 2)
            b = ColorButton(s["colors"][key])
            self.color_btns[key] = b
            cgl.addWidget(b, r, c * 2 + 1)
        al.addWidget(cg)
        presets = QHBoxLayout()
        presets.addWidget(QLabel("Presets:"))
        for name in ("Light", "Dark", "Solarized"):
            b = QPushButton(name)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, n=name: self._preset(n))
            presets.addWidget(b)
        rb = QPushButton("Restore default appearance")
        rb.setAutoDefault(False)
        rb.clicked.connect(self._restore_defaults)
        presets.addStretch(1)
        presets.addWidget(rb)
        al.addLayout(presets)
        al.addStretch(1)
        tabs.addTab(app, "Appearance")

        # ---------- Lists
        lists = QWidget()
        ll = QHBoxLayout(lists)
        self.ed_context = ListEditor("Realms", self.db.get_lookup("context"))
        self.ed_category = ListEditor("Categories", self.db.get_lookup("category"))
        self.ed_verb = ListEditor("Verbs", self.db.get_lookup("verb"))
        self.ed_status = ListEditor("Statuses", self.db.get_lookup("status"))
        for ed in (self.ed_context, self.ed_category, self.ed_verb, self.ed_status):
            ll.addWidget(ed)
        tabs.addTab(lists, "Realms / Categories / Verbs / Statuses")

        # ---------- Active count
        cnt = QWidget()
        cl = QVBoxLayout(cnt)
        cl.addWidget(QLabel("Tasks with any of the ticked values are left out of the number on the Active tab "
                            "(for example template projects). They still show in the list."))
        row = QHBoxLayout()
        excl = s.get("count_exclude") or {}
        self.count_lists = {}
        for kind, title in (("category", "Category"), ("verb", "Verb"), ("status", "Status")):
            box = QGroupBox(title)
            bl = QVBoxLayout(box)
            lw = QListWidget()
            chosen = list(excl.get(kind) or [])
            for v in self.db.get_lookup(kind) + [v for v in chosen if v not in self.db.get_lookup(kind)]:
                it = QListWidgetItem(v)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if v in chosen else Qt.CheckState.Unchecked)
                lw.addItem(it)
            bl.addWidget(lw)
            row.addWidget(box)
            self.count_lists[kind] = lw
        cl.addLayout(row, 1)
        self.count_subtasks = QCheckBox("Also leave out the subtasks of a left-out task")
        self.count_subtasks.setChecked(bool(s.get("count_exclude_subtasks", True)))
        cl.addWidget(self.count_subtasks)
        tabs.addTab(cnt, "Active count")

        # ---------- Columns
        cols = QWidget()
        cl = QVBoxLayout(cols)
        cl.addWidget(QLabel("Drag the edges of the column headers in the task list to resize columns.\n"
                            "Widths are remembered between sessions."))
        rc = QPushButton("Reset column widths")
        rc.setAutoDefault(False)
        rc.clicked.connect(self._reset_columns)
        cl.addWidget(rc, 0, Qt.AlignmentFlag.AlignLeft)
        rs = QPushButton("Reset sort to manual order")
        rs.setAutoDefault(False)
        rs.clicked.connect(lambda: self.win.set_manual_order())
        cl.addWidget(rs, 0, Qt.AlignmentFlag.AlignLeft)
        cl.addStretch(1)
        tabs.addTab(cols, "Columns")

        # ---------- Data (database file / OneDrive)
        data = QWidget()
        dl = QVBoxLayout(data)
        dl.addWidget(QLabel("<b>Database file in use</b>"))
        self.db_path_label = QLabel(win.db_path or "(unknown)")
        self.db_path_label.setWordWrap(True)
        self.db_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dl.addWidget(self.db_path_label)
        last = cloud.last_saved_text(self.db)
        if last:
            dl.addWidget(QLabel(last))
        info = QLabel(
            "To use your tasks on both this computer and the phone app, keep the database in your "
            "<b>OneDrive</b> folder and link the phone app to the same file "
            "(phone: Settings \u2192 Data \u2192 Link to OneDrive).<br><br>"
            "Use one device at a time: close the app here before using the phone, and wait for OneDrive "
            "to finish syncing. Each app warns you if the other still has the list open.")
        info.setWordWrap(True)
        dl.addWidget(info)
        b_move = QPushButton("Move my tasks to OneDrive\u2026")
        b_move.setAutoDefault(False)
        b_move.clicked.connect(self._move_to_onedrive)
        b_open = QPushButton("Open a different database file\u2026")
        b_open.setAutoDefault(False)
        b_open.clicked.connect(self._open_other_db)
        b_show = QPushButton("Show in folder")
        b_show.setAutoDefault(False)
        b_show.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.dirname(self.win.db_path))))
        for b in (b_move, b_open, b_show):
            dl.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        dl.addStretch(1)
        tabs.addTab(data, "Data")

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Apply
                              | QDialogButtonBox.StandardButton.Cancel, self)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        root.addWidget(bb)
        self.resize(760, 560)

    def _move_to_onedrive(self):
        default = os.path.join(cloud.onedrive_folder(), "TaskList", "tasklist.db")
        try:
            os.makedirs(os.path.dirname(default), exist_ok=True)
        except OSError:
            pass
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the task database in OneDrive", default, "Task database (*.db)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        if not path.lower().endswith(".db"):
            path += ".db"
        copy_current = True
        if os.path.exists(path) and os.path.abspath(path) != os.path.abspath(self.win.db_path):
            box = QMessageBox(self)
            box.setWindowTitle("Database already there")
            box.setText(f"{os.path.basename(path)} already exists in that folder "
                        "(perhaps saved by the phone app).")
            use = box.addButton("Use that file", QMessageBox.ButtonRole.AcceptRole)
            over = box.addButton("Replace it with my tasks here", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is use:
                copy_current = False
            elif box.clickedButton() is not over:
                return
        if self.win.switch_database(path, copy_current):
            QMessageBox.information(self, "OneDrive", f"Your task list is now stored in:\n{path}\n\n"
                                    "On the phone: Settings \u2192 Data \u2192 Link to OneDrive, "
                                    "then pick this file.")
            self.accept()

    def _open_other_db(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open task database", os.path.dirname(self.win.db_path),
                                              "Task database (*.db);;All files (*)")
        if path and self.win.switch_database(path, copy_current=False):
            self.accept()

    def _reset_columns(self):
        self.win.reset_column_widths()
        QMessageBox.information(self, "Columns", "Column widths have been reset.")

    def _preset(self, name):
        base = copy.deepcopy(DEFAULT_SETTINGS["colors"])
        if name == "Dark":
            base.update({"banner_bg": "#1e2a38", "banner_fg": "#e8eef6", "window_bg": "#22262c",
                         "window_fg": "#dfe3e8", "list_bg": "#1b1e23", "list_fg": "#e3e6ea",
                         "alt_bg": "#21252b", "sel_bg": "#2f4f7a", "sel_fg": "#ffffff",
                         "header_bg": "#2b3038", "header_fg": "#dfe3e8", "row_line": "#2c3037",
                         "done_fg": "#7d848e", "overdue_fg": "#ff6b6b", "followup_fg": "#ffb74d",
                         "link_fg": "#6cb6ff"})
        elif name == "Solarized":
            base.update({"banner_bg": "#073642", "banner_fg": "#eee8d5", "window_bg": "#eee8d5",
                         "window_fg": "#586e75", "list_bg": "#fdf6e3", "list_fg": "#586e75",
                         "alt_bg": "#f5efdc", "sel_bg": "#d9e8e2", "sel_fg": "#073642",
                         "header_bg": "#e6dfc8", "header_fg": "#586e75", "row_line": "#e8e1cc",
                         "done_fg": "#93a1a1", "overdue_fg": "#dc322f", "followup_fg": "#cb4b16",
                         "link_fg": "#268bd2"})
        for k, b in self.color_btns.items():
            b.set_color(base[k])

    def _restore_defaults(self):
        d = DEFAULT_SETTINGS
        self.font_family.setCurrentFont(QFont(d["font_family"]))
        self.font_size.setValue(d["font_size"])
        self.ui_size.setValue(d["ui_font_size"])
        self.banner_size.setValue(d["banner_font_size"])
        self.notes_size.setValue(d["notes_font_size"])
        self.row_pad.setValue(d["row_padding"])
        self.indent.setValue(d["indentation"])
        self.alt_rows.setChecked(d["alt_rows"])
        self.row_lines.setChecked(d["row_lines"])
        self.strike.setChecked(d["strike_done"])
        for k, b in self.color_btns.items():
            b.set_color(d["colors"][k])

    def _apply(self):
        s = self.win.settings
        s["app_name"] = self.app_name.text().strip() or DEFAULT_SETTINGS["app_name"]
        s["banner_font_size"] = self.banner_size.value()
        s["ui_font_size"] = self.ui_size.value()
        s["notes_font_size"] = self.notes_size.value()
        s["date_format"] = self.date_fmt.currentText().strip() or "yyyy-MM-dd"
        s["default_category"] = self.def_cat.currentText().strip() or "Task"
        for key, cb in self.rollup.items():
            s[f"rollup_{key}"] = cb.currentData()
        s["font_family"] = self.font_family.currentFont().family()
        s["font_size"] = self.font_size.value()
        s["row_padding"] = self.row_pad.value()
        s["indentation"] = self.indent.value()
        s["alt_rows"] = self.alt_rows.isChecked()
        s["row_lines"] = self.row_lines.isChecked()
        s["strike_done"] = self.strike.isChecked()
        s["colors"] = {k: b.color for k, b in self.color_btns.items()}
        excl = {}
        for kind, lw in self.count_lists.items():
            excl[kind] = [lw.item(i).text() for i in range(lw.count())
                          if lw.item(i).checkState() == Qt.CheckState.Checked]
        s["count_exclude_subtasks"] = self.count_subtasks.isChecked()
        for kind, ed in (("context", self.ed_context), ("category", self.ed_category),
                         ("verb", self.ed_verb), ("status", self.ed_status)):
            names, renames = ed.result()
            if kind in excl:     # a renamed value stays left out under its new name
                excl[kind] = [renames.get(v, v) for v in excl[kind]]
                lw = self.count_lists[kind]
                for i in range(lw.count()):
                    lw.item(i).setText(renames.get(lw.item(i).text(), lw.item(i).text()))
            for old, new in renames.items():
                self.db.rename_value(kind, old, new)
            self.db.set_lookup(kind, names)
            # re-baseline so a second Apply doesn't repeat renames
            for i in range(ed.lw.count()):
                ed.lw.item(i).setData(Qt.ItemDataRole.UserRole, ed.lw.item(i).text())
        s["count_exclude"] = excl
        self.win.save_settings()
        self.win.apply_settings()

    def _ok(self):
        self._apply()
        self.accept()
