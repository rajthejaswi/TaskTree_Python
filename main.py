#!/usr/bin/env python3
"""Task List – a nested task manager backed by a single SQLite database.

Run:  python main.py [--db path/to/tasks.db]
"""
from __future__ import annotations

import argparse
from datetime import date
import os
import shutil
import sys

from PySide6.QtCore import QByteArray, QDate, QTime, QItemSelectionModel, QPoint, QTimer, Qt
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QPolygon, QShortcut)
from PySide6.QtWidgets import (QApplication, QCalendarWidget, QDialog,
                               QDialogButtonBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QSplashScreen,
                               QTabWidget, QToolButton, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

import cloud
import deps
import focus as fz
import recur
import single
import version
from focus import FocusBar, FocusFilterDialog
from repeat_ui import RepeatDialog, first_date_for, strip_from
from version import APP_VERSION
from db import ACTIVE, DONE, Database
from dialogs import BulkEditDialog, DetailDialog, SettingsDialog, merged_settings
from widgets import (TaskHeader, ICON_BLOCKED, ROLLUP_DEFAULTS, rolled_up_dates, TIME_KEYS, TimeEdit, deadline_overdue, nextdue_reached, normalize_time, CATEGORY_COL, CHECK_ROLE, COL_INDEX, COLUMNS, DEPTH_ROLE, ICON_ATTACH,
                     ICON_LINKS, ICON_NOTES, ID_ROLE, INFO_COL, RAW_ROLE,
                     TASK_COL, TaskDelegate, TaskTabBar, TaskTree, format_value)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(APP_DIR, "icons")


CUSTOM_ICON = os.path.join(ICON_DIR, "custom_icon.png")   # drop your own PNG here to replace the feather


def custom_icon_path():
    return CUSTOM_ICON if os.path.exists(CUSTOM_ICON) else None


def _make_custom_ico(png: str):
    """Create icons/custom_icon.ico from the custom PNG (for Windows desktop shortcuts)."""
    ico = os.path.join(ICON_DIR, "custom_icon.ico")
    try:
        if not os.path.exists(ico) or os.path.getmtime(ico) < os.path.getmtime(png):
            img = QImage(png)
            if not img.isNull():
                img.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation).save(ico, "ICO")
    except Exception:
        pass


def banner_pixmap(size: int, color: str, dpr: float = 1.0) -> QPixmap:
    """Icon shown next to the app name: your custom PNG, or the feather tinted to the banner text colour."""
    px = max(8, int(size * dpr))
    custom = custom_icon_path()
    if custom:
        pm = QPixmap(custom)
        if pm.isNull():
            return QPixmap()
        pm = pm.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        return pm
    glyph = QPixmap(os.path.join(ICON_DIR, "feather_glyph.png"))
    if glyph.isNull():
        return QPixmap()
    glyph = glyph.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    tinted = QPixmap(glyph.size())
    tinted.fill(Qt.GlobalColor.transparent)
    p = QPainter(tinted)
    p.drawPixmap(0, 0, glyph)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(tinted.rect(), QColor(color))
    p.end()
    tinted.setDevicePixelRatio(dpr)
    return tinted


def app_icon() -> QIcon:
    """App icon in all sizes (title bar, taskbar, Alt-Tab, dock). A custom PNG wins over the feather."""
    custom = custom_icon_path()
    if custom:
        _make_custom_ico(custom)
        return QIcon(custom)
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        path = os.path.join(ICON_DIR, f"app_icon_{size}.png")
        if os.path.exists(path):
            icon.addFile(path)
    return icon


def set_windows_app_id():
    """On Windows, make the taskbar show our icon instead of Python's."""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TaskList.Desktop.App")
        except Exception:
            pass


def startup_splash():
    """A small "Opening Task List…" window, shown until the main window is ready."""
    try:
        pm = QPixmap(340, 96)
        pm.fill(QColor("#2b4c7e"))
        p = QPainter(pm)
        icon = app_icon().pixmap(56, 56)
        p.drawPixmap(20, 20, icon)
        p.setPen(QColor("white"))
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        p.setFont(f)
        p.drawText(92, 22, 240, 52, int(Qt.AlignmentFlag.AlignVCenter), "Opening Task List\u2026")
        p.end()
        # Not "stay on top": a OneDrive question asked while starting must not be hidden behind it.
        sp = QSplashScreen(pm, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint)
        sp.show()
        QApplication.processEvents()
        return sp
    except Exception:      # noqa: BLE001 - the splash is only a courtesy
        return None


