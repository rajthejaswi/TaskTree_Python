"""SQLite storage layer for the Task List application.

Everything (tasks, notes, URLs, attachment file contents, lookup lists and
settings) is stored in a single SQLite database file.
"""
from __future__ import annotations

import datetime as _dt
import json
import sqlite3
from typing import Any, Iterable

import recur

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id     INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL DEFAULT 0,
    context       TEXT    NOT NULL DEFAULT '',
    priority      REAL,
    category      TEXT    NOT NULL DEFAULT 'Task',
    task          TEXT    NOT NULL DEFAULT '',
    verb          TEXT    NOT NULL DEFAULT '',
    followup      TEXT    NOT NULL DEFAULT '',
    followup_time TEXT    NOT NULL DEFAULT '',   -- optional NextDue time, 'HH:MM' (24-hour)
    complete_by   TEXT    NOT NULL DEFAULT '',
    complete_by_time TEXT NOT NULL DEFAULT '',   -- optional Deadline time, 'HH:MM' (24-hour)
    assigned_to   TEXT    NOT NULL DEFAULT '',
    status        TEXT    NOT NULL DEFAULT '',
    notes_html    TEXT    NOT NULL DEFAULT '',
    notes_plain   TEXT    NOT NULL DEFAULT '',
    done          INTEGER NOT NULL DEFAULT 0,
    expanded      INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT,
    modified_at   TEXT,
    completed_at  TEXT,
    tab           TEXT    NOT NULL DEFAULT '',   -- custom tab name; '' = Active or Done (by done)
    recur         TEXT    NOT NULL DEFAULT '',   -- repeat rule (see recur.py); '' = doesn't repeat
    last_done     TEXT    NOT NULL DEFAULT ''    -- when a repeating task was last ticked done
);
CREATE INDEX IF NOT EXISTS ix_tasks_parent ON tasks(parent_id, position);

CREATE TABLE IF NOT EXISTS urls (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id   INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL DEFAULT 0,
    url       TEXT    NOT NULL,
    title     TEXT    NOT NULL DEFAULT ''    -- optional name shown as the link text
);
CREATE INDEX IF NOT EXISTS ix_urls_task ON urls(task_id, position);

CREATE TABLE IF NOT EXISTS attachments (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id   INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL DEFAULT 0,
    filename  TEXT    NOT NULL,
    size      INTEGER NOT NULL DEFAULT 0,
    data      BLOB,
    added_at  TEXT,
    title     TEXT    NOT NULL DEFAULT ''    -- optional name shown instead of the file name
);
CREATE INDEX IF NOT EXISTS ix_att_task ON attachments(task_id, position);

CREATE TABLE IF NOT EXISTS lookups (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    kind      TEXT NOT NULL,
    name      TEXT NOT NULL,
    position  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(kind, name)
);

-- "Waits for" links (see deps.py): task_id can't start until waits_for is finished.
CREATE TABLE IF NOT EXISTS task_waits (
    task_id    INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    waits_for  INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (task_id, waits_for)
);
CREATE INDEX IF NOT EXISTS ix_waits_for ON task_waits(waits_for);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""

# Editable task fields, in display order.
TASK_FIELDS = ["context", "priority", "category", "task", "verb",
               "followup", "complete_by", "assigned_to", "followup_time", "complete_by_time", "status"]
_UPDATABLE = set(TASK_FIELDS) | {"notes_html", "notes_plain", "expanded", "tab", "recur", "last_done"}

# Views (tabs) of the task list: the two system tabs, then custom tabs by name.
ACTIVE, DONE = "active", "done"
SYSTEM_TAB_NAMES = ("Active", "Done")

# lookup kind -> task column it feeds
LOOKUP_COLUMNS = {"context": "context", "category": "category", "verb": "verb", "status": "status"}

