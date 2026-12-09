# core/control_server.py
"""Local control endpoint so external tools drive the launcher's own start/stop.

Why this exists: Swap-Model.ps1 (and any other tool) needs the launcher to be the PARENT of
the engine process, so the GUI shows the real load log, status colour and tokens/s instead of
a detached cmd window whose output was redirected to a file. The launcher had no interface of
any kind before this module.

Thread rule: the HTTP server runs in a daemon thread and MUST NOT touch a widget. It emits
signals on the bridge; Qt delivers them to the GUI thread, whose slot answers with
set_result(request_id, payload). The HTTP thread blocks on an Event for that answer only.

Security model (2026-12-09):
  * Loopback bind + Host-header check: blocks remote hosts and DNS rebinding.
  * Any request carrying an Origin header is refused: browsers always send one on a
    cross-origin fetch/POST, local scripts (PowerShell, curl, Python) never do. This stops a
    web page from driving the launcher with a "simple" no-cors POST (CSRF).
  * Every POST (start/swap/stop/reload) needs the per-run token from control_token_path()
    in the X-Launcher-Token header, and Content-Type application/json. The token is
    rewritten at every launcher start, in a file only the user's account can read.
  * GET /status and /entries stay token-free so existing status checks keep working; they
    change nothing, and a browser cannot read their answer (no CORS headers).
"""

import hmac
import itertools
import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PyQt6.QtCore import QObject, pyqtSignal

DEFAULT_CONTROL_PORT = 8765
LOOPBACK_HOSTS = ('', '127.0.0.1', 'localhost', '::1')
TOKEN_HEADER = 'X-Launcher-Token'
MAX_BODY_BYTES = 64 * 1024
# How long a mutating request waits for another one (start/stop/reload) to finish.
MUTATION_WAIT_S = 5


def control_token_path():
    """Where the per-run control token lives. Readable by this user only:
    %LOCALAPPDATA% on Windows (user-only ACL by default), a 0600 file elsewhere."""
    if sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~\\AppData\\Local')
        return os.path.join(base, 'Llamacpp-Model-Launcher', 'control-token.txt')
    return os.path.join(os.path.expanduser('~'), '.config', 'llamacpp-model-launcher',
                        'control-token.txt')


def _write_token(path):
    token = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if sys.platform == 'win32':
        with open(path, 'w', encoding='ascii') as f:
            f.write(token)
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            f.write(token)
        os.chmod(path, 0o600)
    return token


class _ControlServer(ThreadingHTTPServer):
    # HTTPServer sets allow_reuse_address=True, and on Windows SO_REUSEADDR lets a SECOND
    # process bind a port that is already LISTENING — two launcher instances would then
    # silently share/hijack the control endpoint and Swap-Model.ps1 could talk to the wrong
    # window. Refuse the bind instead; start_control_server fails open.
    allow_reuse_address = False
    daemon_threads = True


class ControlBridge(QObject):
    """Signal fan-out from the HTTP thread to the GUI thread.

    Every request gets its own id, carried as the FIRST signal argument; the GUI slot answers
    with set_result(request_id, payload). Answers are matched by id, never by order: a slot
    that runs nested inside another one (processEvents during a reload) or a request that
    timed out can no longer shift every later answer onto the wrong caller.
    """

    start_requested = pyqtSignal(int, str, int)        # id, entry name, port override (0 = entry's own)
    stop_requested = pyqtSignal(int)                   # id
    status_requested = pyqtSignal(int)                 # id
    reload_requested = pyqtSignal(int, str, bool, int)  # id, entry name, force, port (0 = keep)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending = {}   # id -> Event
        self._answers = {}   # id -> payload

    def begin(self):
        """Call from the HTTP thread before emitting a signal. Returns the request id."""
        with self._lock:
            req_id = next(self._ids) & 0x7FFFFFFF  # fits a Qt int
            self._pending[req_id] = threading.Event()
        return req_id

    def set_result(self, req_id, payload):
        """Call from the GUI slot that handled request `req_id`. A late answer to a request
        that already timed out is dropped."""
        with self._lock:
            ev = self._pending.get(req_id)
            if ev is None:
                return
            self._answers[req_id] = payload
        ev.set()

    def wait(self, req_id, timeout):
        with self._lock:
            ev = self._pending.get(req_id)
        answered = ev is not None and ev.wait(timeout)
        with self._lock:
            self._pending.pop(req_id, None)
            payload = self._answers.pop(req_id, None)
        if not answered:
            return {"ok": False, "error": "the launcher did not answer within %ds" % timeout}
        if payload is None:
            return {"ok": False, "error": "the launcher produced no answer"}
        return payload

    def cancel(self, req_id):
        with self._lock:
            self._pending.pop(req_id, None)
            self._answers.pop(req_id, None)