def pick_date(parent, title: str, start_iso: str = "") -> str | None:
    """Small calendar dialog. Returns an ISO date, or None if cancelled."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    cal = QCalendarWidget(dlg)
    cal.setGridVisible(True)
    start = QDate.fromString(start_iso, Qt.DateFormat.ISODate) if start_iso else QDate()
    cal.setSelectedDate(start if start.isValid() else QDate.currentDate())
    lay.addWidget(cal)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    cal.activated.connect(lambda _d: dlg.accept())   # double-click / Enter picks the date
    lay.addWidget(bb)
    if dlg.exec():
        return cal.selectedDate().toString("yyyy-MM-dd")
    return None


def notes_count(plain: str) -> int:
    return sum(1 for line in (plain or "").splitlines() if line.strip())


class MainWindow(QMainWindow):
    def __init__(self, db: Database, db_path: str = ""):
        super().__init__()
        self.db = db
        self.db_path = os.path.abspath(db_path) if db_path else ""
        self.settings = merged_settings(db.get_setting("app_settings"))
        self._loading = False
        self._syncing_widths = False
        self._tasks: dict[int, dict] = {}
        self._waits, self._blocked, self._blocks = [], {}, {}      # "Waits for" links (deps.py)
        self._width_timer = QTimer(self, singleShot=True, interval=400)
        self._width_timer.timeout.connect(self._save_widths)

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ------------- banner (icon + application name)
        self.banner_bar = QWidget(self)
        self.banner_bar.setObjectName("BannerBar")
        self.banner_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bh = QHBoxLayout(self.banner_bar)
        bh.setContentsMargins(12, 6, 12, 6)
        bh.setSpacing(8)
        self.banner_icon = QLabel(self.banner_bar)
        self.banner_icon.setObjectName("BannerIcon")
        self.banner = QLabel(self.banner_bar)
        self.banner.setObjectName("Banner")
        bh.addWidget(self.banner_icon)
        bh.addWidget(self.banner, 1)
        # Sync status at a glance (OneDrive / changed elsewhere / local); click for details.
        self.sync_btn = QToolButton(self.banner_bar)
        self.sync_btn.setObjectName("SyncStatus")
        self.sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_btn.setAutoRaise(True)
        self.sync_btn.clicked.connect(self.show_sync_details)
        bh.addWidget(self.sync_btn)
        root.addWidget(self.banner_bar)
        self._sync_state = "ok"
        self._sync_detail = ""
        self.session_token = None
        self._marker_icon = None
        self._items_by_mode = {}

        body = QWidget(self)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(6, 5, 6, 4)
        bl.setSpacing(4)
        root.addWidget(body, 1)

        # ------------- toolbar row
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.quick = QLineEdit(self)
        self.quick.setPlaceholderText("Add task…  Enter = peer of highlighted task   "
                                      "Ctrl+Enter = subtask   (Ctrl+N to jump here)")
        self.quick.returnPressed.connect(lambda: self.quick_add(False))
        QShortcut(QKeySequence("Ctrl+Return"), self.quick,
                  activated=lambda: self.quick_add(True)).setContext(Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self.quick,
                  activated=lambda: self.quick_add(True)).setContext(Qt.ShortcutContext.WidgetShortcut)
        bar.addWidget(self.quick, 1)      # takes all the spare width

        def btn(text, tip, slot):
            b = QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.setAutoRaise(False)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        # Peer / Sub / New / Details / Delete buttons removed: use Enter, Ctrl+Enter,
        # Ctrl+Shift+N, Enter or double-click, and Del instead.
        btn("Manual order", "Clear column sorting and show your own order", self.set_manual_order)
        btn("Expand", "Expand all", lambda: self.expand_all(True))
        btn("Collapse", "Collapse all", lambda: self.expand_all(False))
        bar.addSpacing(8)
        self.filter = QLineEdit(self)
        self.filter.setPlaceholderText("Filter…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _: self._filter_timer.start())
        self._filter_timer = QTimer(self, singleShot=True, interval=200)
        self._filter_timer.timeout.connect(self.refresh)
        self.filter.setFixedWidth(220)
        bar.addWidget(self.filter)
        sb = QPushButton("⚙ Settings", self)
        sb.setAutoDefault(False)
        sb.clicked.connect(self.open_settings)
        bar.addWidget(sb)
        bl.addLayout(bar)
        # Says where the next new task will go (the task marked with ▶ in the list).
        self.add_target_label = QLabel(self)
        self.add_target_label.setObjectName("AddTarget")
        bl.addWidget(self.add_target_label)

        # ------------- tabs with trees
        # Active and Done, then custom tabs (e.g. "2026"). Each task is in exactly one tab.
        self.tabs = QTabWidget(self)
        self.tab_bar = TaskTabBar(self.tabs)
        self.tabs.setTabBar(self.tab_bar)
        self.tabs.setDocumentMode(True)
        self.tab_bar.tasksDropped.connect(self.on_tab_drop)
        self.tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tab_bar.customContextMenuRequested.connect(self.show_tab_menu)
        self.delegate = TaskDelegate(self)
        self.trees: dict[str, TaskTree] = {}
        self.views: list[str] = [ACTIVE, DONE]
        self.active_tree = self._make_tree(ACTIVE)
        self.done_tree = self._make_tree(DONE)
        self.tabs.addTab(self.active_tree, "Active")
        self.tabs.addTab(self.done_tree, "Done")
        # Filters for the Active tab (click a column name): shown above the tabs while Active is open.
        self.filter_bar = FocusBar(self)
        self.filter_bar.editRequested.connect(self.edit_focus_filter)
        self.filter_bar.removeRequested.connect(lambda k: self.set_focus_filter(k, []))
        self.filter_bar.clearRequested.connect(self.clear_focus_filters)
        self._filter_counts = {}
        bl.addWidget(self.filter_bar)
        bl.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(lambda *_: self.update_add_marker())
        self.tabs.currentChanged.connect(lambda *_: self.update_filter_bar())
        self._sync_timer = QTimer(self, interval=15000)
        self._sync_timer.timeout.connect(self.update_sync_status)
        self._sync_timer.start()

        self.statusBar().showMessage(
            "Double-click Task / Enter: details · F2: edit cell (incl. Task name) · Double-click other cells: edit · Space: done/undone · "
            "Ctrl+→ / Ctrl+←: make subtask / peer · Ctrl+↑/↓: move · Del: delete · "
            "Drag onto a task to nest, or onto a tab's name to move it there · "
            "Right-click: set fields or move to a tab · Right-click a tab: new / rename / delete", 0)

        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.focus_quick)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, activated=self.new_with_details)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.filter.setFocus)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.open_settings)
        quit_act = QAction("Quit", self, shortcut=QKeySequence(QKeySequence.StandardKey.Quit),
                           triggered=self.close)
        self.addAction(quit_act)

        self.apply_settings()
        geo = self.db.get_setting("window_geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1280, 800)

    # ================================================================ settings
    def save_settings(self):
        self.db.set_setting("app_settings", self.settings)

    def apply_settings(self):
        s, c = self.settings, self.settings["colors"]
        self._marker_icon = None       # redrawn in the current link colour
        title = f"{s['app_name']} - version {APP_VERSION}"   # version always shown, whatever the name
        self.setWindowTitle(title)
        self.banner.setText(title)
        icon_px = int(s["banner_font_size"] * 1.9)
        self.banner_icon.setPixmap(banner_pixmap(icon_px, c["banner_fg"], self.devicePixelRatioF()))
        QApplication.setWindowIcon(app_icon())
        ui_font = QApplication.font()
        ui_font.setPointSize(s["ui_font_size"])
        QApplication.setFont(ui_font)
        list_font = QFont(s["font_family"], s["font_size"])
        sep = f"border-bottom: 1px solid {c['row_line']};" if s["row_lines"] else ""
        pad = s["row_padding"]

        def blend(a, b, k):      # colour k of the way from a to b
            a, b = QColor(a), QColor(b)
            return QColor(round(a.red() + (b.red() - a.red()) * k), round(a.green() + (b.green() - a.green()) * k),
                          round(a.blue() + (b.blue() - a.blue()) * k)).name()
        col_edge = blend(c["header_bg"], c["header_fg"], 0.55)     # the line where a column can be resized
        zone_line = blend(c["header_bg"], c["header_fg"], 0.3)     # sets off the sort area
        self.setStyleSheet(f"""
            QMainWindow, QDialog {{ background: {c['window_bg']}; }}
            QLabel, QCheckBox, QGroupBox {{ color: {c['window_fg']}; }}
            QWidget#BannerBar {{ background: {c['banner_bg']}; }}
            QLabel#BannerIcon {{ background: transparent; }}
            QLabel#Banner {{ background: transparent; color: {c['banner_fg']};
                font-size: {s['banner_font_size']}pt; font-weight: bold; }}
            QToolButton#SyncStatus {{ background: transparent; color: {c['banner_fg']}; border: none;
                font-weight: bold; padding: 2px 6px; }}
            QLabel#AddTarget {{ color: {c['window_fg']}; padding: 0px 2px; }}
            QTreeWidget, QListWidget, QTextEdit {{ background: {c['list_bg']}; color: {c['list_fg']};
                alternate-background-color: {c['alt_bg']};
                selection-background-color: {c['sel_bg']}; selection-color: {c['sel_fg']}; }}
            QTreeWidget::item {{ padding-top: {pad}px; padding-bottom: {pad}px; {sep} }}
            QTreeWidget::item:selected, QListWidget::item:selected {{
                background: {c['sel_bg']}; color: {c['sel_fg']}; }}
            QHeaderView::section {{ background: {c['header_bg']}; color: {c['header_fg']};
                padding: 2px {TaskHeader.ZONE + 6}px 2px 4px; border: none;
                border-right: 1px solid {col_edge}; border-bottom: 1px solid {c['row_line']}; }}
        """)
        self._list_font = list_font
        for tree in self.trees.values():
            self._style_tree(tree)
            h = tree.header()
            h.zone_line, h.arrow_color = QColor(zone_line), QColor(c["header_fg"])
        self.restore_column_widths()
        self.refresh()

    def _style_tree(self, tree):
        s = self.settings
        font = getattr(self, "_list_font", None) or QFont(s["font_family"], s["font_size"])
        tree.setFont(font)
        tree.header().setFont(font)
        tree.setIndentation(s["indentation"])
        tree.setAlternatingRowColors(s["alt_rows"])

    # ================================================================ tabs
    def _make_tree(self, view: str) -> TaskTree:
        tree = TaskTree(view == DONE, self)      # Done can't be rearranged
        tree.view = view
        self.trees[view] = tree
        tree.setItemDelegate(self.delegate)
        tree.itemChanged.connect(self.on_item_changed)
        tree.itemExpanded.connect(lambda it: self.on_expand(it, True))
        tree.itemCollapsed.connect(lambda it: self.on_expand(it, False))
        tree.itemDoubleClicked.connect(self.on_double_click)
        tree.header().sectionClicked.connect(self.on_header_clicked)
        tree.header().sectionResized.connect(
            lambda c, o, n, t=tree: self.on_section_resized(t, c, n))
        tree.moveRequested.connect(self.move_selected)
        tree.dropRequested.connect(self.on_drop)
        tree.deleteRequested.connect(self.delete_selected)
        tree.detailsRequested.connect(self.open_details)
        tree.bulkEditRequested.connect(self.bulk_edit)
        tree.toggleDoneRequested.connect(self.toggle_done_selected)
        tree.customContextMenuRequested.connect(
            lambda pos, t=tree: self.show_context_menu(t, pos))
        if view != DONE:
            tree.currentItemChanged.connect(lambda *_: self.update_add_marker())
            tree.itemSelectionChanged.connect(self.update_add_marker)
        return tree

    @staticmethod
    def view_label(view: str) -> str:
        return {ACTIVE: "Active", DONE: "Done"}.get(view, view)

    def current_view(self) -> str:
        return self.current_tree().view

    def sync_tabs(self):
        """Make the custom tabs match the database (after a change here or on the phone)."""
        names = self.db.custom_tabs()
        if names == self.views[2:]:
            return
        keep = self.current_view()
        old_widths = [self.active_tree.header().sectionSize(i) for i in range(len(COLUMNS))]
        self.tabs.blockSignals(True)
        while self.tabs.count() > 2:
            w = self.tabs.widget(2)
            self.tabs.removeTab(2)
            w.deleteLater()
        for v in [v for v in self.trees if v not in (ACTIVE, DONE)]:
            del self.trees[v]
            self._items_by_mode.pop(v, None)
        for name in names:
            tree = self._make_tree(name)
            self._style_tree(tree)
            self._syncing_widths = True
            for i, w in enumerate(old_widths):
                tree.header().resizeSection(i, w)
            self._syncing_widths = False
            self.tabs.addTab(tree, name)
        self.views = [ACTIVE, DONE] + names
        self.tabs.setCurrentIndex(self.views.index(keep) if keep in self.views else 0)
        self.tabs.blockSignals(False)

    def ask_tab_name(self, title: str, old: str | None = None) -> str | None:
        text = old or ""
        while True:
            text, ok = QInputDialog.getText(self, title, "Tab name (e.g. 2026, Someday):", text=text)
            if not ok:
                return None
            problem = self.db.check_tab_name(text, old)
            if problem is None:
                return text.strip()
            QMessageBox.warning(self, title, problem)

    def new_tab(self):
        name = self.ask_tab_name("New tab")
        if name:
            self.db.add_tab(name)
            self.refresh()
            self.tabs.setCurrentIndex(self.views.index(name))

    def move_to_tab(self, ids, view):
        ids = [i for i in ids if i in self._tasks]
        if not ids:
            return
        self.db.move_to_tab(ids, view)
        self.refresh(select_ids=ids, tree_for_select=self.trees.get(view))
        self.statusBar().showMessage(f"Moved {len(ids)} task(s) to {self.view_label(view)}", 5000)

    def move_to_new_tab(self, ids):
        name = self.ask_tab_name("Move to a new tab")
        if name:
            self.db.add_tab(name)
            self.move_to_tab(ids, name)

    def on_tab_drop(self, index, src_tree):
        if not (0 <= index < len(self.views)):
            return
        view = self.views[index]
        if view != src_tree.view:
            self.move_to_tab(src_tree.selected_ids(), view)

    def show_tab_menu(self, pos):
        i = self.tab_bar.tabAt(pos)
        menu = QMenu(self)
        menu.addAction("New tab…").triggered.connect(self.new_tab)
        if 2 <= i < len(self.views):
            name = self.views[i]
            customs = self.views[2:]
            k = customs.index(name)
            menu.addSeparator()
            menu.addAction(f"Rename '{name}'…").triggered.connect(lambda: self.rename_tab(name))
            if k > 0:
                menu.addAction("Move tab left").triggered.connect(lambda: self.shift_tab(name, -1))
            if k < len(customs) - 1:
                menu.addAction("Move tab right").triggered.connect(lambda: self.shift_tab(name, 1))
            menu.addSeparator()
            menu.addAction(f"Delete '{name}'…").triggered.connect(lambda: self.delete_tab(name))
        menu.exec(self.tab_bar.mapToGlobal(pos))

    def rename_tab(self, old):
        new = self.ask_tab_name("Rename tab", old)
        if new and new != old:
            self.db.rename_tab(old, new)
            self.refresh()
            self.tabs.setCurrentIndex(self.views.index(new))

    def shift_tab(self, name, step):
        names = self.views[2:]
        k = names.index(name)
        names[k], names[k + step] = names[k + step], names[k]
        self.db.reorder_tabs(names)
        self.refresh()

    def delete_tab(self, name):
        n = sum(1 for t in self._tasks.values() if t.get("tab") == name)
        msg = f"Delete the tab '{name}'?"
        if n:
            msg += f"\n\nIts {n} task(s) go back to Active (or Done, if they're done). Nothing is deleted."
        if QMessageBox.question(self, "Delete tab", msg) == QMessageBox.StandardButton.Yes:
            self.db.delete_tab(name)
            self.refresh()
            self.statusBar().showMessage(f"Deleted the tab '{name}'", 5000)

    def restore_column_widths(self):
        widths = self.settings.get("column_widths") or [w for _, _, w in COLUMNS]
        self._syncing_widths = True
        for tree in self.trees.values():
            for i, w in enumerate(widths[:len(COLUMNS)]):
                tree.header().resizeSection(i, int(w))
        self._syncing_widths = False

    def reset_column_widths(self):
        self.settings["column_widths"] = None
        self.save_settings()
        self.restore_column_widths()

    def on_section_resized(self, tree, col, new):
        if self._syncing_widths:
            return
        self._syncing_widths = True
        for other in self.trees.values():
            if other is not tree:
                other.header().resizeSection(col, new)
        self._syncing_widths = False
        self._width_timer.start()

    def _save_widths(self):
        hdr = self.current_tree().header()
        self.settings["column_widths"] = [hdr.sectionSize(i) for i in range(len(COLUMNS))]
        self.settings["column_keys"] = [k for k, _, _ in COLUMNS]
        self.save_settings()

    def open_settings(self):
        SettingsDialog(self).exec()

    # ================================================================ loading
    def current_tree(self) -> TaskTree:
        w = self.tabs.currentWidget()
        return w or self.active_tree

    def _eff(self, t: dict) -> dict:
        """The task as shown: a blank NextDue / Deadline filled in from its subtasks (see Settings)."""
        r = getattr(self, "_rolled", {}).get(t["id"])
        if not r:
            return t
        t = dict(t)
        for key, (d, tm) in r.items():
            t[key], t[TIME_KEYS[key]] = d, tm
        t["_rolled"] = set(r)
        return t

    def _sort_key_fn(self):
        col = self.settings.get("sort_col", -1)
        if col is None or col < 0:
            return None
        key = COLUMNS[col][0]

        def keyf(t):
            if key == "info":
                v = notes_count(t["notes_plain"]) + t["n_urls"] + t["n_att"]
                return v if v else None
            v = t.get(key)
            if v is None or v == "":
                return None
            if key == "priority":
                return float(v)
            if key in TIME_KEYS:   # date, then time (no time sorts first within the day)
                return f"{v} {t.get(TIME_KEYS[key]) or ''}"
            return str(v).casefold()
        return keyf

    def _ordered(self, ids, done_roots=False):
        keyf = self._sort_key_fn()
        tasks = self._tasks
        if keyf is None:
            if done_roots:   # most recently completed first
                return sorted(ids, key=lambda i: tasks[i]["completed_at"] or "", reverse=True)
            return ids
        eff = self._eff
        have = [i for i in ids if keyf(eff(tasks[i])) is not None]
        empty = [i for i in ids if keyf(eff(tasks[i])) is None]
        have.sort(key=lambda i: keyf(eff(tasks[i])), reverse=bool(self.settings.get("sort_desc")))
        return have + empty

    def refresh(self, select_ids=None, tree_for_select=None):
        self.sync_tabs()
        rows = self.db.fetch_all()
        self._tasks = {r["id"]: r for r in rows}
        # "Waits for" links (deps.py): blocked tasks are greyed with a lock and can be filtered on.
        self._waits = self.db.all_waits()
        self._blocked = deps.blocked_by(self._tasks, self._waits)
        self._blocks = deps.blocks(self._waits)
        for tid, t in self._tasks.items():
            t["blocked"] = tid in self._blocked
        children: dict = {}
        for r in rows:   # rows are already ordered by parent, position
            children.setdefault(r["parent_id"], []).append(r["id"])
        self._children = children
        # Position of every task in the whole tree, for ordering a tab's top-level tasks
        # (in Active and custom tabs these can come from different parents).
        order: dict = {}

        def walk(pid):
            for c in children.get(pid, []):
                order[c] = len(order)
                walk(c)
        walk(None)
        self._tree_order = order
        self._rolled = rolled_up_dates(self._tasks, children, {
            k: self.settings.get(f"rollup_{k}", ROLLUP_DEFAULTS[k]) for k in ROLLUP_DEFAULTS})
        needle = self.filter.text().strip().casefold()
        counts = dict.fromkeys(self.views, 0)
        left_out = self._left_out_of_count()
        for t in rows:
            v = self.view_of(t)
            if v in counts and not (v == ACTIVE and t["id"] in left_out):
                counts[v] += 1
        for i, view in enumerate(self.views):
            tree = self.trees[view]
            sel = select_ids if (select_ids is not None and
                                 (tree_for_select is None or tree_for_select is tree)) else None
            self._populate(tree, view, needle, sel)
            self.tabs.setTabText(i, f"{self.view_label(view)} ({counts[view]})")
            if view == ACTIVE:
                n_out = sum(1 for t in rows if t["id"] in left_out and self.view_of(t) == ACTIVE)
                self.tabs.setTabToolTip(i, f"{counts[view]} tasks counted; {n_out} left out "
                                           "(Settings \u2192 Active count)" if n_out else "")
        hdr_col = self.settings.get("sort_col", -1)
        for tree in self.trees.values():
            h = tree.header()
            h.setSortIndicatorShown(False)        # TaskHeader draws its own arrow in the sort area
            h.set_sort(hdr_col if hdr_col is not None and hdr_col >= 0 else None,
                       self.settings.get("sort_desc"))
        self.update_filter_bar()
        self._marker_id = None         # items were rebuilt
        self.update_add_marker()
        if self.session_token is not None:
            self.update_sync_status()

    # ================================================================ Active-tab filters
    def _text_match(self, t: dict, needle: str) -> bool:
        hay = " ".join(str(t.get(k) or "") for k, _, _ in COLUMNS if k != "info")
        hay += " " + " ".join(t.get(k) or "" for k in TIME_KEYS.values())
        return needle in (hay + " " + (t["notes_plain"] or "")).casefold()

    def _focus_filters(self) -> list:
        return [f for f in (self.settings.get("focus_filters") or [])
                if isinstance(f, dict) and f.get("key") in fz.FILTER_KEYS and f.get("values")]

    def _left_out_of_count(self) -> set:
        """Ids of tasks not counted in the Active tab's total (Settings → Active count)."""
        excl = self.settings.get("count_exclude") or {}
        excl = {k: {v.casefold() for v in (excl.get(k) or [])} for k in ("category", "verb", "status")}
        if not any(excl.values()):
            return set()
        tasks = self._tasks

        def own(t):
            return any((t.get(k) or "").casefold() in vals for k, vals in excl.items() if vals)
        out = {tid for tid, t in tasks.items() if own(t)}
        if self.settings.get("count_exclude_subtasks", True):
            for tid, t in tasks.items():
                p, seen = t["parent_id"], 0
                while p in tasks and seen < 100:
                    if p in out and own(tasks[p]):
                        out.add(tid)
                        break
                    p, seen = tasks[p]["parent_id"], seen + 1
        return out

    def _task_name(self, tid) -> str:
        t = self._tasks.get(tid)
        return f"\u201c{t['task']}\u201d" if t else "(deleted)"

    def _label_headers(self, tree, filters):
        """Filtered columns show their number, in the order the filters were added."""
        pos = {f["key"]: n for n, f in enumerate(filters, 1)}
        for col, (key, title, _) in enumerate(COLUMNS):
            tree.headerItem().setText(col, f"{title} {fz.number(pos[key])}" if key in pos else title)
            tip = ("Click the name to filter by this column; click the arrow area at its right end to sort"
                   if key in fz.FILTER_KEYS else "Click to sort by this column")
            tree.headerItem().setToolTip(col, tip)

    def update_filter_bar(self):
        """The filter bar is shown for Active, with its count."""
        view = self.current_view() if hasattr(self, "tabs") else None
        bar = getattr(self, "filter_bar", None)
        if bar is None:
            return
        if view != ACTIVE or view not in self._filter_counts:
            bar.hide()
            return
        shown, total, what = self._filter_counts[view]
        bar.show_filters(self._focus_filters(), {k: h for k, h, _ in COLUMNS}, shown, total, what)
        bar.show()

    def edit_focus_filter(self, key: str):
        filters = self._focus_filters()
        today = date.today()
        pool = [t for t in fz.candidates(self._tasks, self.view_of) if self.view_of(t) == ACTIVE]
        opts = fz.choices(key, pool, filters, today)
        n = next((i for i, f in enumerate(filters, 1) if f["key"] == key), None)
        chosen = next((f["values"] for f in filters if f["key"] == key), [])
        title = {k: h for k, h, _ in COLUMNS}[key]
        dlg = FocusFilterDialog(self, title, opts, chosen, n)
        if dlg.exec():
            self.set_focus_filter(key, dlg.values())
        elif dlg.sort_request:
            self.settings["sort_col"] = COL_INDEX[key]
            self.settings["sort_desc"] = dlg.sort_request == "desc"
            self.save_settings()
            self.refresh()

    def set_focus_filter(self, key: str, values: list):
        self.settings["focus_filters"] = fz.set_filter(self._focus_filters(), key, values)
        self.save_settings()
        self.refresh()

    def clear_focus_filters(self):
        self.settings["focus_filters"] = []
        self.save_settings()
        self.refresh()

    @staticmethod
    def view_of(t: dict) -> str:
        """The tab a task is in."""
        return t.get("tab") or (DONE if t["done"] else ACTIVE)

    def _populate(self, tree: TaskTree, view: str, needle: str, select_ids):
        tasks, children = self._tasks, self._children
        # save view state
        if select_ids is None:
            select_ids = [it.data(0, ID_ROLE) for it in tree.selectedItems()]
            cur = tree.currentItem()
            current_id = cur.data(0, ID_ROLE) if cur else None
        else:
            current_id = select_ids[0] if select_ids else None
        scroll = tree.verticalScrollBar().value()

        view_of = self.view_of

        def kids(tid):
            return [c for c in children.get(tid, []) if view_of(tasks[c]) == view]

        # Top level of this tab: its tasks whose parent is in another tab (or that have none).
        roots = [t["id"] for t in tasks.values()
                 if view_of(t) == view and
                 (t["parent_id"] not in tasks or view_of(tasks[t["parent_id"]]) != view)]
        if view != DONE:      # manual order: where they sit in the whole tree
            order = self._tree_order
            roots.sort(key=lambda i: order.get(i, 10 ** 9))
        done = view == DONE

        # Active takes the column filters: matching tasks stay in their tree, and the
        # parents above them are shown greyed, for context.
        filters = self._focus_filters() if view == ACTIVE else []
        today = date.today()
        filtering = bool(needle or filters)
        keep: dict[int, bool] = {}
        context: set = set()          # shown only because a subtask matches
        n_match = 0
        if filtering:
            def matches(t):
                if needle and not self._text_match(t, needle):
                    return False
                return not filters or (not t["done"] and fz.matches(t, filters, today))

            def visit(tid):
                nonlocal n_match
                own = matches(tasks[tid])
                ok = own
                for c in kids(tid):
                    ok = visit(c) or ok
                keep[tid] = ok
                if own:
                    n_match += 1
                elif ok and filters:
                    context.add(tid)
                return ok
            for r in roots:
                visit(r)
        if view == ACTIVE:
            self._label_headers(tree, filters)
            n_open = sum(1 for t in tasks.values() if view_of(t) == ACTIVE and not t["done"])
            extra = f", {len(context)} greyed parent(s) for context" if context else ""
            self._filter_counts[ACTIVE] = (n_match if filters else n_open, n_open, "open tasks" + extra)

        self._loading = True
        tree.setUpdatesEnabled(False)
        tree.clear()
        id_to_item = {}
        expand_list = []

        def build(parent_item, ids, is_root):
            for tid in self._ordered(ids, done_roots=(done and is_root)):
                if filtering and not keep.get(tid):
                    continue
                t = tasks[tid]
                item = QTreeWidgetItem(parent_item if parent_item is not None else tree)
                self._fill_item(item, t, view)
                if tid in context:
                    grey = QBrush(QColor(self.settings["colors"]["done_fg"]))
                    for col in range(len(COLUMNS)):
                        item.setForeground(col, grey)
                    item.setToolTip(TASK_COL, f"{t['task']}\n(Shown for context: a subtask matches the filters)")
                depth = 0 if parent_item is None else (parent_item.data(CATEGORY_COL, DEPTH_ROLE) or 0) + 1
                item.setData(CATEGORY_COL, DEPTH_ROLE, depth)
                id_to_item[tid] = item
                sub = kids(tid)
                if sub:
                    expand_list.append((item, bool(t["expanded"]) or filtering))
                    build(item, sub, False)

        build(None, roots, True)
        for item, exp in expand_list:
            item.setExpanded(exp)
        # restore selection
        for tid in select_ids or []:
            it = id_to_item.get(tid)
            if it:
                it.setSelected(True)
        if current_id in id_to_item:
            tree.setCurrentItem(id_to_item[current_id], TASK_COL,
                                QItemSelectionModel.SelectionFlag.NoUpdate)
        tree.setUpdatesEnabled(True)
        tree.verticalScrollBar().setValue(scroll)
        if current_id in id_to_item:
            tree.scrollToItem(id_to_item[current_id])
        self._items_by_mode[view] = id_to_item
        self._loading = False

    def _fill_item(self, item: QTreeWidgetItem, t: dict, view: str):
        s, c = self.settings, self.settings["colors"]
        done = bool(t["done"])
        fmt = s["date_format"]
        te = self._eff(t)                              # with dates rolled up from subtasks
        rolled = te.get("_rolled", set())
        item.setData(0, ID_ROLE, t["id"])
        for col, (key, _, _) in enumerate(COLUMNS):
            if key == "info":
                parts, tips = [], []
                n_notes, n_urls, n_att = notes_count(t["notes_plain"]), t["n_urls"], t["n_att"]
                if n_notes:
                    parts.append(f"{ICON_NOTES}{n_notes}")
                    tips.append(f"{n_notes} line(s) of notes")
                if n_urls:
                    parts.append(f"{ICON_LINKS}{n_urls}")
                    tips.append(f"{n_urls} link(s)")
                if n_att:
                    parts.append(f"{ICON_ATTACH}{n_att}")
                    tips.append(f"{n_att} attachment(s)")
                waiting = self._blocked.get(t["id"]) if not done else None
                if waiting:
                    parts.insert(0, ICON_BLOCKED)
                    tips.insert(0, "Waits for: " + ", ".join(self._task_name(w) for w in waiting))
                waiters = [w for w in self._blocks.get(t["id"], []) if w in self._tasks]
                if waiters:
                    tips.append(f"Blocks {len(waiters)} task(s): " + ", ".join(self._task_name(w) for w in waiters))
                item.setText(col, "  ".join(parts))
                item.setToolTip(col, "\n".join(tips + ["Double-click to open details"]))
                continue
            raw = t.get(key)
            item.setData(col, RAW_ROLE, raw)          # the task's own value: what editing starts from
            shown = te.get(key)
            text = format_value(key, shown, fmt)
            if key in TIME_KEYS and shown and te.get(TIME_KEYS[key]):
                text += " " + te[TIME_KEYS[key]]
            item.setText(col, text)
            if key == "followup" and t.get("recur"):
                item.setText(col, ("\u21bb " + text).rstrip())
                last = (t.get("last_done") or "").replace("T", " ")[:16]
                item.setToolTip(col, f"Repeats: {recur.describe(t['recur'])}" +
                                (f"\nLast done {last}" if last else ""))
            if key in rolled:
                f = item.font(col)
                f.setItalic(True)
                item.setFont(col, f)
                item.setForeground(col, QBrush(QColor(c["done_fg"])))
                which = "Earliest" if self.settings.get(f"rollup_{key}") == "earliest" else "Latest"
                label = "NextDue" if key == "followup" else "Deadline"
                item.setToolTip(col, f"{which} {label} of its subtasks (this task has none of its own; "
                                     f"change it in Settings)")
        item.setTextAlignment(COL_INDEX["priority"],
                              Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        item.setToolTip(TASK_COL, t["task"])
        flags = (Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                 | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsUserCheckable
                 | Qt.ItemFlag.ItemIsDragEnabled)        # any task can be dragged onto a tab
        if view != DONE:
            flags |= Qt.ItemFlag.ItemIsDropEnabled
        item.setFlags(flags)
        item.setCheckState(TASK_COL, Qt.CheckState.Checked if done else Qt.CheckState.Unchecked)
        item.setData(TASK_COL, CHECK_ROLE, bool(done))

        if done:
            brush = QBrush(QColor(c["done_fg"]))
            for col in range(len(COLUMNS)):
                item.setForeground(col, brush)
            if s["strike_done"]:
                f = item.font(TASK_COL)
                f.setStrikeOut(True)
                item.setFont(TASK_COL, f)
            if t.get("completed_at"):
                item.setToolTip(TASK_COL, f"{t['task']}\nCompleted {t['completed_at'].replace('T', ' ')}")
            if view == DONE and t["parent_id"] is not None and t["parent_id"] in self._tasks and \
                    not self._tasks[t["parent_id"]]["done"]:
                item.setToolTip(TASK_COL, item.toolTip(TASK_COL) +
                                f"\nSubtask of (active): {self._tasks[t['parent_id']]['task']}")
        else:
            today = QDate.currentDate().toString("yyyy-MM-dd")
            now_hm = QTime.currentTime().toString("HH:mm")
            if deadline_overdue(te, today, now_hm):
                item.setForeground(COL_INDEX["complete_by"], QBrush(QColor(c["overdue_fg"])))
                item.setForeground(TASK_COL, QBrush(QColor(c["overdue_fg"])))
            if nextdue_reached(te, today, now_hm):
                item.setForeground(COL_INDEX["followup"], QBrush(QColor(c["followup_fg"])))
            if t["id"] in self._blocked:      # waits for other tasks: greyed in place, never hidden
                grey = QBrush(QColor(c["done_fg"]))
                late = deadline_overdue(te, today, now_hm)
                for col in range(len(COLUMNS)):
                    if not (late and col == COL_INDEX["complete_by"]):     # an overdue Deadline stays red
                        item.setForeground(col, grey)

    # ================================================================ events
    def on_item_changed(self, item: QTreeWidgetItem, col: int):
        if self._loading:
            return
        tid = item.data(0, ID_ROLE)
        if tid is None:
            return
        key = COLUMNS[col][0]
        if col == TASK_COL:
            checked = item.checkState(TASK_COL) == Qt.CheckState.Checked
            if checked != bool(item.data(TASK_COL, CHECK_ROLE)):
                QTimer.singleShot(0, lambda: self.set_done([tid], checked))
                return
            text = item.text(TASK_COL).strip()
            if text and text != self._tasks.get(tid, {}).get("task"):
                self.db.update_task(tid, task=text)
                self._tasks[tid]["task"] = text
                self._schedule_refresh()
            return
        if key == "info":
            return
        raw = item.data(col, RAW_ROLE)
        if self._tasks.get(tid, {}).get(key) == raw:
            return
        extra = {TIME_KEYS[key]: ""} if key in TIME_KEYS and not raw else {}
        self.db.update_task(tid, **{key: raw}, **extra)
        self._tasks[tid][key] = raw
        self._tasks[tid].update(extra)
        self._schedule_refresh()

    def _schedule_refresh(self):
        if not hasattr(self, "_refresh_timer"):
            self._refresh_timer = QTimer(self, singleShot=True, interval=0)
            self._refresh_timer.timeout.connect(self._deferred_refresh)
        self._refresh_timer.start()

    def _deferred_refresh(self):
        for tree in self.trees.values():
            if tree.state() == tree.State.EditingState:
                self._refresh_timer.start(300)
                return
        self.refresh()

    def on_expand(self, item, expanded):
        if self._loading:
            return
        tid = item.data(0, ID_ROLE)
        self.db.set_expanded([tid], expanded)
        if tid in self._tasks:
            self._tasks[tid]["expanded"] = int(expanded)

    def on_double_click(self, item, col):
        if col in (INFO_COL, TASK_COL):
            self.open_details(item.data(0, ID_ROLE))

    def on_header_clicked(self, col):
        hdr = self.current_tree().header()
        in_zone = getattr(hdr, "last_click_in_zone", False)
        if (self.current_view() == ACTIVE and COLUMNS[col][0] in fz.FILTER_KEYS
                and not in_zone):
            self.edit_focus_filter(COLUMNS[col][0])       # the column name opens its filter
            return
        # Sorting: ascending, then descending, then back to your own order.
        if self.settings.get("sort_col") == col:
            if self.settings.get("sort_desc"):
                self.settings["sort_col"] = -1
                self.settings["sort_desc"] = False
            else:
                self.settings["sort_desc"] = True
        else:
            self.settings["sort_col"] = col
            self.settings["sort_desc"] = False
        self.save_settings()
        self.refresh()

    def set_manual_order(self):
        self.settings["sort_col"] = -1
        self.settings["sort_desc"] = False
        self.save_settings()
        self.refresh()

    def _is_sorted(self):
        c = self.settings.get("sort_col", -1)
        return c is not None and c >= 0

    def expand_all(self, flag):
        tree = self.current_tree()
        ids = [it.data(0, ID_ROLE) for it in tree.all_items() if it.childCount()]
        self.db.set_expanded(ids, flag)
        self.refresh()

    # ================================================================ actions
    def focus_quick(self):
        self.quick.setFocus()
        self.quick.selectAll()

    def _highlighted(self):
        """The highlighted task in the Active tab or a custom tab (or None)."""
        tree = self.current_tree()
        if tree.view == DONE:
            return None
        it = tree.currentItem()
        if it is None or not it.isSelected():
            sel = tree.selectedItems()
            it = sel[-1] if sel else None
        return it.data(0, ID_ROLE) if it else None

    def _placement(self, as_child):
        cur = self._highlighted()
        if cur is None:
            return None, None, {}
        t = self._tasks.get(cur) or self.db.get_task(cur)
        inherit = {"context": t.get("context", "")}
        if as_child:
            self.db.set_expanded([cur], True)
            return cur, None, inherit
        return t["parent_id"], cur, inherit

    def quick_add(self, as_child=False):
        text = self.quick.text().strip()
        if not text:
            self.quick.setFocus()
            return
        parent, after, inherit = self._placement(as_child)
        view = self._add_view()
        fields = {"task": text, "category": self.settings["default_category"], **inherit,
                  "tab": "" if view == ACTIVE else view}
        new_id = self.db.add_task(fields, parent, after)
        self.quick.clear()
        self.refresh(select_ids=[new_id], tree_for_select=self.trees[view])
        self.quick.setFocus()

    def _add_view(self) -> str:
        """Where new tasks go: the current tab, or Active when Done is showing."""
        view = self.current_view()
        if view == DONE:
            view = ACTIVE
            self.tabs.setCurrentIndex(0)
        return view

    def new_with_details(self):
        parent, after, inherit = self._placement(False)
        view = self._add_view()
        dlg = DetailDialog(self, None, parent, after,
                           defaults={"category": self.settings["default_category"], **inherit})
        if dlg.exec():
            if view != ACTIVE:
                self.db.update_task(dlg.task_id, tab=view)
            self.refresh(select_ids=[dlg.task_id], tree_for_select=self.trees[view])

    def open_details(self, tid=None):
        if not isinstance(tid, int):
            it = self.current_tree().currentItem()
            if not it:
                return
            tid = it.data(0, ID_ROLE)
        if DetailDialog(self, tid).exec():
            self.refresh()

    def delete_selected(self):
        tree = self.current_tree()
        ids = tree.selected_ids()
        if not ids:
            return
        total = len(ids) + sum(len(self.db.descendants(i)) for i in ids)
        names = ", ".join(f"'{self._tasks[i]['task']}'" for i in ids[:3]) + ("…" if len(ids) > 3 else "")
        msg = f"Delete {names}"
        if total > len(ids):
            msg += f"\nincluding {total - len(ids)} subtask(s)"
        msg += "?\nThis cannot be undone."
        if QMessageBox.question(self, "Delete tasks", msg) == QMessageBox.StandardButton.Yes:
            self.db.delete_tasks(ids)
            self.refresh(select_ids=[])

    def set_done(self, ids, done):
        if done:      # a repeating task moves its NextDue on instead of becoming done
            moved = {}
            for tid in ids:
                t = self._tasks.get(tid)
                if t and not t["done"] and t.get("recur"):
                    new = self.db.repeat_task(tid)
                    if new:
                        moved[tid] = new
            ids = [i for i in ids if i not in moved]
            if moved and not ids:
                self.refresh(select_ids=list(moved), tree_for_select=self.current_tree())
                self._say_moved_on(moved)
                return
        for tid in ids:
            self.db.set_done(tid, done)
        view = self.current_view()
        if view in (ACTIVE, DONE):
            self.refresh(select_ids=[] if done else ids,
                         tree_for_select=self.active_tree if not done else None)
            what = "Done" if done else "Active"
            self.statusBar().showMessage(f"Moved {len(ids)} task(s) to {what}", 4000)
        else:      # a custom tab keeps its tasks, done or not
            self.refresh(select_ids=ids, tree_for_select=self.current_tree())
            what = "done" if done else "not done"
            self.statusBar().showMessage(f"Marked {len(ids)} task(s) {what}", 4000)

    def _say_moved_on(self, moved: dict, skipped: bool = False):
        fmt = self.settings["date_format"]
        if len(moved) == 1:
            (tid, iso), = moved.items()
            name = self._tasks.get(tid, {}).get("task", "")
            what = "Skipped" if skipped else "Done"
            self.statusBar().showMessage(
                f"{what}: {name} \u21bb next {QDate.fromString(iso, 'yyyy-MM-dd').toString(fmt)}", 8000)
        else:
            self.statusBar().showMessage(f"{len(moved)} repeating task(s) moved to their next date", 8000)

    def set_repeat(self, tree, ids, rule):
        for tid in ids:
            fields = {"recur": rule}
            if rule and not self._tasks[tid].get("followup"):
                fields["followup"] = first_date_for(rule, "")
            self.db.update_task(tid, **fields)
        self.refresh(select_ids=ids, tree_for_select=tree)
        self.statusBar().showMessage(
            f"{len(ids)} task(s): {recur.describe(rule) if rule else 'no longer repeat'}", 6000)

    def _ask_repeat(self, tree, ids):
        t = self._tasks[ids[0]]
        base = date.fromisoformat(t["followup"]) if t.get("followup") else date.today()
        dlg = RepeatDialog(self, t.get("recur", ""), base)
        if dlg.exec():
            self.set_repeat(tree, ids, dlg.rule())

    def skip_repeat(self, tree, ids):
        moved = {}
        for tid in ids:
            new = self.db.repeat_task(tid, skip=True)
            if new:
                moved[tid] = new
        self.refresh(select_ids=ids, tree_for_select=tree)
        if moved:
            self._say_moved_on(moved, skipped=True)

    def toggle_done_selected(self):
        tree = self.current_tree()
        ids = tree.selected_ids()
        if not ids:
            return
        if tree.view in (ACTIVE, DONE):
            self.set_done(ids, not tree.done_mode)
        else:
            self.set_done(ids, not all(self._tasks[i]["done"] for i in ids if i in self._tasks))

    def move_selected(self, direction):
        tree = self.current_tree()
        if tree.view == DONE:
            return
        if direction in ("up", "down") and self._is_sorted():
            self.set_manual_order()
            self.statusBar().showMessage("Switched to manual order", 3000)
        items = tree.selected_top_items()
        if not items:
            return
        ids_all = [it.data(0, ID_ROLE) for it in items]
        groups: dict = {}
        for it in items:
            groups.setdefault(it.parent().data(0, ID_ROLE) if it.parent() else None, []).append(it)
        moved = False
        for group in groups.values():
            parent_item = group[0].parent()
            parent_id = parent_item.data(0, ID_ROLE) if parent_item else None
            count = parent_item.childCount() if parent_item else tree.topLevelItemCount()
            sib = (lambda i: parent_item.child(i)) if parent_item else tree.topLevelItem
            index = (lambda it: parent_item.indexOfChild(it)) if parent_item else tree.indexOfTopLevelItem
            ids = [it.data(0, ID_ROLE) for it in group]
            first, last = index(group[0]), index(group[-1])
            if direction == "up":
                if first <= 0:
                    continue
                anchor = sib(first - 1).data(0, ID_ROLE)
                moved |= self.db.move_tasks(ids, parent_id, anchor, "before")
            elif direction == "down":
                if last >= count - 1:
                    continue
                anchor = sib(last + 1).data(0, ID_ROLE)
                moved |= self.db.move_tasks(ids, parent_id, anchor, "after")
            elif direction == "right":   # become subtasks of the task above
                if first <= 0:
                    continue
                new_parent = sib(first - 1).data(0, ID_ROLE)
                self.db.set_expanded([new_parent], True)
                moved |= self.db.move_tasks(ids, new_parent, None, "end")
            elif direction == "left":    # become peers of their parent
                if parent_item is None:
                    continue
                grand = self._tasks[parent_id]["parent_id"]
                moved |= self.db.move_tasks(ids, grand, parent_id, "after")
        if moved:
            self.refresh(select_ids=ids_all, tree_for_select=tree)

    def on_drop(self, ids, target_id, mode):
        if not ids:
            return
        if mode in ("before", "after") and self._is_sorted():
            self.settings["sort_col"] = -1
            self.save_settings()
            self.statusBar().showMessage("Switched to manual order", 3000)
        if mode == "into":
            ok = self.db.move_tasks(ids, target_id, None, "end")
            if ok:
                self.db.set_expanded([target_id], True)
        elif mode in ("before", "after"):
            parent = self._tasks[target_id]["parent_id"]
            ok = self.db.move_tasks(ids, parent, target_id, mode)
        else:
            ok = self.db.move_tasks(ids, None, None, "end")
        if not ok:
            self.statusBar().showMessage("A task can't be moved into itself or its own subtasks.", 5000)
        self.refresh(select_ids=ids, tree_for_select=self.current_tree())

    # ================================================================ right-click menu
    def show_context_menu(self, tree: TaskTree, pos):
        item = tree.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():   # right-click outside the selection: act on that task alone
            tree.setCurrentItem(item)
        ids = [it.data(0, ID_ROLE) for it in tree.selectedItems()]
        ids = [i for i in ids if i in self._tasks]
        if not ids:
            return
        tasks = [self._tasks[i] for i in ids]

        def common(key):
            vals = {t.get(key) if t.get(key) not in (None, "") else None for t in tasks}
            return vals.pop() if len(vals) == 1 else object()   # object() never matches

        menu = QMenu(self)
        head = menu.addAction(f"{len(ids)} task(s) selected")
        head.setEnabled(False)
        menu.addSeparator()

        top_ids = [i for i in tree.selected_ids() if i in self._tasks]
        mt = menu.addMenu("Move to tab")
        for v in self.views:
            if v != tree.view:
                mt.addAction(self.view_label(v)).triggered.connect(
                    lambda _=False, v=v: self.move_to_tab(top_ids, v))
        mt.addSeparator()
        mt.addAction("New tab…").triggered.connect(lambda: self.move_to_new_tab(top_ids))
        menu.addSeparator()

        def lookup_menu(title, key, subtasks=False):
            sub = menu.addMenu(title)
            cur = common(key)
            for name in self.db.get_lookup(key):
                a = sub.addAction(name)
                a.setCheckable(True)
                a.setChecked(name == cur)
                a.triggered.connect(lambda _=False, v=name: self.bulk_set(tree, ids, key, v, subtasks))
            sub.addSeparator()
            sub.addAction("(Clear)").triggered.connect(
                lambda: self.bulk_set(tree, ids, key, "", subtasks))

        lookup_menu("Set Verb", "verb")
        lookup_menu("Set Category", "category")
        lookup_menu("Set Status", "status")
        lookup_menu("Move to Realm", "context", subtasks=True)

        pr = menu.addMenu("Set Priority")
        cur = common("priority")
        for v in (1, 2, 3, 4, 5, 10, 20, 50, 99):
            a = pr.addAction(f"{v:.2f}")
            a.setCheckable(True)
            a.setChecked(cur is not None and isinstance(cur, (int, float)) and float(cur) == v)
            a.triggered.connect(lambda _=False, v=v: self.bulk_set(tree, ids, "priority", float(v)))
        pr.addSeparator()
        pr.addAction("Other…").triggered.connect(lambda: self._ask_priority(tree, ids))
        pr.addAction("(Clear)").triggered.connect(lambda: self.bulk_set(tree, ids, "priority", None))

        def date_menu(title, key):
            sub = menu.addMenu(title)
            today = QDate.currentDate()
            days_to_monday = (8 - today.dayOfWeek()) % 7 or 7
            choices = [("Today", today), ("Tomorrow", today.addDays(1)),
                       ("In 2 days", today.addDays(2)), ("In 3 days", today.addDays(3)),
                       ("Next Monday", today.addDays(days_to_monday)),
                       ("In 1 week", today.addDays(7)), ("In 2 weeks", today.addDays(14)),
                       ("In 1 month", today.addMonths(1))]
            fmt = self.settings["date_format"]
            for label, d in choices:
                iso = d.toString("yyyy-MM-dd")
                sub.addAction(f"{label}\t{d.toString(fmt)}").triggered.connect(
                    lambda _=False, iso=iso: self.bulk_set(tree, ids, key, iso))
            sub.addSeparator()
            c = common(key)
            sub.addAction("Pick a date…").triggered.connect(
                lambda: self._ask_date(tree, ids, key, title, c if isinstance(c, str) else ""))
            sub.addAction("(Clear)").triggered.connect(lambda: self.bulk_set(tree, ids, key, ""))
            sub.addSeparator()
            sub.addAction("Set time…").triggered.connect(lambda: self._ask_time(tree, ids, key, title))
            sub.addAction("Clear time").triggered.connect(
                lambda: self.bulk_set(tree, ids, TIME_KEYS[key], ""))

        date_menu("Set NextDue", "followup")
        date_menu("Set Deadline", "complete_by")

        rp = menu.addMenu("Repeat")
        cur = common("recur")
        first = tasks[0].get("followup")
        base = date.fromisoformat(first) if first else date.today()
        for label, rule in recur.presets(base):
            a = rp.addAction(label)
            a.setCheckable(True)
            a.setChecked(isinstance(cur, str) and strip_from(cur) == rule)
            a.triggered.connect(lambda _=False, r=rule: self.set_repeat(tree, ids, r))
        rp.addAction("Custom…").triggered.connect(lambda: self._ask_repeat(tree, ids))
        rp.addSeparator()
        repeating = [i for i in ids if self._tasks[i].get("recur")]
        a = rp.addAction("Skip to the next date")
        a.setEnabled(bool(repeating))
        a.triggered.connect(lambda: self.skip_repeat(tree, repeating))
        a = rp.addAction("Stop repeating")
        a.setEnabled(bool(repeating))
        a.triggered.connect(lambda: self.set_repeat(tree, repeating, ""))

        menu.exec(tree.viewport().mapToGlobal(pos))

    def _ask_priority(self, tree, ids):
        cur = self._tasks[ids[0]].get("priority")
        v, ok = QInputDialog.getDouble(self, "Set Priority", "Priority (0.00–99.99):",
                                       float(cur) if cur not in (None, "") else 1.0, 0.0, 99.99, 2)
        if ok:
            self.bulk_set(tree, ids, "priority", round(v, 2))

    def _ask_time(self, tree, ids, key, title):
        tkey, name = TIME_KEYS[key], title.replace("Set ", "")
        cur = self._tasks[ids[0]].get(tkey) or ""
        while True:
            text, ok = QInputDialog.getText(self, f"{name} time", "Time (24-hour hh:mm, e.g. 14:30):", text=cur)
            if not ok:
                return
            v = normalize_time(text)
            if v is not None:
                break
            QMessageBox.warning(self, f"{name} time", f"'{text}' isn't a time. Use hh:mm, e.g. 09:00 or 17:30.")
            cur = text
        with_date = [i for i in ids if self._tasks[i].get(key)]
        if not with_date:
            QMessageBox.information(self, f"{name} time", f"Set a {name} date first: a time needs a date.")
            return
        self.bulk_set(tree, with_date, tkey, v)
        if len(with_date) < len(ids):
            self.statusBar().showMessage(
                f"{name} time set on {len(with_date)} task(s); {len(ids) - len(with_date)} "
                f"skipped because they have no {name} date", 6000)

    def _ask_date(self, tree, ids, key, title, start):
        iso = pick_date(self, title, start)
        if iso:
            self.bulk_set(tree, ids, key, iso)

    def bulk_edit(self):
        """Enter / F2 with several tasks selected: edit their shared fields at once."""
        tree = self.current_tree()
        ids = [i for i in (it.data(0, ID_ROLE) for it in tree.selectedItems()) if i in self._tasks]
        if len(ids) < 2:
            return self.open_details()
        dlg = BulkEditDialog(self, [self._tasks[i] for i in ids])
        if not dlg.exec():
            return
        changes = dlg.changes()
        added = self.db.add_waits(ids, dlg.wait_add) if dlg.wait_add else 0
        removed = self.db.remove_waits(ids, dlg.wait_remove) if dlg.wait_remove else 0
        links_msg = ", ".join(m for m in (f"added {added} link(s)" if added else "",
                                          f"removed {removed} link(s)" if removed else "") if m)
        if not changes:
            if links_msg:
                self.refresh(select_ids=ids, tree_for_select=tree)
                self.statusBar().showMessage(f"Waits for: {links_msg} on {len(ids)} task(s)", 5000)
            else:
                self.statusBar().showMessage("Nothing changed", 3000)
            return
        realm = changes.pop("context", None)
        targets = list(ids)
        if realm is not None:
            seen = set(ids)
            for tid in ids:
                for d in self.db.descendants(tid):
                    if d not in seen:
                        seen.add(d)
                        targets.append(d)
            for tid in targets:
                self.db.update_task(tid, context=realm)
        n = len(changes) + (realm is not None)
        times = {}
        for dkey, tkey in TIME_KEYS.items():
            tm = changes.pop(tkey, None)
            if changes.get(dkey) == "":
                changes[tkey] = ""              # clearing the date clears the time
            elif tm is not None:
                times[dkey] = (tkey, tm)
        if changes:
            for tid in ids:
                self.db.update_task(tid, **changes)
        for dkey, (tkey, tm) in times.items():  # a time only goes on tasks that have a date
            for tid in ids:
                if self.db.get_task(tid).get(dkey):
                    self.db.update_task(tid, **{tkey: tm})
        self.refresh(select_ids=ids, tree_for_select=tree)
        self.statusBar().showMessage(f"Updated {n} field(s) on {len(ids)} task(s)"
                                     + (f"; waits for: {links_msg}" if links_msg else ""), 5000)

    def bulk_set(self, tree, ids, key, value, with_subtasks=False):
        """Set one field on the given tasks (and, for Realm, all their subtasks)."""
        targets = list(ids)
        if with_subtasks:
            seen = set(targets)
            for tid in ids:
                for d in self.db.descendants(tid):
                    if d not in seen:
                        seen.add(d)
                        targets.append(d)
        extra = {TIME_KEYS[key]: ""} if key in TIME_KEYS and not value else {}
        for tid in targets:
            self.db.update_task(tid, **{key: value}, **extra)
        self.refresh(select_ids=ids, tree_for_select=tree)
        time_of = {v: k for k, v in TIME_KEYS.items()}
        header = (COLUMNS[COL_INDEX[time_of[key]]][1] + " time") if key in time_of else COLUMNS[COL_INDEX[key]][1]
        extra = f" (incl. {len(targets) - len(ids)} subtask(s))" if len(targets) > len(ids) else ""
        shown = format_value(key, value, self.settings["date_format"]) or "blank"
        self.statusBar().showMessage(f"{header} set to {shown} on {len(ids)} task(s){extra}", 5000)

    # ================================================================ close
    # ================================================================ new-task marker
    def update_add_marker(self):
        """Mark (▶) the task the next new task goes after, and say so under the toolbar."""
        if not hasattr(self, "add_target_label"):
            return
        if self._marker_icon is None:
            pm = QPixmap(14, 14)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.settings["colors"]["link_fg"]))
            p.drawPolygon(QPolygon([QPoint(3, 1), QPoint(13, 7), QPoint(3, 13)]))
            p.end()
            self._marker_icon = QIcon(pm)
        target = self._highlighted()
        view = self.current_view()
        items = self._items_by_mode.get(view, {}) if view != DONE else {}
        was = self._loading
        self._loading = True          # icon changes must not count as edits
        try:
            prev = getattr(self, "_marker_id", None)
            if prev is not None and prev != target:
                for m in self._items_by_mode.values():     # the marker may be on another tab
                    if prev in m:
                        try:
                            m[prev].setIcon(TASK_COL, QIcon())
                        except RuntimeError:
                            pass      # item already deleted by a refresh
            if target is not None and target in items:
                try:
                    items[target].setIcon(TASK_COL, self._marker_icon)
                except RuntimeError:
                    pass              # list is being rebuilt; refresh() sets the marker again
            self._marker_id = target
        finally:
            self._loading = was
        if target is not None and target in self._tasks:
            name = self._tasks[target]["task"]
            self.add_target_label.setText(
                f"\u25B6 New tasks go after \u201C{name}\u201D  \u00B7  Ctrl+Enter adds inside it  \u00B7  "
                "click empty space in the list to add at the end instead")
        elif view not in (ACTIVE, DONE):
            self.add_target_label.setText(f"New tasks go at the end of the “{view}” tab "
                                          "(select a task to add next to it)")
        else:
            self.add_target_label.setText("New tasks go at the end of the list (select a task to add next to it)")

    # ================================================================ sync status
    def _remember_session(self):
        st = self.db.get_setting("sync_state") or {}
        self.session_token = st.get("token")

    def update_sync_status(self):
        """Sync status at a glance, from the database file on disk and its OneDrive folder."""
        if not self.db_path or not hasattr(self, "sync_btn"):
            return
        disk = cloud.peek_state(self.db_path)
        copies = cloud.conflict_copies(self.db_path)
        in_cloud = cloud.is_in_cloud_folder(self.db_path)
        dev, tok = disk.get("device", ""), disk.get("token")
        if tok and self.session_token and tok != self.session_token and dev != cloud.DEVICE_NAME:
            state, text = "changed", f"\u26A0 Changed on {dev}"
            detail = (f"{dev} saved the task list on {cloud.pretty_time(disk.get('saved_at'))} while it was open "
                      "here. Reload to see those changes. Anything changed here since then may be lost.")
        elif disk.get("open") and dev and dev != cloud.DEVICE_NAME:
            state, text = "open", f"\u26A0 Open on {dev}"
            detail = f"{dev} opened the task list on {cloud.pretty_time(disk.get('opened_at'))} and hasn't closed it."
        elif copies:
            state, text = "conflict", "\u26A0 OneDrive conflict copy"
            detail = ("OneDrive kept extra copies because the list was changed in two places:\n"
                      + "\n".join(copies) + "\nOpen one via Settings \u2192 Data to bring tasks back.")
        elif in_cloud:
            state, text = "ok", "\u2601 OneDrive \u2713"
            detail = ("The task list is in your OneDrive folder, so OneDrive uploads every change automatically. "
                      "The phone app picks it up when you open it.")
            if disk.get("saved_at") and dev and dev != cloud.DEVICE_NAME:
                detail += f"\nLast saved by {dev} on {cloud.pretty_time(disk.get('saved_at'))}."
        else:
            state, text = "local", "\U0001F4BB Local only"
            detail = ("The task list is only on this computer. To use it on the phone too: "
                      "Settings \u2192 Data \u2192 Move my tasks to OneDrive.")
        self._sync_state, self._sync_detail = state, detail
        self.sync_btn.setText(text)
        self.sync_btn.setToolTip(detail + f"\n\n{self.db_path}")
        warn = state in ("changed", "open", "conflict")
        self.sync_btn.setProperty("warn", warn)
        self.sync_btn.setStyleSheet("QToolButton#SyncStatus { color: #ffd54f; }" if warn else "")

    def show_sync_details(self):
        self.update_sync_status()
        box = QMessageBox(self)
        box.setWindowTitle("Sync status")
        box.setText(self.sync_btn.text())
        box.setInformativeText(self._sync_detail + f"\n\nFile: {self.db_path}")
        reload_btn = None
        if self._sync_state == "changed":
            reload_btn = box.addButton("Reload now", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if reload_btn is not None and box.clickedButton() is reload_btn:
            self.reload_database()

    def reload_database(self):
        """Reopen the database file (e.g. after the phone saved a newer copy)."""
        try:
            self.db.close()
        except Exception:      # noqa: BLE001 - reopening is what matters
            pass
        self.db = Database(self.db_path)
        cloud.mark_open(self.db, self)
        self._remember_session()
        self.settings = merged_settings(self.db.get_setting("app_settings"))
        self.apply_settings()
        self.update_sync_status()
        self.statusBar().showMessage("Reloaded the task list from the file", 5000)
        self.check_version()

    def check_version(self):
        """Warn (once per run) if another device has opened the task list with newer features."""
        warning = version.check_database(self.db)
        if warning and warning != getattr(self, "_version_warned", None):
            self._version_warned = warning
            QMessageBox.warning(self, "Newer version elsewhere", warning)

    # ================================================================ database file
    def update_db_status(self, previous: str = ""):
        if not hasattr(self, "db_status"):
            self.db_status = QLabel(self)
            self.statusBar().addPermanentWidget(self.db_status)
        where = "OneDrive" if "onedrive" in self.db_path.lower() else (
            "cloud folder" if cloud.is_in_cloud_folder(self.db_path) else "this computer")
        self.db_status.setText(f"\U0001F4C1 {os.path.basename(self.db_path)} ({where})")
        tip = self.db_path
        if previous:
            tip += "\n" + previous
        self.db_status.setToolTip(tip)

    def switch_database(self, path: str, copy_current: bool) -> bool:
        """Use another database file, optionally copying the current tasks into it first."""
        path = os.path.abspath(path)
        if path == self.db_path:
            return True
        old = self.db_path
        self._save_widths()
        cloud.mark_closed(self.db)
        self.db.close()
        try:
            if copy_current:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                shutil.copy2(old, path)
            new_db = Database(path)
        except Exception as ex:   # noqa: BLE001 - show any failure to the user
            QMessageBox.critical(self, "Database", f"Couldn't use {path}:\n{ex}")
            self.db = Database(old)
            cloud.mark_open(self.db, self)
            return False
        previous = cloud.last_saved_text(new_db)
        if not cloud.mark_open(new_db, self):
            new_db.close()
            self.db = Database(old)
            cloud.mark_open(self.db, self)
            return False
        self.db, self.db_path = new_db, path
        self._remember_session()
        cfg = cloud.load_config()
        cfg["db_path"] = path
        cloud.save_config(cfg)
        self.settings = merged_settings(self.db.get_setting("app_settings"))
        self.apply_settings()
        self.update_db_status(previous)
        self.update_sync_status()
        self.statusBar().showMessage(f"Now using {path}", 6000)
        self.check_version()
        return True

    def closeEvent(self, e):
        self.save_and_mark_closed()
        super().closeEvent(e)

    def save_and_mark_closed(self):
        """Save the window layout and record that this desktop closed the list. Runs when the
        window closes, and also when Windows shuts down, restarts or signs out with it open."""
        if getattr(self, "_marked_closed", False):
            return
        try:
            self._save_widths()
            self.db.set_setting("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        except Exception:      # noqa: BLE001 - marking the list closed is what matters
            pass
        cloud.mark_closed(self.db)
        self._marked_closed = True

    def on_session_end(self, *_):
        """Windows is shutting down, restarting or signing out: mark the list closed now, as the
        window may not get a close event. If the shutdown is cancelled, mark it open again."""
        self.save_and_mark_closed()
        QTimer.singleShot(60_000, self._reopen_if_still_running)

    def _reopen_if_still_running(self):
        if getattr(self, "_marked_closed", False) and self.isVisible():
            cloud.mark_open(self.db, self, warn=False)
            self._remember_session()
            self._marked_closed = False


def main():
    ap = argparse.ArgumentParser(description="Task List")
    ap.add_argument("--db", default=None,
                    help="SQLite database file (default: the one chosen in Settings, else tasklist.db "
                         "next to main.py)")
    ap.add_argument("--new-instance", action="store_true",
                    help="start even if the app is already running (for testing with another --db)")
    args, qt_args = ap.parse_known_args()
    set_windows_app_id()
    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("Task List")
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())      # used by the main window and every dialog

    # Already running (or still starting)? Bring that window forward and leave quietly, before this
    # copy touches the database.
    instance = None
    if not args.new_instance:
        instance = single.SingleInstance()
        if not instance.primary:
            instance.ask_primary_to_show()
            sys.exit(0)
    splash = startup_splash()      # shows the click worked while the list loads

    cfg = cloud.load_config()
    db_path = os.path.abspath(args.db or cfg.get("db_path") or os.path.join(APP_DIR, "tasklist.db"))
    # A database kept in OneDrive may not be downloaded yet on this computer.
    while not os.path.exists(db_path) and not args.db and cfg.get("db_path"):
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Task List")
        box.setText(f"The task database wasn't found:\n{db_path}")
        box.setInformativeText("If it's in OneDrive, it may still be syncing: wait a moment and press Retry.")
        retry = box.addButton("Retry", QMessageBox.ButtonRole.AcceptRole)
        new = box.addButton("Start a new empty list there", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is retry:
            continue
        if box.clickedButton() is new:
            os.makedirs(os.path.dirname(db_path), exist_ok=True)
            break
        sys.exit(0)

    # Check before opening, so this computer doesn't hold the file while OneDrive catches up.
    if not cloud.confirm_open(db_path):
        sys.exit(0)
    db = Database(db_path)
    previous = cloud.last_saved_text(db)
    if not cloud.mark_open(db, warn=False):
        db.close()
        sys.exit(0)
    copies = cloud.conflict_copies(db_path)
    if copies:
        QMessageBox.information(
            None, "OneDrive conflict copies",
            "OneDrive kept these extra copies because the task list was changed in two places:\n\n"
            + "\n".join(copies) + "\n\nYou're using the main file. To bring tasks back from a copy, "
            "open it via Settings \u2192 Data \u2192 Open a different database file.")
    win = MainWindow(db, db_path)
    win.update_db_status(previous)
    win._remember_session()
    win.update_sync_status()
    win.show()
    if splash is not None:
        splash.finish(win)
    if instance is not None:
        instance.on_show(lambda: single.bring_to_front(win))
    QTimer.singleShot(0, win.check_version)
    app.commitDataRequest.connect(win.on_session_end)      # Windows shutdown, restart or sign-out
    app.aboutToQuit.connect(win.save_and_mark_closed)
    rc = app.exec()
    win.db.close()
    if instance is not None:
        instance.release()
    sys.exit(rc)


if __name__ == "__main__":
    main()