DEFAULT_LOOKUPS = {
    "context": ["Home", "Work", "Personal", "Errands", "Finance"],
    "category": ["Task", "Project", "Idea", "Meeting", "Reference", "Waiting"],
    "verb": ["Read", "Email", "Call", "FollowUp", "Review", "Write",
             "Schedule", "Buy", "Pay", "Plan", "Research"],
    "status": ["Draft", "Open", "Assigned", "OnHold", "Cancelled", "Complete"],
}


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Single-file journal mode: safe for OneDrive/Dropbox sync and for copying the file
        # to the Android app (WAL mode keeps recent changes in separate -wal/-shm files).
        self.conn.execute("PRAGMA journal_mode = DELETE")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self._seed()
        self.conn.commit()

    def close(self):
        self.conn.close()

    # --------------------------------------------------------------- migrate
    # Columns added after the first release. Same list in the Android app (TaskDb.kt),
    # so whichever app opens an older database first adds them.
    ADDED_COLUMNS = {"followup_time": "TEXT NOT NULL DEFAULT ''",
                     "complete_by_time": "TEXT NOT NULL DEFAULT ''",
                     "status": "TEXT NOT NULL DEFAULT ''",
                     "tab": "TEXT NOT NULL DEFAULT ''",
                     "recur": "TEXT NOT NULL DEFAULT ''",
                     "last_done": "TEXT NOT NULL DEFAULT ''"}
    # Same idea for the other tables.
    ADDED_TABLE_COLUMNS = {"urls": {"title": "TEXT NOT NULL DEFAULT ''"},
                           "attachments": {"title": "TEXT NOT NULL DEFAULT ''"}}

    def _migrate(self):
        for table, cols in (("tasks", self.ADDED_COLUMNS), *self.ADDED_TABLE_COLUMNS.items()):
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, decl in cols.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # ------------------------------------------------------------------ seed
    def _seed(self):
        # Give each list its starting entries once, e.g. Statuses in a database made before they
        # existed. "seeded_lookups" (shared with the Android app) remembers which lists were filled,
        # so a list you empty on purpose stays empty.
        have = {r[0] for r in self.conn.execute("SELECT DISTINCT kind FROM lookups")}
        row = self.conn.execute("SELECT value FROM settings WHERE key='seeded_lookups'").fetchone()
        try:
            seeded = set(json.loads(row[0])) if row else set()
        except (TypeError, ValueError):
            seeded = set()
        for kind, names in DEFAULT_LOOKUPS.items():
            if kind not in have and kind not in seeded:
                self.conn.executemany(
                    "INSERT INTO lookups(kind, name, position) VALUES (?,?,?)",
                    [(kind, nm, i) for i, nm in enumerate(names)])
        all_kinds = sorted(seeded | set(DEFAULT_LOOKUPS))
        if all_kinds != sorted(seeded):
            self.conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('seeded_lookups', ?)",
                              (json.dumps(all_kinds),))

    # ----------------------------------------------------------------- tasks
    def fetch_all(self) -> list[dict]:
        """All tasks (without the notes HTML) plus URL/attachment counts."""
        rows = self.conn.execute(
            """SELECT t.id, t.parent_id, t.position, t.context, t.priority,
                      t.category, t.task, t.verb, t.followup, t.followup_time, t.complete_by, t.complete_by_time,
                      t.assigned_to, t.status, t.notes_plain, t.done, t.expanded,
                      t.completed_at, t.tab, t.recur, t.last_done,
                      (SELECT COUNT(*) FROM urls u WHERE u.task_id = t.id) AS n_urls,
                      (SELECT COUNT(*) FROM attachments a WHERE a.task_id = t.id) AS n_att
               FROM tasks t
               ORDER BY t.parent_id, t.position, t.id""").fetchall()
        return [dict(r) for r in rows]

    def get_task(self, task_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(r) if r else None

    def parent_of(self, task_id: int) -> int | None:
        r = self.conn.execute("SELECT parent_id FROM tasks WHERE id=?", (task_id,)).fetchone()
        return r[0] if r else None

    def _siblings(self, parent_id: int | None) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM tasks WHERE parent_id IS ? ORDER BY position, id",
            (parent_id,))]

    def _renumber(self, ids: list[int]):
        self.conn.executemany("UPDATE tasks SET position=? WHERE id=?",
                              [(i, tid) for i, tid in enumerate(ids)])

    def descendants(self, task_id: int) -> list[int]:
        return [r[0] for r in self.conn.execute(
            """WITH RECURSIVE sub(id) AS (
                   SELECT id FROM tasks WHERE parent_id = ?
                   UNION ALL
                   SELECT t.id FROM tasks t JOIN sub ON t.parent_id = sub.id)
               SELECT id FROM sub""", (task_id,))]

    def add_task(self, fields: dict, parent_id: int | None = None,
                 after_id: int | None = None) -> int:
        data = {k: v for k, v in fields.items() if k in _UPDATABLE}
        data.setdefault("category", "Task")
        for k in TASK_FIELDS:
            if k != "priority":
                data[k] = data.get(k) or ""
        now = _now()
        cols = list(data) + ["parent_id", "created_at", "modified_at"]
        vals = list(data.values()) + [parent_id, now, now]
        cur = self.conn.execute(
            f"INSERT INTO tasks({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        new_id = cur.lastrowid
        sibs = [s for s in self._siblings(parent_id) if s != new_id]
        idx = sibs.index(after_id) + 1 if after_id in sibs else len(sibs)
        sibs.insert(idx, new_id)
        self._renumber(sibs)
        self.conn.commit()
        return new_id

    # ----------------------------------------------------------- waits for
    def all_waits(self) -> list[tuple]:
        """Every link as (task_id, waits_for, created_at)."""
        return [tuple(r) for r in self.conn.execute("SELECT task_id, waits_for, created_at FROM task_waits")]

    def get_waits(self, task_id: int) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT waits_for FROM task_waits WHERE task_id=? ORDER BY created_at, waits_for", (task_id,))]

    def set_waits(self, task_id: int, waits_for: Iterable[int]):
        """Make task_id wait for exactly these tasks; links that stay keep their original time."""
        want = list(dict.fromkeys(w for w in waits_for if w != task_id))
        have = set(self.get_waits(task_id))
        drop = have - set(want)
        self.conn.executemany("DELETE FROM task_waits WHERE task_id=? AND waits_for=?",
                              [(task_id, w) for w in drop])
        now = _now()
        self.conn.executemany("INSERT OR IGNORE INTO task_waits(task_id, waits_for, created_at) VALUES (?,?,?)",
                              [(task_id, w, now) for w in want if w not in have])
        self.conn.commit()

    def add_waits(self, task_ids: Iterable[int], waits_for: Iterable[int]) -> int:
        """Make each of task_ids also wait for each of waits_for (multi-edit). Returns links added."""
        now, n, wf = _now(), 0, list(waits_for)
        for t in task_ids:
            for w in wf:
                if t != w:
                    n += self.conn.execute("INSERT OR IGNORE INTO task_waits(task_id, waits_for, created_at) "
                                           "VALUES (?,?,?)", (t, w, now)).rowcount
        self.conn.commit()
        return n

    def remove_waits(self, task_ids: Iterable[int], waits_for: Iterable[int]) -> int:
        """Take these links off each of task_ids (multi-edit). Returns links removed."""
        n, wf = 0, list(waits_for)
        for t in task_ids:
            for w in wf:
                n += self.conn.execute("DELETE FROM task_waits WHERE task_id=? AND waits_for=?", (t, w)).rowcount
        self.conn.commit()
        return n

    def update_task(self, task_id: int, **fields):
        data = {k: v for k, v in fields.items() if k in _UPDATABLE}
        if not data:
            return
        for k in TASK_FIELDS:
            if k in data and k != "priority" and data[k] is None:
                data[k] = ""
        sets = ", ".join(f"{k}=?" for k in data)
        self.conn.execute(f"UPDATE tasks SET {sets}, modified_at=? WHERE id=?",
                          list(data.values()) + [_now(), task_id])
        self.conn.commit()

    def set_expanded(self, ids: Iterable[int], expanded: bool):
        self.conn.executemany("UPDATE tasks SET expanded=? WHERE id=?",
                              [(1 if expanded else 0, i) for i in ids])
        self.conn.commit()

    def delete_tasks(self, ids: Iterable[int]):
        self.conn.executemany("DELETE FROM tasks WHERE id=?", [(i,) for i in ids])
        self.conn.commit()

    def move_tasks(self, ids: list[int], new_parent: int | None,
                   anchor_id: int | None = None, where: str = "end") -> bool:
        """Move tasks (keeping their subtrees) under new_parent.

        where: 'end' | 'start' | 'before' | 'after' (the last two relative to
        anchor_id, which must be a child of new_parent).
        Returns False if the move is impossible (e.g. into its own subtree).
        """
        ids = list(dict.fromkeys(ids))
        if not ids:
            return False
        if new_parent is not None:
            if new_parent in ids:
                return False
            for tid in ids:
                if new_parent in self.descendants(tid):
                    return False
        if anchor_id is not None and anchor_id in ids:
            return False
        old_parents = {self.parent_of(t) for t in ids}
        self.conn.executemany("UPDATE tasks SET parent_id=? WHERE id=?",
                              [(new_parent, t) for t in ids])
        sibs = [s for s in self._siblings(new_parent) if s not in ids]
        if where == "start":
            idx = 0
        elif where in ("before", "after") and anchor_id in sibs:
            idx = sibs.index(anchor_id) + (1 if where == "after" else 0)
        else:
            idx = len(sibs)
        self._renumber(sibs[:idx] + ids + sibs[idx:])
        for op in old_parents - {new_parent}:
            self._renumber(self._siblings(op))
        self.conn.commit()
        return True

    def set_done(self, task_id: int, done: bool):
        """Mark a task and all its subtasks done / not done.

        Invariant: an active task never sits under a done parent.  When a task
        is re-activated beneath a done ancestor it is moved up to the nearest
        active ancestor (placed right after the branch it came from).
        """
        sub = [task_id] + self.descendants(task_id)
        q = ",".join("?" * len(sub))
        if done:
            self.conn.execute(
                f"UPDATE tasks SET done=1, completed_at=? WHERE done=0 AND id IN ({q})",
                [_now()] + sub)
            self.conn.commit()
            return
        self.conn.execute(
            f"UPDATE tasks SET done=0, completed_at=NULL WHERE id IN ({q})", sub)
        self.conn.commit()
        # Climb out of any done ancestors.
        child, parent = task_id, self.parent_of(task_id)
        top_done = None
        while parent is not None:
            p = self.get_task(parent)
            if not p["done"]:
                break
            top_done = parent
            child, parent = parent, p["parent_id"]
        if top_done is not None:
            self.move_tasks([task_id], parent, top_done, "after")

    # ------------------------------------------------------------- repeating
    def repeat_task(self, task_id: int, today: _dt.date | None = None, skip: bool = False) -> str | None:
        """Tick a repeating task done (or skip one occurrence): instead of becoming done it moves its
        NextDue to the next date (Deadline moves by the same number of days). A completion also
        records last_done and un-ticks its subtasks for the next round. Returns the new NextDue,
        or None if the task doesn't repeat."""
        t = self.get_task(task_id)
        rule = recur.parse(t["recur"] if t is not None and "recur" in t.keys() else "")
        if not rule:
            return None
        today = today or _dt.date.today()
        try:
            old = _dt.date.fromisoformat(t["followup"]) if t["followup"] else None
        except ValueError:
            old = None
        new = recur.advance(rule, old, today, skip)
        fields = {"followup": new.isoformat()}
        if t["complete_by"]:
            try:
                shift = new - (old or today)
                fields["complete_by"] = (_dt.date.fromisoformat(t["complete_by"]) + shift).isoformat()
            except ValueError:
                pass
        if not skip:
            fields["last_done"] = _now()
            sub = self.descendants(task_id)
            if sub:
                q = ",".join("?" * len(sub))
                self.conn.execute(f"UPDATE tasks SET done=0, completed_at=NULL WHERE id IN ({q})", sub)
        self.update_task(task_id, **fields)
        return new.isoformat()

    # ------------------------------------------------------------------ tabs
    # A task is in exactly one tab. tasks.tab holds a custom tab's name, or '' for the system
    # tabs: Active (not done) and Done (done). The custom tabs and their order are kept in the
    # "custom_tabs" setting (shared with the Android app), so an empty tab stays until deleted.
    def custom_tabs(self) -> list[str]:
        saved = self.get_setting("custom_tabs") or []
        names = list(dict.fromkeys(n for n in saved if isinstance(n, str) and n.strip()))
        used = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT tab FROM tasks WHERE tab <> '' ORDER BY tab COLLATE NOCASE")]
        return names + [n for n in used if n not in names]

    def check_tab_name(self, name: str, old: str | None = None) -> str | None:
        """Why a tab name can't be used (None if it can)."""
        name = name.strip()
        if not name:
            return "A tab needs a name."
        if len(name) > 40:
            return "Keep tab names to 40 characters or fewer."
        if name.casefold() in (n.casefold() for n in SYSTEM_TAB_NAMES):
            return f"'{name}' is one of the built-in tabs."
        if any(n.casefold() == name.casefold() and n != old for n in self.custom_tabs()):
            return f"There's already a tab called '{name}'."
        return None

    def add_tab(self, name: str):
        tabs = self.custom_tabs()
        if name not in tabs:
            self.set_setting("custom_tabs", tabs + [name])

    def rename_tab(self, old: str, new: str):
        names = [new if n == old else n for n in self.custom_tabs()]    # before the tasks change
        self.conn.execute("UPDATE tasks SET tab=? WHERE tab=?", (new, old))
        self.reorder_tabs(names)

    def delete_tab(self, name: str):
        """Remove a custom tab. Its tasks go back to Active, or Done if they're done."""
        self.conn.execute("UPDATE tasks SET tab='' WHERE tab=?", (name,))
        self.reorder_tabs([n for n in self.custom_tabs() if n != name])

    def reorder_tabs(self, names: list[str]):
        self.set_setting("custom_tabs", list(dict.fromkeys(names)))

    def move_to_tab(self, ids: Iterable[int], view: str):
        """Move tasks, with their subtasks, to a tab: ACTIVE, DONE or a custom tab's name.

        Active: un-done (if done) like ticking it back. Done: marked done with its subtasks.
        A custom tab keeps each task's done state; its done tasks show ticked there."""
        for tid in ids:
            sub = [tid] + self.descendants(tid)
            q = ",".join("?" * len(sub))
            tab = "" if view in (ACTIVE, DONE) else view
            self.conn.execute(f"UPDATE tasks SET tab=?, modified_at=? WHERE id IN ({q})", [tab, _now()] + sub)
            self.conn.commit()
            if view == DONE:
                self.set_done(tid, True)
            elif view == ACTIVE and (self.get_task(tid) or {}).get("done"):
                self.set_done(tid, False)
        if view not in (ACTIVE, DONE):
            self.add_tab(view)
        self.conn.commit()

    def distinct_values(self, column: str) -> list[str]:
        if column not in TASK_FIELDS:
            return []
        return [r[0] for r in self.conn.execute(
            f"SELECT DISTINCT {column} FROM tasks WHERE {column} <> '' ORDER BY {column} COLLATE NOCASE")]

    def counts(self) -> tuple[int, int]:
        r = self.conn.execute(
            "SELECT SUM(done=0), SUM(done=1) FROM tasks").fetchone()
        return (r[0] or 0, r[1] or 0)

    # ------------------------------------------------------------------ urls
    def get_urls(self, task_id: int) -> list[dict]:
        """[{'url': ..., 'title': ...}] in order. title is '' when no name was given."""
        return [{"url": r[0], "title": r[1] or ""} for r in self.conn.execute(
            "SELECT url, title FROM urls WHERE task_id=? ORDER BY position, id", (task_id,))]

    def set_urls(self, task_id: int, urls: list):
        """urls: dicts {'url', 'title'} (or plain strings, meaning no name)."""
        rows = []
        for u in urls:
            url, title = (u, "") if isinstance(u, str) else (u.get("url", ""), u.get("title") or "")
            if url.strip():
                rows.append((url.strip(), title.strip()))
        self.conn.execute("DELETE FROM urls WHERE task_id=?", (task_id,))
        self.conn.executemany(
            "INSERT INTO urls(task_id, position, url, title) VALUES (?,?,?,?)",
            [(task_id, i, u, t) for i, (u, t) in enumerate(rows)])
        self.conn.commit()

    # ----------------------------------------------------------- attachments
    def list_attachments(self, task_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT id, filename, size, added_at, title FROM attachments "
            "WHERE task_id=? ORDER BY position, id", (task_id,))]

    def attachment_data(self, att_id: int) -> bytes:
        r = self.conn.execute("SELECT data FROM attachments WHERE id=?", (att_id,)).fetchone()
        return bytes(r[0]) if r and r[0] is not None else b""

    def save_attachments(self, task_id: int, items: list[dict]):
        """items: [{'id': existing id or None, 'filename':..., 'data': bytes (new only)}]"""
        keep = [it["id"] for it in items if it.get("id")]
        existing = [a["id"] for a in self.list_attachments(task_id)]
        for aid in existing:
            if aid not in keep:
                self.conn.execute("DELETE FROM attachments WHERE id=?", (aid,))
        for pos, it in enumerate(items):
            if it.get("id"):
                self.conn.execute(
                    "UPDATE attachments SET position=?, filename=?, title=? WHERE id=?",
                    (pos, it["filename"], it.get("title") or "", it["id"]))
            else:
                data = it.get("data") or b""
                cur = self.conn.execute(
                    "INSERT INTO attachments(task_id, position, filename, size, data, added_at, title) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (task_id, pos, it["filename"], len(data), sqlite3.Binary(data), _now(),
                     it.get("title") or ""))
                it["id"] = cur.lastrowid
        self.conn.commit()

    # --------------------------------------------------------------- lookups
    def get_lookup(self, kind: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT name FROM lookups WHERE kind=? ORDER BY position, id", (kind,))]

    def set_lookup(self, kind: str, names: list[str]):
        clean = list(dict.fromkeys(n.strip() for n in names if n.strip()))
        self.conn.execute("DELETE FROM lookups WHERE kind=?", (kind,))
        self.conn.executemany("INSERT INTO lookups(kind, name, position) VALUES (?,?,?)",
                              [(kind, n, i) for i, n in enumerate(clean)])
        self.conn.commit()

    def rename_value(self, kind: str, old: str, new: str):
        col = LOOKUP_COLUMNS[kind]
        self.conn.execute(f"UPDATE tasks SET {col}=? WHERE {col}=?", (new, old))
        self.conn.commit()

    # -------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if r is None:
            return default
        try:
            return json.loads(r[0])
        except (TypeError, ValueError):
            return default

    def set_setting(self, key: str, value: Any):
        self.conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)",
                          (key, json.dumps(value)))
        self.conn.commit()
