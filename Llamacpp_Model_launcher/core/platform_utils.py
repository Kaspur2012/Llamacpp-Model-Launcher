# core/platform_utils.py

import os
import platform
import signal
import subprocess

IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"


def get_executable_name():
    """Returns the llama-server executable name for the current platform."""
    return "llama-server.exe" if IS_WINDOWS else "llama-server"


def get_default_model_path_example():
    """Returns a platform-appropriate example model path."""
    if IS_WINDOWS:
        return r"D:\path_to_your_model.gguf"
    return "/path/to/your_model.gguf"


def get_subprocess_kwargs():
    """Returns platform-specific kwargs for subprocess calls (e.g., CREATE_NO_WINDOW on Windows)."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def is_ninfer_command(command_str: str) -> bool:
    """Check if a command string uses the NInfer inference engine."""
    if not command_str:
        return False
    return 'ninfer-serve' in command_str.lower()


def is_ninfer_params(params) -> bool:
    """Check if a list of Parameter tuples represents an NInfer command."""
    for param in params:
        if param.key == "Executable" and 'ninfer-serve' in param.value.lower():
            return True
    return False


def is_strata_command(command_str: str) -> bool:
    """Check if a command string launches the Strata serve wrapper
    (python ...\\serve\\server.py --engine strata --config <json>) or the
    Strata engine directly."""
    if not command_str:
        return False
    lowered = command_str.lower()
    return ('serve\\server.py' in lowered or 'serve/server.py' in lowered
            or 'strata.exe' in lowered)


def is_strata_params(params) -> bool:
    """Check if a list of Parameter tuples represents a Strata command.

    The 'Serve Script' key is the marker set by CommandBuilder.parse() for the
    positional serve\\server.py argument of the Strata wrapper command.
    """
    for param in params:
        if param.key == "Serve Script":
            return True
        if param.key == "Executable" and param.value and 'strata.exe' in param.value.lower():
            return True
    return False


def port_in_use(port, host: str = '127.0.0.1', timeout: float = 0.5) -> bool:
    """True when something is already listening on host:port.

    A plain TCP connect test: connecting succeeds only against a live
    listener, so TIME_WAIT sockets and free ports both report False.
    """
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_health_ok(port, host: str = '127.0.0.1', timeout: float = 0.5) -> bool:
    """True when llama-server's /health answers 200 (it answers 503 while loading)."""
    import http.client
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request('GET', '/health')
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def enable_large_page_privileges(privileges=('SeLockMemoryPrivilege',
                                             'SeIncreaseWorkingSetPrivilege')) -> dict:
    """Enable Windows privileges in the current process token (no-op elsewhere).

    Strata uses 2 MB large pages, which need SeLockMemoryPrivilege. The
    privilege is disabled by default even when assigned, so it must be enabled
    in the token before the engine inherits it. This succeeds WITHOUT elevation
    once the account has the rights assigned (grant-large-pages.ps1, run once
    as admin, then log off/on). Returns {privilege: bool}; a False result just
    means Strata falls back to 4 KB pages (slower, still works).
    """
    if not IS_WINDOWS:
        return {}
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    TOKEN_ADJUST_PRIVILEGES = 0x0020
    TOKEN_QUERY = 0x0008
    SE_PRIVILEGE_ENABLED = 0x0002

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD),
                    ("Privileges", LUID_AND_ATTRIBUTES)]

    result = {}
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(),
                                     TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
                                     ctypes.byref(token)):
        return {p: False for p in privileges}
    try:
        for priv in privileges:
            luid = LUID()
            if not advapi32.LookupPrivilegeValueW(None, priv, ctypes.byref(luid)):
                result[priv] = False
                continue
            tp = TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges.Luid = luid
            tp.Privileges.Attributes = SE_PRIVILEGE_ENABLED
            advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp),
                                           ctypes.sizeof(tp), None, None)
            # AdjustTokenPrivileges returns TRUE even when the privilege is not
            # assigned to the token; ERROR_SUCCESS is the real success signal.
            result[priv] = (ctypes.get_last_error() == 0)
    finally:
        kernel32.CloseHandle(token)
    return result


def _find_listening_pids(port):
    """PIDs of processes LISTENing on the given TCP port (best effort)."""
    pids = set()
    try:
        import psutil
        for conn in psutil.net_connections(kind='inet'):
            if (conn.status == psutil.CONN_LISTEN and conn.laddr
                    and conn.laddr.port == port and conn.pid):
                pids.add(conn.pid)
        return pids
    except Exception:
        pass
    # Fallback without psutil: parse netstat -ano (Windows) / netstat -tlnp (POSIX)
    try:
        if IS_WINDOWS:
            out = subprocess.run(['netstat', '-ano', '-p', 'tcp'], capture_output=True, text=True,
                                 **get_subprocess_kwargs()).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0].upper() == 'TCP' and parts[3].upper() == 'LISTENING':
                    if parts[1].rsplit(':', 1)[-1] == str(port):
                        try:
                            pids.add(int(parts[4]))
                        except ValueError:
                            pass
        else:
            out = subprocess.run(['netstat', '-tlnp'], capture_output=True, text=True).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 7 and parts[3].rsplit(':', 1)[-1] == str(port):
                    pid = parts[6].split('/')[0]
                    if pid.isdigit():
                        pids.add(int(pid))
    except Exception:
        pass
    return pids


