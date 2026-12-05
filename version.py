"""Application version, shown in the banner and window title as "<name> - version N".

N is worked out automatically: it is the number of commits in this folder's git history
(the main branch from GitHub), so it goes up by itself with every change pushed to GitHub,
and every computer that has run checkout.bat shows the same number. Nobody edits it by hand.
It does not depend on the name set in Settings.
"""
from __future__ import annotations

import os
import subprocess
import sys

_APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _git(*args: str) -> str:
    kwargs = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = 0x08000000      # CREATE_NO_WINDOW: no console flash under pythonw
    result = subprocess.run(["git", *args], cwd=_APP_DIR, capture_output=True, text=True,
                            timeout=5, **kwargs)
    return result.stdout.strip() if result.returncode == 0 else ""


def _detect_version() -> str:
    try:
        if _git("rev-parse", "--is-shallow-repository") == "true":
            # A shallow copy only has part of the history, so a count would be wrong:
            # show the exact commit instead.
            return _git("rev-parse", "--short", "HEAD") or "unknown"
        count = _git("rev-list", "--count", "HEAD")
        if count.isdigit():
            return count
    except (OSError, subprocess.SubprocessError):
        pass                                      # git not installed, or not a git folder
    return "unknown"


APP_VERSION = _detect_version()
