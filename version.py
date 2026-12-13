"""Application version, shown in the banner and window title as "<name> - version N".

The desktop and phone apps share one numbering, so the same number means the same features:
- The whole number (e.g. 22) is the shared feature level. It goes up when a feature ships in
  both apps, and both apps then show that number.
- A change made to only one app adds .01, .02, ... (e.g. 22.01). The next shared feature resets it.

The number is kept in the VERSION file next to this one and is changed together with the code
(by hand, not worked out from git). Each app records the highest feature level it has opened the
shared database with, so an older copy can warn that another device has newer features.
"""
from __future__ import annotations

import os
from datetime import datetime

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
PLATFORM = "desktop"
SETTING_KEY = "app_version"      # same key in the phone app


def _read_version() -> str:
    try:
        with open(os.path.join(_APP_DIR, "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
        return v or "unknown"
    except OSError:
        return "unknown"


def feature_level(version) -> int | None:
    """22.01 -> 22; None if the version isn't a number."""
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        return None


APP_VERSION = _read_version()
FEATURE_LEVEL = feature_level(APP_VERSION)


def check_database(db) -> str | None:
    """Record this app's feature level in the shared database, or return a warning if another
    device has already opened it with a newer one."""
    if FEATURE_LEVEL is None:
        return None
    stored = db.get_setting(SETTING_KEY)
    level = feature_level(stored.get("level")) if isinstance(stored, dict) else None
    if level is not None and level > FEATURE_LEVEL:
        where = "your phone" if stored.get("platform") == "android" else "another computer"
        fix = "Close the app, run checkout.bat, then start it again."
        return (f"The task list was opened on {where} with version {stored.get('version', level)}, "
                f"which has features this computer's version {APP_VERSION} doesn't have.\n\n"
                f"Tasks still show, but anything that needs the newer features won't. {fix}")
    if level is None or level < FEATURE_LEVEL:
        db.set_setting(SETTING_KEY, {"version": APP_VERSION, "level": FEATURE_LEVEL,
                                     "platform": PLATFORM,
                                     "updated": datetime.now().isoformat(timespec="seconds")})
    return None
