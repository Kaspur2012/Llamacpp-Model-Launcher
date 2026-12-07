# core/control_server.py
"""Local control endpoint so external tools drive the launcher's own start/stop.

Why this exists: Swap-Model.ps1 (and any other tool) needs the launcher to be the PARENT of
the engine process, so the GUI shows the real load log, status colour and tokens/s instead of
a detached cmd window whose output was redirected to a file. The launcher had no interface of
any kind before this module.

Thread rule: the HTTP server runs in a daemon thread and MUST NOT touch a widget. It emits
signals on the bridge; Qt delivers them to the GUI thread, whose slot answers with
set_result(). The HTTP thread blocks on an Event for that answer only.
"""

import json
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PyQt6.QtCore import QObject, pyqtSignal

DEFAULT_CONTROL_PORT = 8765
LOOPBACK_HOSTS = ('', '127.0.0.1', 'localhost', '::1')


class _ControlServer(ThreadingHTTPServer):
    # HTTPServer sets allow_reuse_address=True, and on Windows SO_REUSEADDR lets a SECOND
    # process bind a port that is already LISTENING — two launcher instances would then
    # silently share/hijack the control endpoint and Swap-Model.ps1 could talk to the wrong
    # window. Refuse the bind instead; start_control_server fails open.
    allow_reuse_address = False


class ControlBridge(QObject):
    """Signal fan-out from the HTTP thread to the GUI thread, with a FIFO of answers."""

    start_requested = pyqtSignal(str, int)   # entry name, port override (0 = entry's own)
    stop_requested = pyqtSignal()
    status_requested = pyqtSignal()
    reload_requested = pyqtSignal(str, bool, int)  # entry name, force, port (0 = keep)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._waiting = deque()
        self._answers = {}

    def begin(self):
        """Call from the HTTP thread before emitting a signal."""
        ev = threading.Event()
        with self._lock:
            self._waiting.append(ev)
        return ev

    def set_result(self, payload):
        """Call from the GUI slot that handled the oldest pending request."""
        with self._lock:
            ev = self._waiting.popleft() if self._waiting else None
        if ev is not None:
            self._answers[ev] = payload
            ev.set()

    def wait(self, ev, timeout):
        if not ev.wait(timeout):
            return {"ok": False, "error": "the launcher did not answer within %ds" % timeout}
        with self._lock:
            return self._answers.pop(ev, {"ok": False, "error": "the launcher produced no answer"})


class _Handler(BaseHTTPRequestHandler):
    bridge = None
    # One reload at a time, gated HERE (in the HTTP thread) so a second /reload can never
    # emit a signal while the first request's FIFO answer is still pending. A busy answer
    # therefore goes to its own request instead of being popped for the wrong one.
    _reload_lock = threading.Lock()

    def _send(self, code, obj):
        body = json.dumps(obj).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        # DNS-rebinding guard: only a loopback Host is served. The socket is already bound to
        # 127.0.0.1, but a Host header pointing elsewhere must still be refused.
        host = (self.headers.get('Host') or '').split(':')[0].lower()
        return host in LOOPBACK_HOSTS

    def _dispatch(self, signal, payload, timeout):
        bridge = self.bridge
        if bridge is None:
            return self._send(503, {"ok": False, "error": "control bridge is not connected"})
        ev = bridge.begin()
        try:
            signal.emit(*payload)
        except Exception as exc:
            return self._send(500, {"ok": False, "error": "could not reach the GUI: %s" % exc})
        return self._send(200, bridge.wait(ev, timeout))

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"ok": False, "error": "loopback only"})
        path = self.path.split('?')[0]
        if path in ('/status', '/entries'):
            return self._dispatch(self.bridge.status_requested, (), 10)
        return self._send(404, {"ok": False, "error": "unknown path %s" % path})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"ok": False, "error": "loopback only"})
        path = self.path.split('?')[0]
        try:
            length = int(self.headers.get('Content-Length') or 0)
            data = json.loads(self.rfile.read(length) or b'{}') if length else {}
        except Exception as exc:
            return self._send(400, {"ok": False, "error": "bad JSON: %s" % exc})
        if path in ('/start', '/swap'):
            entry = str(data.get('entry') or '').strip()
            if not entry:
                return self._send(400, {"ok": False, "error": "entry is required"})
            try:
                port = int(data.get('port') or 0)
            except (TypeError, ValueError):
                return self._send(400, {"ok": False, "error": "port must be an integer"})
            return self._dispatch(self.bridge.start_requested, (entry, port), 180)
        if path == '/stop':
            return self._dispatch(self.bridge.stop_requested, (), 180)
        if path == '/reload':
            entry = str(data.get('entry') or '').strip()
            force = bool(data.get('force'))
            try:
                port = int(data.get('port') or 0)
            except (TypeError, ValueError):
                return self._send(400, {"ok": False, "error": "port must be an integer"})
            if not _Handler._reload_lock.acquire(blocking=False):
                return self._send(409, {"ok": False, "error": "a reload is already in progress"})
            try:
                return self._dispatch(self.bridge.reload_requested, (entry, force, port), 180)
            finally:
                _Handler._reload_lock.release()
        return self._send(404, {"ok": False, "error": "unknown path %s" % path})

    def log_message(self, fmt, *args):
        # The GUI log is the user's view of the engine. Control traffic is not user output.
        pass


def start_control_server(bridge, port=DEFAULT_CONTROL_PORT):
    """Bind the loopback control server and serve it on a daemon thread.

    Fail-open by design: a taken port must not stop the launcher from starting. Returns
    (server, error_message); exactly one of them is None.
    """
    try:
        server = _ControlServer(('127.0.0.1', port), _Handler)
    except OSError as exc:
        # Do NOT touch _Handler.bridge here: a second launcher instance that cannot bind
        # must not break the control endpoint of the instance that already owns the port.
        return None, str(exc)
    _Handler.bridge = bridge
    threading.Thread(target=server.serve_forever, name='launcher-control', daemon=True).start()
    return server, None
