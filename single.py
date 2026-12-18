"""One copy of the app per user.

Clicking the icon again while the app is starting or open doesn't start a second copy (which would open the
shared database twice): the new copy asks the running one to come to the front, then exits quietly.

- A lock file (QLockFile, in the user's temp folder) decides which copy runs. It is freed when that copy
  exits, and a stale lock left by a crash is taken over (QLockFile checks whether its process still runs).
- A local socket (QLocalServer) lets a later copy send "show" to the running one.
"""
from __future__ import annotations

import getpass
import os
import re
import sys

from PySide6.QtCore import QDir, QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def _name() -> str:
    try:
        user = getpass.getuser()
    except Exception:          # noqa: BLE001 - any name will do as long as it's stable
        user = "user"
    return "TaskTree-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)


class SingleInstance:
    """`primary` is True for the copy that should run. Call `on_show(fn)` once the window exists."""

    def __init__(self, name: str | None = None):
        self.name = name or _name()
        self._show = None
        self._pending = False
        self.server = None
        self.lock = QLockFile(os.path.join(QDir.tempPath(), self.name + ".lock"))
        self.lock.setStaleLockTime(0)          # only a dead process's lock is stale, never a slow start
        self.primary = self.lock.tryLock(0)
        if self.primary:
            QLocalServer.removeServer(self.name)    # left over after a crash (Linux / macOS)
            self.server = QLocalServer()
            self.server.newConnection.connect(self._on_connection)
            self.server.listen(self.name)

    # ---------------------------------------------------------------- running copy
    def on_show(self, fn):
        """fn() brings the window to the front. A request that came while starting up is honoured now."""
        self._show = fn
        if self._pending:
            self._pending = False
            fn()

    def _on_connection(self):
        while self.server is not None and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)
            if sock.bytesAvailable():
                self._read(sock)

    def _read(self, sock):
        if b"show" in bytes(sock.readAll()):
            if self._show:
                self._show()
            else:
                self._pending = True            # the window isn't built yet

    # ---------------------------------------------------------------- later copy
    def ask_primary_to_show(self, wait_ms: int = 4000) -> bool:
        """Ask the running copy to come forward. True if it got the message."""
        if sys.platform.startswith("win"):
            try:               # let the running copy take the foreground (Windows blocks it otherwise)
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(-1)      # ASFW_ANY
            except Exception:  # noqa: BLE001
                pass
        sock = QLocalSocket()
        tries = max(1, wait_ms // 250)
        for _ in range(tries):    # the running copy may still be starting and not listening yet
            sock.connectToServer(self.name)
            if sock.waitForConnected(250):
                sock.write(b"show")
                sock.flush()
                sock.waitForBytesWritten(1000)
                sock.disconnectFromServer()
                return True
        return False

    def release(self):
        if self.server is not None:
            self.server.close()
            self.server = None
        if self.primary:
            self.lock.unlock()


def bring_to_front(win):
    """Restore, raise and activate a window (and flash it on the taskbar if Windows won't focus it)."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    if win.isMinimized():
        win.setWindowState((win.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
    win.show()
    win.raise_()
    win.activateWindow()
    QApplication.alert(win, 3000)
