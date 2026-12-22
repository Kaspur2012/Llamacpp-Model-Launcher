# core/error_log.py
"""Last-resort handler for unexpected errors.

PyQt6 aborts the whole process when a slot raises and no sys.excepthook is installed, and the
windowed EXE has no console, so the launcher used to vanish without a trace. With this hook the
error is written to a log file, shown once, and the launcher (and the engine it owns) keeps running.
"""

import os
import sys
import threading
import time
import traceback

from PyQt6.QtCore import QThread, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from .control_server import control_token_path

MAX_LOG_BYTES = 1024 * 1024
_open_box = None


def error_log_path():
    """launcher-errors.log, next to the control token (per-user application folder)."""
    return os.path.join(os.path.dirname(control_token_path()), 'launcher-errors.log')


def write_error(exc_type, exc, tb):
    """Appends the traceback to the log. Returns the log path, or '' if it could not be written."""
    text = ''.join(traceback.format_exception(exc_type, exc, tb))
    if sys.stderr is not None:
        sys.stderr.write(text)
    path = error_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        too_big = os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES
        with open(path, 'w' if too_big else 'a', encoding='utf-8') as f:
            f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}")
        return path
    except OSError:
        return ''


def _describe(exc_type, exc, path):
    where = f"\n\nDetails: {path}" if path else ""
    return f"{exc_type.__name__}: {exc}{where}"


def _handle(exc_type, exc, tb):
    global _open_box
    path = write_error(exc_type, exc, tb)
    app = QApplication.instance()
    # Widgets may only be created on the GUI thread. One box at a time, so an error in a
    # repeating timer cannot flood the screen; and not modal, so control requests still work.
    if app is None or QThread.currentThread() != app.thread() or _open_box is not None:
        return
    _open_box = QMessageBox(QMessageBox.Icon.Critical, "Unexpected Error",
                            "Something went wrong. The launcher is still running.\n\n"
                            + _describe(exc_type, exc, path))
    _open_box.setWindowModality(Qt.WindowModality.NonModal)
    _open_box.finished.connect(_box_closed)
    _open_box.show()


def _box_closed(_result):
    global _open_box
    box, _open_box = _open_box, None
    if box is not None:
        box.deleteLater()


def install():
    sys.excepthook = _handle
    threading.excepthook = lambda args: write_error(args.exc_type, args.exc_value, args.exc_traceback)


def report_startup_failure(exc):
    """The window could not be created: log it and tell the user before exiting."""
    path = write_error(type(exc), exc, exc.__traceback__)
    QMessageBox.critical(None, "Launcher could not start", _describe(type(exc), exc, path))
