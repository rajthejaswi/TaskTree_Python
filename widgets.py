"""Shared widgets: column definitions, nullable editors, the task tree."""
from __future__ import annotations

import re

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QPen, QPolygon
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QCompleter,
                               QDateEdit, QDoubleSpinBox, QHeaderView, QLineEdit,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QTabBar, QTreeWidget)

# (key, header, default width)
COLUMNS = [
    ("context", "Realm", 90),
    ("priority", "Priority", 62),
    ("category", "Category", 85),
    ("task", "Task", 380),
    ("verb", "Verb", 85),
    ("followup", "NextDue", 120),
    ("complete_by", "Deadline", 120),
    ("status", "Status", 85),
    ("assigned_to", "Assigned", 110),
    ("info", "Info", 120),
]
COL_INDEX = {k: i for i, (k, _, _) in enumerate(COLUMNS)}
TASK_COL = COL_INDEX["task"]
INFO_COL = COL_INDEX["info"]
DATE_KEYS = ("followup", "complete_by")
TIME_KEYS = {"followup": "followup_time", "complete_by": "complete_by_time"}   # optional hh:mm per date
LOOKUP_KEYS = ("context", "category", "verb", "status")
# Column keys before Status was added. Saved column widths and the sorted column are stored by
# position, so settings saved with this layout are remapped by key (see dialogs.merged_settings).
OLD_COLUMN_KEYS = ["context", "priority", "category", "task", "verb", "followup", "complete_by",
                   "assigned_to", "info"]

ID_ROLE = Qt.ItemDataRole.UserRole
RAW_ROLE = Qt.ItemDataRole.UserRole + 1
CHECK_ROLE = Qt.ItemDataRole.UserRole + 2
DEPTH_ROLE = Qt.ItemDataRole.UserRole + 3   # nesting level, used to indent the Category cell
CATEGORY_COL = COL_INDEX["category"]

NULL_DATE = QDate(1900, 1, 1)

ICON_NOTES = "\U0001F4DD"   # memo
ICON_LINKS = "\U0001F517"   # link
ICON_ATTACH = "\U0001F4CE"  # paperclip
ICON_BLOCKED = "\U0001F512"  # lock: waits for other tasks (deps.py)


def iso_to_qdate(s: str) -> QDate | None:
    if not s:
        return None
    d = QDate.fromString(s, Qt.DateFormat.ISODate)
    return d if d.isValid() else None


def normalize_time(text: str) -> str | None:
    """'9:05'/'09:05'/'0905' -> '09:05'; '' -> ''; anything invalid -> None."""
    t = (text or "").strip()
    if not t:
        return ""
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})", t)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


ROLLUP_MODES = ("earliest", "latest", "none")
ROLLUP_DEFAULTS = {"followup": "earliest", "complete_by": "latest"}


def rolled_up_dates(tasks: dict, children: dict, modes: dict) -> dict:
    """Dates a parent task shows when its own NextDue / Deadline is blank.

    For each of "followup" and "complete_by" whose mode (in `modes`) is "earliest" or "latest",
    a task with no date of its own takes the earliest / latest date (and its time) among its
    not-done subtasks, at any depth (a subtask without its own date counts with its rolled-up one).
    Returns {task_id: {key: (date, time)}} for tasks that get a rolled-up date. Nothing is stored.
    """
    out: dict = {}
    for key, tkey in TIME_KEYS.items():
        mode = modes.get(key, "none")
        if mode not in ("earliest", "latest"):
            continue
        pick = min if mode == "earliest" else max
        memo: dict = {}

        def eff(tid):
            """(date, time) this task shows for `key`: its own, else from its subtasks."""
            if tid in memo:
                return memo[tid]
            memo[tid] = None                       # guards against a damaged (looping) tree
            t = tasks[tid]
            if t.get(key):
                memo[tid] = (t[key], t.get(tkey) or "")
                return memo[tid]
            cands = [eff(c) for c in children.get(tid, []) if not tasks[c]["done"]]
            cands = [c for c in cands if c]
            if cands:
                memo[tid] = pick(cands, key=lambda dt: f"{dt[0]} {dt[1]}")
                out.setdefault(tid, {})[key] = memo[tid]
            return memo[tid]
        for tid in tasks:
            eff(tid)
    return out


