"""Helpers for keeping tasklist.db in OneDrive and sharing it with the Android app.

Only one device should use the database at a time. Each device writes a small
"sync_state" record into the database when it opens and closes it, so the other
side can warn if the file is still open elsewhere or was changed meanwhile:

    {"device": "...", "open": true/false, "opened_at": "...", "saved_at": "...", "token": "<uuid>"}

The Android app uses the same record (key "sync_state" in the settings table).
"""
from __future__ import annotations

import datetime as _dt
import glob
import json
import os
import pathlib
import platform
import sqlite3
import uuid

from PySide6.QtWidgets import QMessageBox

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".tasklist_config.json")
DEVICE_NAME = f"Desktop ({platform.node() or 'PC'})"


def now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def pretty_time(iso: str | None) -> str:
    if not iso:
        return "an unknown time"
    try:
        return _dt.datetime.fromisoformat(iso).strftime("%a %d %b %Y, %H:%M")
    except ValueError:
        return iso


# ------------------------------------------------------------------ config
def load_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
    except OSError:
        pass


# ---------------------------------------------------------------- OneDrive
def onedrive_folder() -> str:
    """Best guess at the local OneDrive folder (Windows, macOS), else the home folder."""
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        p = os.environ.get(var)
        if p and os.path.isdir(p):
            return p
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, "OneDrive")]
    candidates += sorted(glob.glob(os.path.join(home, "Library", "CloudStorage", "OneDrive*")))
    for p in candidates:
        if os.path.isdir(p):
            return p
    return home


def is_in_cloud_folder(path: str) -> bool:
    p = os.path.abspath(path).lower()
    return any(k in p for k in ("onedrive", "dropbox", "google drive", "googledrive", "cloudstorage", "icloud"))


def conflict_copies(path: str) -> list[str]:
    """Copies OneDrive makes when two devices change the file, e.g. 'tasklist-DESKTOP-1234.db'."""
    folder, name = os.path.split(os.path.abspath(path))
    stem, ext = os.path.splitext(name)
    try:
        files = os.listdir(folder)
    except OSError:
        return []
    out = []
    for f in files:
        fs, fe = os.path.splitext(f)
        if f != name and fe.lower() == ext.lower() and fs.lower().startswith(stem.lower() + "-"):
            out.append(f)
    return sorted(out)


# -------------------------------------------------------------- open/close
def open_elsewhere(st: dict) -> bool:
    """True if the record says another device has the list open."""
    return bool(st.get("open") and st.get("device") and st.get("device") != DEVICE_NAME)


def confirm_open(path: str, parent=None) -> bool:
    """If the file on disk says another device has the list open, warn and offer to check again.

    The usual cause is OneDrive lag: that device closed the list but its "closed" record hasn't
    reached this computer yet. "Check again" re-reads the file (nothing here holds it open), so
    you can go straight in once OneDrive catches up. Returns False to cancel."""
    checked_at = None
    while True:
        st = peek_state(path)
        if not open_elsewhere(st):
            return True
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Task list may be open elsewhere")
        text = (f"{st.get('device')} opened this task list on {pretty_time(st.get('opened_at'))} "
                "and hasn't closed it.")
        if checked_at:
            text += f"\n\nStill the same when checked again at {checked_at}."
        box.setText(text)
        box.setInformativeText(
            "If you already closed it there, OneDrive may not have caught up yet. Make sure that "
            "device is on and its OneDrive is up to date, wait a minute, then press Check again.\n\n"
            "If you continue now, this computer may be using an older copy, and changes made there "
            "may be lost.")
        check = box.addButton("Check again", QMessageBox.ButtonRole.AcceptRole)
        go = box.addButton("Continue anyway", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(check)
        box.exec()
        if box.clickedButton() is check:
            checked_at = _dt.datetime.now().strftime("%H:%M:%S")
            continue
        return box.clickedButton() is go


def mark_open(db, parent=None, warn: bool = True) -> bool:
    """Record that this desktop has the database open. With warn, first warns (and lets you
    check again or back out) if another device opened it and never closed it.
    Returns False to cancel."""
    if warn and open_elsewhere(db.get_setting("sync_state") or {}):
        if not confirm_open(db.path, parent):
            return False
    st = db.get_setting("sync_state") or {}
    st.update(device=DEVICE_NAME, open=True, opened_at=now_iso(), token=uuid.uuid4().hex)
    db.set_setting("sync_state", st)
    return True


def mark_closed(db):
    st = db.get_setting("sync_state") or {}
    st.update(device=DEVICE_NAME, open=False, saved_at=now_iso(), token=uuid.uuid4().hex)
    db.set_setting("sync_state", st)


def peek_state(path: str) -> dict:
    """Read the sync_state record straight from the file on disk (what OneDrive and other devices see)."""
    try:
        uri = pathlib.Path(path).absolute().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=1)
        try:
            row = con.execute("SELECT value FROM settings WHERE key = 'sync_state'").fetchone()
        finally:
            con.close()
        return json.loads(row[0]) if row and row[0] else {}
    except (sqlite3.Error, ValueError, OSError):
        return {}


def last_saved_text(db) -> str:
    st = db.get_setting("sync_state") or {}
    if st.get("saved_at"):
        return f"Last closed by {st.get('device', '?')} on {pretty_time(st.get('saved_at'))}"
    return ""