class _Handler(BaseHTTPRequestHandler):
    bridge = None
    token = None
    # start/swap/stop/reload are serialized HERE (in the HTTP thread): a /stop can no longer
    # run nested inside a reload's processEvents() and kill the engine halfway through it.
    _mutate_lock = threading.Lock()

    def _send(self, code, obj):
        body = json.dumps(obj).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        # DNS-rebinding guard: only a loopback Host is served. The socket is already bound to
        # 127.0.0.1, but a Host header pointing elsewhere must still be refused.
        host = (self.headers.get('Host') or '').strip().lower()
        if host.startswith('['):                 # [::1]:8765
            host = host[1:].split(']', 1)[0]
        else:
            host = host.split(':')[0]
        return host in LOOPBACK_HOSTS

    def _guard(self):
        """Common checks. Returns True when the request may proceed (else it was answered)."""
        if not self._host_ok():
            self._send(403, {"ok": False, "error": "loopback only"})
            return False
        if self.headers.get('Origin') is not None:
            # Browsers send Origin on every cross-origin request; local tools never do.
            self._send(403, {"ok": False, "error": "browser requests are not accepted"})
            return False
        return True

    def _token_ok(self):
        expected = _Handler.token
        given = self.headers.get(TOKEN_HEADER) or ''
        if not expected or not given:
            return False
        return hmac.compare_digest(given.strip().encode('utf-8'), expected.encode('utf-8'))

    def _dispatch(self, signal, payload, timeout):
        bridge = self.bridge
        if bridge is None:
            return self._send(503, {"ok": False, "error": "control bridge is not connected"})
        req_id = bridge.begin()
        try:
            signal.emit(req_id, *payload)
        except Exception as exc:
            bridge.cancel(req_id)
            return self._send(500, {"ok": False, "error": "could not reach the GUI: %s" % exc})
        return self._send(200, bridge.wait(req_id, timeout))

    def do_GET(self):
        if not self._guard():
            return
        if self.bridge is None:
            return self._send(503, {"ok": False, "error": "control bridge is not connected"})
        path = self.path.split('?')[0]
        if path in ('/status', '/entries'):
            return self._dispatch(self.bridge.status_requested, (), 10)
        return self._send(404, {"ok": False, "error": "unknown path %s" % path})

    def _read_json(self):
        """(data, None) or (None, (code, message))."""
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/json':
            return None, (415, "Content-Type must be application/json")
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            return None, (400, "bad Content-Length")
        if length < 0 or length > MAX_BODY_BYTES:
            return None, (413, "body must be 0..%d bytes" % MAX_BODY_BYTES)
        try:
            data = json.loads(self.rfile.read(length) or b'{}') if length else {}
        except Exception as exc:
            return None, (400, "bad JSON: %s" % exc)
        if not isinstance(data, dict):
            return None, (400, "JSON body must be an object")
        return data, None

    @staticmethod
    def _port_arg(data):
        """(port, None) or (None, message). 0 = keep the entry's own port."""
        try:
            port = int(data.get('port') or 0)
        except (TypeError, ValueError):
            return None, "port must be an integer"
        if port and not (1024 <= port <= 65535):
            return None, "port must be 0 or 1024..65535"
        return port, None

    def do_POST(self):
        if not self._guard():
            return
        if not self._token_ok():
            return self._send(401, {"ok": False, "error": "missing or wrong %s header (token file: %s)"
                                    % (TOKEN_HEADER, control_token_path())})
        if self.bridge is None:
            return self._send(503, {"ok": False, "error": "control bridge is not connected"})
        path = self.path.split('?')[0]
        if path not in ('/start', '/swap', '/stop', '/reload'):
            return self._send(404, {"ok": False, "error": "unknown path %s" % path})
        data, err = self._read_json()
        if err:
            return self._send(err[0], {"ok": False, "error": err[1]})

        if path in ('/start', '/swap'):
            entry = str(data.get('entry') or '').strip()
            if not entry:
                return self._send(400, {"ok": False, "error": "entry is required"})
            port, perr = self._port_arg(data)
            if perr:
                return self._send(400, {"ok": False, "error": perr})
            signal, args = self.bridge.start_requested, (entry, port)
        elif path == '/stop':
            signal, args = self.bridge.stop_requested, ()
        else:  # /reload
            entry = str(data.get('entry') or '').strip()
            force = bool(data.get('force'))
            port, perr = self._port_arg(data)
            if perr:
                return self._send(400, {"ok": False, "error": perr})
            signal, args = self.bridge.reload_requested, (entry, force, port)

        if not _Handler._mutate_lock.acquire(timeout=MUTATION_WAIT_S):
            return self._send(409, {"ok": False, "error": "another start/stop/reload is in progress"})
        try:
            return self._dispatch(signal, args, 180)
        finally:
            _Handler._mutate_lock.release()

    def log_message(self, fmt, *args):
        # The GUI log is the user's view of the engine. Control traffic is not user output.
        pass


def start_control_server(bridge, port=DEFAULT_CONTROL_PORT):
    """Bind the loopback control server and serve it on a daemon thread.

    Fail-open by design: a taken port must not stop the launcher from starting. Returns
    (server, error_message); exactly one of them is None. The token file is only written
    once the bind succeeded, so a second launcher instance never replaces the token of the
    instance that owns the port.
    """
    try:
        server = _ControlServer(('127.0.0.1', port), _Handler)
    except OSError as exc:
        # Do NOT touch _Handler.bridge here: a second launcher instance that cannot bind
        # must not break the control endpoint of the instance that already owns the port.
        return None, str(exc)
    try:
        _Handler.token = _write_token(control_token_path())
    except OSError as exc:
        server.server_close()
        return None, "could not write the control token file %s: %s" % (control_token_path(), exc)
    _Handler.bridge = bridge
    threading.Thread(target=server.serve_forever, name='launcher-control', daemon=True).start()
    return server, None