def deadline_overdue(t: dict, today: str, now_hm: str) -> bool:
    """Past its Deadline: an earlier date, or today with a time that has passed."""
    d = t.get("complete_by") or ""
    if not d:
        return False
    if d < today:
        return True
    tm = t.get("complete_by_time") or ""
    return d == today and bool(tm) and tm < now_hm


def nextdue_reached(t: dict, today: str, now_hm: str) -> bool:
    """NextDue has arrived: an earlier date, today with no time, or today at/after its time."""
    d = t.get("followup") or ""
    if not d or d > today:
        return False
    tm = t.get("followup_time") or ""
    return d < today or not tm or tm <= now_hm


def format_value(key: str, raw, date_fmt: str) -> str:
    if raw is None or raw == "":
        return ""
    if key == "priority":
        try:
            return f"{float(raw):.2f}"
        except (TypeError, ValueError):
            return ""
    if key in DATE_KEYS:
        d = iso_to_qdate(raw)
        return d.toString(date_fmt) if d else str(raw)
    return str(raw)


# --------------------------------------------------------------- editors
class NullableDateEdit(QDateEdit):
    """A QDateEdit that can be empty.

    Empty is shown blank.  When the user starts interacting with an empty field
    it jumps to today; if they leave without changing anything it stays empty.
    Delete/Backspace with the whole text selected clears it.
    """

    def __init__(self, parent=None, date_fmt="yyyy-MM-dd"):
        super().__init__(parent)
        self.setCalendarPopup(True)
        self.setDisplayFormat(date_fmt)
        self.setMinimumDate(NULL_DATE)
        self.setSpecialValueText(" ")
        self._was_null = True
        self._touched = False
        self._internal = False
        self.dateChanged.connect(self._on_changed)
        self.calendarWidget().clicked.connect(self._mark_touched)
        self.calendarWidget().activated.connect(self._mark_touched)
        self._cal = self.calendarWidget()
        self._cal.installEventFilter(self)
        self.set_iso("")

    def _on_changed(self, _d):
        if not self._internal:
            self._touched = True

    def _mark_touched(self, *_):
        self._touched = True

    def _set_internal(self, d: QDate):
        self._internal = True
        self.setDate(d)
        self._internal = False

    def set_iso(self, s: str):
        d = iso_to_qdate(s)
        self._was_null = d is None
        self._touched = False
        self._set_internal(d or NULL_DATE)

    def iso(self) -> str:
        d = self.date()
        if d == NULL_DATE:
            return ""
        if self._was_null and not self._touched:
            return ""
        return d.toString("yyyy-MM-dd")

    def clear_date(self):
        self._touched = True
        self._internal = True
        self.setDate(NULL_DATE)
        self._internal = False

    def _wake(self):
        if self.date() == NULL_DATE:
            self._set_internal(QDate.currentDate())

    def mousePressEvent(self, e):
        self._wake()
        super().mousePressEvent(e)

    def focusInEvent(self, e):
        self._wake()
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        # Opening the calendar popup moves focus to it: keep today showing there rather than
        # blanking the field (which made the calendar open at January 1900).
        if e.reason() == Qt.FocusReason.PopupFocusReason or self.calendarWidget().isVisible():
            return
        if not self.iso():
            self._set_internal(NULL_DATE)

    def eventFilter(self, obj, e):
        # Whenever the calendar pops up on an empty field, show this month with today selected.
        if obj is self._cal and e.type() == QEvent.Type.Show and self.date() == NULL_DATE:
            self._set_internal(QDate.currentDate())
            self._cal.setSelectedDate(QDate.currentDate())
        return super().eventFilter(obj, e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and \
                e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.clear_date()
            return
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and \
                self.lineEdit().selectedText() == self.lineEdit().text():
            self.clear_date()
            return
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape,
                       Qt.Key.Key_Tab, Qt.Key.Key_Backtab):   # Enter = Save, not a date change
            was = self._touched
            super().keyPressEvent(e)
            self._touched = was
            return
        self._touched = True
        super().keyPressEvent(e)