def find_listening_pids(port):
    """Public alias: PIDs of processes LISTENing on the given TCP port (best effort)."""
    return _find_listening_pids(port)


def process_image_name(pid) -> str:
    """Executable file name of a process (e.g. 'llama-server.exe'), lower-case; '' when
    it cannot be read. psutil first, then tasklist (Windows) / ps (POSIX)."""
    try:
        import psutil
        return (psutil.Process(int(pid)).name() or '').lower()
    except Exception:
        pass
    try:
        if IS_WINDOWS:
            out = subprocess.run(['tasklist', '/FI', f'PID eq {int(pid)}', '/FO', 'CSV', '/NH'],
                                 capture_output=True, text=True, timeout=10,
                                 **get_subprocess_kwargs()).stdout.strip()
            # "llama-server.exe","1234","Console","1","1,234 K"
            if out.startswith('"'):
                return out.split('","', 1)[0].strip('"').lower()
            return ''
        out = subprocess.run(['ps', '-p', str(int(pid)), '-o', 'comm='],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return os.path.basename(out).lower()
    except Exception:
        return ''


STRATA_ENGINE_IMAGES = ('strata.exe', 'strata-vision.exe', 'strata', 'strata-vision')


def snapshot_process_tree(pid):
    """{pid: create_time} for a process and all its descendants, taken BEFORE the tree
    is killed, so a later cleanup can tell 'one of ours' from an unrelated process (and
    from a new process that reused a PID). create_time is None when psutil is missing,
    in which case only the root PID is known."""
    tree = {}
    try:
        import psutil
        root = psutil.Process(int(pid))
        for p in [root] + root.children(recursive=True):
            try:
                tree[p.pid] = p.create_time()
            except Exception:
                pass
    except Exception:
        if pid:
            tree[int(pid)] = None
    return tree


def _still_ours(pid, tree):
    """True when pid is in the recorded tree and is still the same process."""
    if pid not in tree:
        return False
    created = tree[pid]
    try:
        import psutil
        p = psutil.Process(pid)
        return created is None or abs(p.create_time() - created) < 0.01
    except ImportError:
        return True
    except Exception:
        return False


def strata_full_stop(port, log=None, pump=None, timeout_s=20.0, known_pids=None) -> bool:
    """Replicate STOP-STRATA.bat after the wrapper's process tree was killed, touching
    only processes of THIS launch.

    The serve wrapper auto-restarts its engine (restart(tries=3)), so killing the tree
    once can leave traces. known_pids is the launched tree recorded before the kill
    (see snapshot_process_tree). The full stop
      1. kills recorded processes that are still alive, plus Strata engines whose
         parent was one of them (an engine respawned after the snapshot);
      2. waits for the port to stop listening, killing a holder only when it is a
         recorded process or exactly a Strata engine image (strata.exe /
         strata-vision.exe). Any other holder (an unrelated python, an unknown
         process) is reported, never killed.
    Strata instances of other launches (other ports) are left alone.
    Returns True once the port is free.

    log/pump are optional callbacks: log(str) for progress lines, pump() to
    keep a GUI event loop responsive during the wait.
    """
    import time
    if log is None:
        log = lambda msg: None
    if pump is None:
        pump = lambda: None
    tree = dict(known_pids or {})

    # 1. Leftovers of the recorded tree, and engines respawned by a recorded wrapper.
    leftovers = [pid for pid in tree if _still_ours(pid, tree)]
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'ppid', 'name']):
            name = (p.info.get('name') or '').lower()
            if (name in STRATA_ENGINE_IMAGES and p.info.get('ppid') in tree
                    and p.info['pid'] not in leftovers):
                leftovers.append(p.info['pid'])
    except Exception:
        pass
    for pid in leftovers:
        log(f"[STRATA] Stopping leftover PID {pid} ({process_image_name(pid) or 'unknown'}) of this launch.")
        kill_process_tree(pid, create_time=tree.get(pid) if pid in tree else process_create_time(pid))
    if leftovers:
        _sleep_pumped(2.0, pump)
    pump()

    # 2. Wait for the port to free; kill our holders, warn about others.
    deadline = time.monotonic() + timeout_s
    warned = set()
    while True:
        if not port_in_use(port):
            return True
        if time.monotonic() >= deadline:
            break
        for pid in _find_listening_pids(port):
            created = process_create_time(pid)  # identity at the moment it was judged
            name = process_image_name(pid)
            if _still_ours(pid, tree) or name in STRATA_ENGINE_IMAGES:
                log(f"[STRATA] Port {port} still held by PID {pid} ({name or 'unknown'}) — killing it.")
                kill_process_tree(pid, create_time=created)
            elif pid not in warned:
                log(f"[STRATA] WARNING: port {port} is held by PID {pid} ('{name or 'unknown'}'), "
                    "which this launch did not start — not killing it.")
                warned.add(pid)
        _sleep_pumped(2.0, pump)
    return not port_in_use(port)