class PrioritySpin(QDoubleSpinBox):
    """0.00 – 99.99, blank means 'no priority'."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDecimals(2)
        self.setRange(-1.0, 99.99)
        self.setSingleStep(1.0)
        self.setSpecialValueText(" ")
        self.setAlignment(Qt.AlignmentFlag.AlignRight)

    def set_priority(self, v):
        self.setValue(-1.0 if v is None or v == "" else float(v))

    def priority(self):
        v = self.value()
        return None if v < 0 else round(v, 2)


def make_lookup_combo(parent, items, current=""):
    cb = QComboBox(parent)
    cb.setEditable(True)
    cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    cb.addItem("")
    cb.addItems(items)
    if current and current not in items:
        cb.addItem(current)
    cb.setCurrentText(current or "")
    cb.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    return cb


class TimeEdit(QLineEdit):
    """Optional time of day, typed as hh:mm (24-hour). Blank means no time."""

    def __init__(self, parent=None, value: str = ""):
        super().__init__(value or "", parent)
        self.setPlaceholderText("hh:mm")
        self.setToolTip("Optional time, 24-hour hh:mm (e.g. 14:30). Leave blank for no time.")
        self.setMaxLength(5)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("00:00") + 24)
        self.editingFinished.connect(self._tidy)

    def _tidy(self):
        v = normalize_time(self.text())
        if v is not None and v != self.text():
            self.setText(v)

    def time(self) -> str | None:
        """'HH:MM', '' for none, or None if what's typed isn't a valid time."""
        return normalize_time(self.text())


# --------------------------------------------------------------- delegate
class TaskDelegate(QStyledItemDelegate):
    """Inline editors for the task tree cells."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.allow_task_edit = False   # set only while F2 opens an editor on the Task column

    def paint(self, painter, option, index):
        """Indent the Category cell by the task's nesting level, like the Task column."""
        depth = index.data(DEPTH_ROLE) if index.column() == CATEGORY_COL else 0
        if not depth:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = option.widget
        style = widget.style() if widget else None
        if style:   # background/selection across the whole cell first
            style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, opt, painter, widget)
        step = widget.indentation() if widget is not None and hasattr(widget, "indentation") else 20
        shifted = QStyleOptionViewItem(option)
        shifted.rect = option.rect.adjusted(min(depth * step, max(0, option.rect.width() - 20)), 0, 0, 0)
        super().paint(painter, shifted, index)

    def createEditor(self, parent, option, index):
        key = COLUMNS[index.column()][0]
        if key == "info":
            return None
        if key == "task" and not self.allow_task_edit:   # double-click on Task opens details instead
            return None
        if key in LOOKUP_KEYS:
            return make_lookup_combo(parent, self.win.db.get_lookup(key))
        if key == "priority":
            return PrioritySpin(parent)
        if key in DATE_KEYS:
            return NullableDateEdit(parent, self.win.settings["date_format"])
        ed = QLineEdit(parent)
        if key == "assigned_to":
            comp = QCompleter(self.win.db.distinct_values("assigned_to"), ed)
            comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            ed.setCompleter(comp)
        return ed

    def setEditorData(self, editor, index):
        key = COLUMNS[index.column()][0]
        raw = index.data(RAW_ROLE)
        if key in LOOKUP_KEYS:
            editor.setCurrentText(raw or "")
        elif key == "priority":
            editor.set_priority(raw)
        elif key in DATE_KEYS:
            editor.set_iso(raw or "")
        else:
            editor.setText(raw or "")

    def setModelData(self, editor, model, index):
        key = COLUMNS[index.column()][0]
        if key in LOOKUP_KEYS:
            raw = editor.currentText().strip()
        elif key == "priority":
            raw = editor.priority()
        elif key in DATE_KEYS:
            raw = editor.iso()
        else:
            raw = editor.text().strip()
        if raw == index.data(RAW_ROLE):
            return
        model.setData(index, raw, RAW_ROLE)
        model.setData(index, format_value(key, raw, self.win.settings["date_format"]),
                      Qt.ItemDataRole.DisplayRole)


# --------------------------------------------------------------- tree
class TaskHeader(QHeaderView):
    """Column header with a small sort area at the right end of each column name.

    The area is set off by a thin line and shows \u25b2 / \u25bc when that column is sorted (blank otherwise).
    A click on it sorts; a click on the name can do something else (filter, in the Active and Focus tabs).
    The line between columns, where they can be resized, is drawn by the style sheet (main.py).
    """
    ZONE = 16                                   # width of the sort area, in pixels

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.sort_col = -1
        self.sort_desc = False
        self.zone_line = QColor("#9aa0a6")
        self.arrow_color = QColor("#1f2328")
        self.last_click_in_zone = False

    def set_sort(self, col, desc):
        self.sort_col, self.sort_desc = (-1 if col is None else col), bool(desc)
        self.viewport().update()

    def zone_rect(self, rect: QRect) -> QRect:
        return QRect(rect.right() - self.ZONE + 1, rect.top(), self.ZONE, rect.height())

    def in_zone(self, pos: QPoint) -> bool:
        i = self.logicalIndexAt(pos)
        if i < 0:
            return False
        right = self.sectionViewportPosition(i) + self.sectionSize(i)
        return right - self.ZONE - 2 <= pos.x() <= right - 4      # leave the resize edge alone

    def mousePressEvent(self, e):
        self.last_click_in_zone = self.in_zone(e.position().toPoint())
        super().mousePressEvent(e)

    def paintSection(self, painter, rect, index):
        painter.save()
        super().paintSection(painter, rect, index)
        painter.restore()
        if not rect.isValid() or rect.width() < self.ZONE + 8:
            return
        painter.save()
        z = self.zone_rect(rect)
        painter.setPen(QPen(self.zone_line, 1))
        painter.drawLine(z.left(), rect.top() + 4, z.left(), rect.bottom() - 4)
        if index == self.sort_col:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(self.arrow_color))
            cx, cy = z.center().x() + 1, z.center().y()
            if self.sort_desc:
                pts = [QPoint(cx - 4, cy - 2), QPoint(cx + 4, cy - 2), QPoint(cx, cy + 3)]
            else:
                pts = [QPoint(cx - 4, cy + 2), QPoint(cx + 4, cy + 2), QPoint(cx, cy - 3)]
            painter.drawPolygon(QPolygon(pts))
        painter.restore()


class TaskTree(QTreeWidget):
    moveRequested = Signal(str)                 # 'up' | 'down' | 'left' | 'right'
    dropRequested = Signal(list, object, str)   # ids, target id, 'into'|'before'|'after'|'root'
    deleteRequested = Signal()
    detailsRequested = Signal()
    toggleDoneRequested = Signal()
    bulkEditRequested = Signal()                # Enter / F2 with several tasks selected

    def __init__(self, done_mode: bool, parent=None):
        super().__init__(parent)
        self.done_mode = done_mode
        self.setHeader(TaskHeader(self))          # sort area at the end of each column name
        self.setColumnCount(len(COLUMNS))
        self.setHeaderLabels([h for _, h, _ in COLUMNS])
        self.setTreePosition(TASK_COL)          # indentation & checkbox live in the Task column
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)   # right-click menu (main.py)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setRootIsDecorated(True)
        self.setExpandsOnDoubleClick(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                             | QAbstractItemView.EditTrigger.EditKeyPressed)
        hdr = self.header()
        hdr.setSectionsMovable(False)
        hdr.setSectionsClickable(True)
        hdr.setStretchLastSection(True)
        hdr.setMinimumSectionSize(30)
        self.view = None                        # "active", "done" or a custom tab's name (main.py)
        self.setDragEnabled(True)               # Done tasks can be dragged onto another tab
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        if done_mode:
            self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        else:
            self.setAcceptDrops(True)
            self.viewport().setAcceptDrops(True)
            self.setDropIndicatorShown(True)
            self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

    # --- helpers
    def all_items(self):
        stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount() - 1, -1, -1)]
        while stack:
            it = stack.pop()
            yield it
            for i in range(it.childCount() - 1, -1, -1):
                stack.append(it.child(i))

    def selected_top_items(self):
        """Selected items (visual order) that don't have a selected ancestor."""
        out = []
        for it in self.all_items():
            if not it.isSelected():
                continue
            p, covered = it.parent(), False
            while p is not None:
                if p.isSelected():
                    covered = True
                    break
                p = p.parent()
            if not covered:
                out.append(it)
        return out

    def selected_ids(self):
        return [it.data(0, ID_ROLE) for it in self.selected_top_items()]

    # --- keyboard
    def keyPressEvent(self, e):
        if self.state() == QAbstractItemView.State.EditingState:
            return super().keyPressEvent(e)
        key, mods = e.key(), e.modifiers()
        ctrl = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        arrows = {Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down",
                  Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right"}
        if ctrl and key in arrows:
            if not self.done_mode:
                self.moveRequested.emit(arrows[key])
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2) and \
                len(self.selectedItems()) > 1:
            self.bulkEditRequested.emit()
            return
        if key == Qt.Key.Key_Delete:
            self.deleteRequested.emit()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.detailsRequested.emit()
            return
        if key == Qt.Key.Key_F2 and self.currentColumn() == TASK_COL:
            item = self.currentItem()
            delegate = self.itemDelegate()
            if item is not None and isinstance(delegate, TaskDelegate):
                delegate.allow_task_edit = True
                try:
                    self.editItem(item, TASK_COL)    # editor is created synchronously
                finally:
                    delegate.allow_task_edit = False
            return
        if key == Qt.Key.Key_Space:
            self.toggleDoneRequested.emit()
            return
        super().keyPressEvent(e)

    # --- drag & drop (the database does the move, then the view reloads)
    def dragMoveEvent(self, e):
        if self.done_mode or e.source() is not self:
            e.ignore()
            return
        super().dragMoveEvent(e)

    def dropEvent(self, e):
        if self.done_mode or e.source() is not self:
            e.ignore()
            return
        target = self.itemAt(e.position().toPoint())
        ind = self.dropIndicatorPosition()
        P = QAbstractItemView.DropIndicatorPosition
        if target is None or ind == P.OnViewport:
            mode, tid = "root", None
        elif ind == P.OnItem:
            mode, tid = "into", target.data(0, ID_ROLE)
        elif ind == P.AboveItem:
            mode, tid = "before", target.data(0, ID_ROLE)
        else:
            mode, tid = "after", target.data(0, ID_ROLE)
        ids = self.selected_ids()
        # Tell Qt nothing was moved so it does not touch the items itself.
        e.setDropAction(Qt.DropAction.IgnoreAction)
        e.accept()
        self.setState(QAbstractItemView.State.NoState)
        self.viewport().update()
        QTimer.singleShot(0, lambda: self.dropRequested.emit(ids, tid, mode))