def _sleep_pumped(seconds, pump, slice_s=0.1):
    """Sleep in short slices, calling pump() after each, so a GUI caller stays responsive
    during a multi-second wait (instead of freezing between pump() calls)."""
    import time
    end = time.monotonic() + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(slice_s, left))
        pump()


def regenerate_greedy_config(python_exe: str, config_path: str):
    """Run the Strata make-greedy-config script that generates THIS greedy
    config, from the config's own folder.

    Each greedy JSON has its own generator (make-greedy-config.py writes
    strata-iq3_s_greedy.json, make-greedy-config-ud.py writes the UD-Q4_K_XL
    twin, ...). The right one is picked by matching this config's file name
    in the script source, so multiple profiles sharing one folder never get
    crossed. The greedy JSON is regenerated from the live official config at
    every greedy launch, so tuning added there carries over automatically.
    Returns (ok, message).
    """
    import glob as _glob
    import os
    cfg_dir = os.path.dirname(os.path.abspath(config_path))
    cfg_name = os.path.basename(config_path)
    scripts = sorted(_glob.glob(os.path.join(cfg_dir, 'make-greedy-config*.py')))
    chosen = None
    for s in scripts:
        try:
            with open(s, 'r', encoding='utf-8', errors='replace') as fh:
                if cfg_name in fh.read():
                    chosen = s
                    break
        except OSError:
            continue
    if chosen is None:
        # No fallback to "the only script there": it may generate a DIFFERENT greedy
        # config, and running it would leave this one missing (or overwrite another).
        return False, (f"No make-greedy-config*.py next to {config_path} "
                       f"mentions {cfg_name}")
    script = chosen
    try:
        proc = subprocess.run([python_exe, script], capture_output=True,
                              text=True, cwd=cfg_dir, **get_subprocess_kwargs())
    except OSError as e:
        return False, f"Could not run {os.path.basename(script)}: {e}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '').strip()
        return False, f"{os.path.basename(script)} failed (exit {proc.returncode}): {detail}"
    return True, (proc.stdout or '').strip()


def process_create_time(pid):
    """The process's start time (psutil), or None when it cannot be read. Pair it with
    the PID when the kill happens later, so a PID reused by a new process is not hit."""
    try:
        import psutil
        return psutil.Process(int(pid)).create_time()
    except Exception:
        return None


def _same_process(pid, create_time):
    """False when create_time is known and the PID now belongs to a different (or no)
    process. True when it matches, or when it cannot be checked (no psutil)."""
    if create_time is None:
        return True
    try:
        import psutil
    except ImportError:
        return True
    try:
        return abs(psutil.Process(int(pid)).create_time() - create_time) < 0.01
    except Exception:
        return False


def kill_process_tree(pid, grace_s=5.0, create_time=None):
    """Terminates a process and its children. Platform-specific implementation.

    create_time (from process_create_time / snapshot_process_tree, taken when the
    process was identified): when given, nothing is killed if the PID now belongs to
    another process (PID reuse). Returns False in that case, True otherwise.

    Windows: taskkill /F /T. macOS/Linux: SIGTERM to the whole tree (children first
    found via psutil), wait up to grace_s, then SIGKILL whatever survived. Without
    psutil: pkill -TERM -P <pid> for the direct children, then the parent, then SIGKILL.
    """
    if not _same_process(pid, create_time):
        return False
    if IS_WINDOWS:
        subprocess.run(
            ['taskkill', '/F', '/T', '/PID', str(int(pid))],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return True
    import time
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is not None:
        try:
            parent = psutil.Process(int(pid))
        except psutil.NoSuchProcess:
            return
        except Exception:
            parent = None
        if parent is not None:
            try:
                procs = parent.children(recursive=True) + [parent]
            except psutil.NoSuchProcess:
                procs = [parent]
            for p in procs:
                try:
                    p.send_signal(signal.SIGTERM)
                except psutil.NoSuchProcess:
                    pass
                except Exception:
                    pass
            _, alive = psutil.wait_procs(procs, timeout=grace_s)
            for p in alive:
                try:
                    p.send_signal(signal.SIGKILL)
                except Exception:
                    pass
            return
    # Fallback without psutil
    subprocess.run(['pkill', '-TERM', '-P', str(int(pid))], capture_output=True)
    try:
        os.kill(int(pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            break
        time.sleep(0.2)
    subprocess.run(['pkill', '-KILL', '-P', str(int(pid))], capture_output=True)
    try:
        os.kill(int(pid), signal.SIGKILL)
    except ProcessLookupError:
        pass