class TaskTabBar(QTabBar):
    """Tab bar that takes tasks dragged from a list and dropped on another tab's name."""
    tasksDropped = Signal(int, object)          # tab index, the TaskTree they came from

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._hover = -1
        self.accepts = None          # optional: index -> bool, whether tasks may be dropped on that tab

    def _target(self, e):
        i = self.tabAt(e.position().toPoint())
        src = e.source()
        ok = isinstance(src, TaskTree) and i >= 0 and i != self.currentIndex() and \
            (self.accepts is None or self.accepts(i))
        return i if ok else -1

    def _set_hover(self, i):
        if i != self._hover:
            self._hover = i
            self.update()

    def dragEnterEvent(self, e):
        if isinstance(e.source(), TaskTree):
            e.accept()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        i = self._target(e)
        self._set_hover(i)
        if i >= 0:
            e.setDropAction(Qt.DropAction.MoveAction)
            e.accept()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._set_hover(-1)

    def dropEvent(self, e):
        i = self._target(e)
        self._set_hover(-1)
        if i < 0:
            e.ignore()
            return
        src = e.source()
        # Tell Qt nothing was moved, so the list it came from doesn't remove the items itself.
        e.setDropAction(Qt.DropAction.IgnoreAction)
        e.accept()
        QTimer.singleShot(0, lambda: self.tasksDropped.emit(i, src))

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._hover >= 0:                     # outline the tab the tasks would go to
            p = QPainter(self)
            pen = QPen(self.palette().color(QPalette.ColorRole.Highlight))
            pen.setWidth(2)
            p.setPen(pen)
            p.drawRect(self.tabRect(self._hover).adjusted(1, 1, -2, -2))
            p.end()


class FileDropList:
    """Mixin helper: install on a QListWidget to accept dropped files."""

    @staticmethod
    def install(widget, callback):
        widget.setAcceptDrops(True)
        widget.viewport().setAcceptDrops(True)
        filt = _FileDropFilter(widget, callback)
        widget.viewport().installEventFilter(filt)
        widget._file_drop_filter = filt


class _FileDropFilter(QObject):
    def __init__(self, parent, callback):
        super().__init__(parent)
        self.callback = callback

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if ev.mimeData().hasUrls():
                ev.acceptProposedAction()
                return True
        elif t == QEvent.Type.Drop and ev.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
            ev.acceptProposedAction()
            if paths:
                self.callback(paths)
            return True
        return False
