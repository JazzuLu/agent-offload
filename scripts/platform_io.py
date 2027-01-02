#!/usr/bin/env python3
"""Cross-platform OS primitives for agent-offload (100% Python stdlib, leaf module).

Zero sibling imports — shared safely by leaf and orchestration modules without
introducing import cycles. Encapsulates Windows vs POSIX differences for:

- Cross-platform exclusive file locking (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows)
- Retry-backoff `atomic_replace()` for transient Windows AV/reader `PermissionError`
- Threaded `PipeStreamPump` (`os.read` + `queue.Queue`, zero `selectors` on pipes)
- Safe process liveness (`OpenProcess` + `GetExitCodeProcess` on Windows — NEVER `os.kill(pid, 0)`)
- Process creation identity (`GetProcessTimes` on Windows, `/proc` or `ps` on POSIX)
- Detached worker spawning (`double-fork/setsid` on POSIX, `CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS` on Windows)
- Process-tree termination (`killpg` SIGTERM/SIGKILL on POSIX, `taskkill /T /F` fallback on Windows)
- CLI prompt temp-file spill for long prompts or Windows `.cmd`/`.bat` metacharacters
- Cross-platform CLI command/argument quoting (`sys.executable`, `subprocess.list2cmdline`)
"""

from __future__ import annotations

import codecs
import contextlib
import ctypes
import dataclasses
import os
import pathlib
import queue
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows / non-POSIX
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Platform & Quoting Helpers
# ---------------------------------------------------------------------------

def is_windows() -> bool:
    """Return True when running on native Windows (`os.name == 'nt'`)."""
    return os.name == "nt"


def configure_utf8_stdio() -> None:
    """Ensure CLI stdin/stdout/stderr use UTF-8 (prevents Windows cp1252 crashes)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def python_command() -> str:
    """Return a host-appropriate Python executable string for generated snippets."""
    return sys.executable if is_windows() else "python3"


def quote_cli_arg(arg: str) -> str:
    """Quote a single CLI argument for the current OS shell."""
    if is_windows():
        return subprocess.list2cmdline([str(arg)])
    return shlex.quote(str(arg))


def format_cli_command(argv: list[str]) -> str:
    """Format an argument vector into a copy-pasteable command string."""
    parts = [str(a) for a in argv]
    if is_windows():
        return subprocess.list2cmdline(parts)
    return " ".join(shlex.quote(p) for p in parts)


def split_cli_command(cmd: str) -> list[str]:
    """Split a command string preserving Windows backslashes and stripping outer quotes on nt."""
    if not is_windows():
        return shlex.split(cmd, posix=True)
    tokens = shlex.split(cmd, posix=False)
    cleaned: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
            tok = tok[1:-1].replace('\\"', '"')
        elif len(tok) >= 2 and tok[0] == "'" and tok[-1] == "'":
            tok = tok[1:-1]
        cleaned.append(tok)
    return cleaned


def ensure_private_dir(path: pathlib.Path) -> None:
    """Create directory (parents included) and apply 0o700 best-effort on POSIX."""
    path.mkdir(parents=True, exist_ok=True)
    if not is_windows():
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Cross-Platform File Locking & Retry-Backoff Atomic Replace
# ---------------------------------------------------------------------------

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_TRY_LOCKS: dict[str, threading.Lock] = {}
_FILE_LOCK_LOCAL = threading.local()


def config_lock_path(config_path: str | pathlib.Path) -> pathlib.Path:
    """Single canonical lock path for ``config.json`` across Web UI, CLI, tune, and optimizer."""
    p = pathlib.Path(config_path)
    return p.with_name(f"{p.name}.lock")


def _lock_key(lock_path: pathlib.Path) -> str:
    try:
        return os.path.normcase(str(lock_path.resolve()))
    except OSError:
        return os.path.normcase(str(lock_path))


def _get_thread_lock(lock_path: pathlib.Path) -> threading.RLock:
    key = _lock_key(lock_path)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


def _get_nonblocking_thread_lock(lock_path: pathlib.Path) -> threading.Lock:
    key = _lock_key(lock_path)
    with _THREAD_LOCKS_GUARD:
        lock = _TRY_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TRY_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def file_lock(
    lock_path: pathlib.Path,
    *,
    timeout_sec: float = 30.0,
    fail_open: bool = False,
) -> Iterator[None]:
    """Exclusive cross-thread AND cross-process lock on ``lock_path``.

    - In-process concurrency is serialized first via a per-path ``threading.RLock``.
    - Same-thread re-entry on the same ``lock_path`` is safely tracked via
      thread-local depth (acquiring the OS file lock only on depth ``0 -> 1``
      and releasing it on ``1 -> 0``), preventing POSIX ``flock`` self-deadlock
      and Windows ``msvcrt.locking`` timeout stalls.
    - Cross-process exclusion uses ``fcntl.flock`` on POSIX and ``msvcrt.locking``
      (byte 0, non-blocking poll with capped backoff) on Windows.
    - Respects Windows ``msvcrt.locking`` semantics: ensures the lock file has at
      least 1 byte and always seeks to offset 0 before both locking and unlocking.
    - When ``fail_open=True``, falls back to yielding unlocked if the lock file
      cannot be opened or acquired (preserving hook/breaker fail-open behavior).
    """
    key = _lock_key(lock_path)
    tlock = _get_thread_lock(lock_path)
    with tlock:
        depths: dict[str, int] = getattr(_FILE_LOCK_LOCAL, "depths", None)
        if depths is None:
            depths = {}
            _FILE_LOCK_LOCAL.depths = depths
        cur_depth = depths.get(key, 0)
        if cur_depth > 0:
            depths[key] = cur_depth + 1
            try:
                yield
            finally:
                new_d = depths.get(key, 1) - 1
                if new_d <= 0:
                    depths.pop(key, None)
                else:
                    depths[key] = new_d
            return

        fd: int | None = None
        locked_posix = False
        locked_win = False
        try:
            ensure_private_dir(lock_path.parent)
            open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
            fd = os.open(str(lock_path), open_flags, 0o600)
            if not is_windows() and fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
                locked_posix = True
            elif is_windows() and msvcrt is not None:
                # msvcrt.locking locks relative to the current file offset and
                # requires at least 1 byte in the file for consistent locking.
                try:
                    size = os.fstat(fd).st_size
                except OSError:
                    size = 0
                if size == 0:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.write(fd, b"\0")
                    except OSError:
                        pass
                deadline = time.monotonic() + max(0.1, float(timeout_sec))
                delay = 0.005
                while True:
                    os.lseek(fd, 0, os.SEEK_SET)
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked_win = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Timed out acquiring file lock: {lock_path}")
                        time.sleep(delay)
                        delay = min(0.05, delay * 1.5)
        except (OSError, TimeoutError):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
            if not fail_open:
                raise
        depths[key] = 1
        try:
            yield
        finally:
            depths.pop(key, None)
            if fd is not None:
                try:
                    if locked_posix and fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    elif locked_win and msvcrt is not None:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                finally:
                    try:
                        os.close(fd)
                    except OSError:
                        pass


@contextlib.contextmanager
def try_file_lock(lock_path: pathlib.Path) -> Iterator[bool]:
    """Non-blocking exclusive cross-thread AND cross-process lock on ``lock_path``.

    Yields ``True`` iff the lock was acquired immediately; yields ``False``
    without blocking when another thread (including same-thread re-entry) or
    process holds the lock, or if the lock file cannot be opened.
    """
    tlock = _get_nonblocking_thread_lock(lock_path)
    if not tlock.acquire(blocking=False):
        yield False
        return
    fd: int | None = None
    locked_posix = False
    locked_win = False
    acquired = False
    try:
        ensure_private_dir(lock_path.parent)
        open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
        fd = os.open(str(lock_path), open_flags, 0o600)
        if not is_windows() and fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked_posix = True
            acquired = True
        elif is_windows() and msvcrt is not None:
            try:
                size = os.fstat(fd).st_size
            except OSError:
                size = 0
            if size == 0:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, b"\0")
                except OSError:
                    pass
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            locked_win = True
            acquired = True
        else:
            # Fail closed if no cross-process OS locking primitive is available.
            acquired = False
    except OSError:
        acquired = False
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None

    if not acquired:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None
        tlock.release()
        yield False
        return

    try:
        yield True
    finally:
        if fd is not None:
            try:
                if locked_posix and fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                elif locked_win and msvcrt is not None:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
        tlock.release()


def _is_transient_replace_error(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerr = getattr(exc, "winerror", None)
    return winerr in (5, 32, 33)  # ACCESS_DENIED, SHARING_VIOLATION, LOCK_VIOLATION


def atomic_replace(
    src: pathlib.Path | str,
    dst: pathlib.Path | str,
    *,
    retries: int = 8,
    initial_delay: float = 0.01,
) -> None:
    """``os.replace(src, dst)`` with exponential backoff on transient Windows sharing/AV locks."""
    attempts = max(1, int(retries))
    delay = max(0.001, float(initial_delay))
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if attempt + 1 >= attempts or not _is_transient_replace_error(exc):
                raise
            time.sleep(delay)
            delay = min(0.2, delay * 2.0)


def _restrict_windows_acl(path: pathlib.Path) -> bool:
    """Restrict NTFS DACL to the current user only via ``icacls``."""
    icacls = shutil.which("icacls")
    if not icacls:
        return False
    user = (os.environ.get("USERNAME") or "").strip()
    domain = (os.environ.get("USERDOMAIN") or "").strip()
    principal = f"{domain}\\{user}" if (domain and user) else user
    if not principal:
        return False
    try:
        res = subprocess.run(
            [icacls, str(path), "/inheritance:r", "/grant:r", f"{principal}:(F)"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0
    except OSError:
        return False


def restrict_file_permissions(path: pathlib.Path | str, *, fail_closed: bool = False) -> bool:
    """Enforce owner-only permissions: ``0o600`` on POSIX, user-only NTFS DACL on Windows."""
    target = pathlib.Path(path)
    if not is_windows():
        try:
            os.chmod(target, 0o600)
            return True
        except OSError as exc:
            if fail_closed:
                raise PermissionError(f"Failed to set 0600 permissions on {target}: {exc}") from exc
            return False
    ok = _restrict_windows_acl(target)
    if not ok and fail_closed:
        raise PermissionError(f"Failed to restrict Windows NTFS ACL on {target}")
    return ok


def write_private_bytes(
    path: pathlib.Path | str,
    data: bytes,
    *,
    fail_closed: bool = False,
    restrict_acl: bool = True,
) -> None:
    """Atomically write secret/private bytes with owner-only permissions and AV-safe retry."""
    target = pathlib.Path(path)
    ensure_private_dir(target.parent)
    tmp = target.parent / f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
        fd = os.open(str(tmp), flags, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        if restrict_acl or not is_windows():
            restrict_file_permissions(tmp, fail_closed=fail_closed)
        atomic_replace(tmp, target)
        if restrict_acl or not is_windows():
            restrict_file_permissions(target, fail_closed=fail_closed)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_private_text(
    path: pathlib.Path | str,
    text: str,
    *,
    fail_closed: bool = False,
    restrict_acl: bool = True,
) -> None:
    """Atomically write UTF-8 secret/private text with owner-only permissions."""
    write_private_bytes(path, text.encode("utf-8"), fail_closed=fail_closed, restrict_acl=restrict_acl)


# ---------------------------------------------------------------------------
# Process Liveness, Identity, Detached Spawn & Tree Termination
# ---------------------------------------------------------------------------

_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_PROCESS_TERMINATE = 0x0001
_WIN_STILL_ACTIVE = 259
_WIN_ERROR_ACCESS_DENIED = 5


class _WinFileTime(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", ctypes.c_uint32),
        ("dwHighDateTime", ctypes.c_uint32),
    ]


def _win_kernel32() -> Any:
    """Return a kernel32 WinDLL instance with explicit 64-bit-safe signatures."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_int
    k32.GetProcessTimes.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_WinFileTime),
        ctypes.POINTER(_WinFileTime),
        ctypes.POINTER(_WinFileTime),
        ctypes.POINTER(_WinFileTime),
    ]
    k32.GetProcessTimes.restype = ctypes.c_int
    k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.TerminateProcess.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    return k32


def _pid_alive_windows(pid: int) -> bool:
    """Check process liveness via Win32 OpenProcess + GetExitCodeProcess.

    NEVER calls ``os.kill(pid, 0)``, which terminates the target process on Windows.
    """
    try:
        k32 = _win_kernel32()
    except Exception:
        return False
    handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    if not handle:
        err = ctypes.get_last_error()
        return err == _WIN_ERROR_ACCESS_DENIED
    try:
        exit_code = ctypes.c_uint32(0)
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        return bool(ok and exit_code.value == _WIN_STILL_ACTIVE)
    finally:
        k32.CloseHandle(handle)


def pid_alive(pid: int | None) -> bool:
    """Return True when ``pid`` refers to a live process (never kills or signals it)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if is_windows():
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by another user
    except OSError:
        return False
    return True


def _read_proc_identity_windows(pid: int) -> tuple[str | None, str | None]:
    """Return ``(creation_filetime_str, None)`` via Win32 ``GetProcessTimes``."""
    try:
        k32 = _win_kernel32()
    except Exception:
        return None, None
    handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    if not handle:
        return None, None
    try:
        created = _WinFileTime()
        exited = _WinFileTime()
        kernel = _WinFileTime()
        user = _WinFileTime()
        ok = k32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        )
        if not ok:
            return None, None
        ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
        return (str(ticks) if ticks > 0 else None), None
    finally:
        k32.CloseHandle(handle)


def read_proc_identity(pid: int) -> tuple[str | None, str | None]:
    """Return ``(proc_start, proc_cmdline)`` for a live pid, or ``(None, None)``."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None, None
    if is_windows():
        return _read_proc_identity_windows(pid)

    proc_start: str | None = None
    proc_cmdline: str | None = None

    proc_dir = pathlib.Path(f"/proc/{pid}")
    if proc_dir.is_dir():
        try:
            raw_cmd = (proc_dir / "cmdline").read_bytes()
            if raw_cmd:
                proc_cmdline = " ".join(
                    part.decode("utf-8", errors="replace") for part in raw_cmd.split(b"\x00") if part
                ).strip() or None
        except OSError:
            pass
        try:
            stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            if rparen != -1:
                fields = stat_text[rparen + 2 :].split()
                if len(fields) > 19:
                    proc_start = fields[19]
        except OSError:
            pass
        return proc_start, proc_cmdline

    if os.name == "posix":
        try:
            res = subprocess.run(
                ["ps", "-o", "lstart=,args=", "-p", str(pid)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            out = (res.stdout or "").strip()
            if res.returncode == 0 and out:
                parts = out.split(None, 5)
                if len(parts) >= 5:
                    proc_start = " ".join(parts[:5])
                if len(parts) == 6:
                    proc_cmdline = parts[5].strip() or None
        except Exception:
            pass
    return proc_start, proc_cmdline


def subprocess_group_kwargs() -> dict[str, Any]:
    """Return ``subprocess.Popen`` kwargs that place a child in its own process group."""
    if is_windows():
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        return {"creationflags": flags}
    if hasattr(os, "killpg"):
        return {"start_new_session": True}
    return {}


# POSIX double-fork launcher: prints grandchild pid and exits so caller reaps
# intermediate process cleanly (no zombies in long-lived MCP servers).
_POSIX_DETACH_LAUNCHER = """\
import os, sys
cmd = sys.argv[1:]
pid = os.fork()
if pid > 0:
    os.write(1, b"%d\\n" % pid)
    os._exit(0)
try:
    os.setsid()
except OSError:
    pass
dn = os.open(os.devnull, os.O_RDWR)
for fd in (0, 1, 2):
    try:
        os.dup2(dn, fd)
    except OSError:
        pass
os.execv(cmd[0], cmd)
"""

# Windows detach launcher: spawns grandchild with CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
# and close_fds=True (so grandchild never inherits launcher stdout pipe), prints pid, exits.
_WIN_DETACH_LAUNCHER = """\
import os, subprocess, sys
cmd = sys.argv[1:]
flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
proc = subprocess.Popen(
    cmd,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    close_fds=True,
    creationflags=flags,
)
sys.stdout.write(f"{proc.pid}\\n")
sys.stdout.flush()
os._exit(0)
"""


def spawn_detached_worker(
    worker_argv: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout: float | None = None,
) -> int:
    """Spawn ``worker_argv`` fully detached and return the detached worker PID.

    Raises ``RuntimeError`` if the intermediate launcher fails or times out.
    """
    win = is_windows()
    launcher = _WIN_DETACH_LAUNCHER if win else _POSIX_DETACH_LAUNCHER
    eff_timeout = float(timeout) if timeout is not None else (15.0 if win else 5.0)
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "cwd": cwd,
        "env": env,
    }
    if win:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", launcher, *worker_argv],
        **popen_kwargs,
    )
    assert proc.stdout is not None
    try:
        try:
            line = proc.stdout.readline()
            rc = proc.wait(timeout=eff_timeout)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise RuntimeError(
                f"Failed to detach worker: launcher did not exit within {eff_timeout:.0f}s"
            ) from exc
    finally:
        proc.stdout.close()
    text = line.strip()
    if rc != 0 or not text.isdigit():
        raise RuntimeError(f"Failed to detach worker (rc={rc}, pid_line={line!r})")
    return int(text)


def _terminate_pid_windows_fallback(pid: int) -> None:
    """Last-resort Win32 TerminateProcess fallback if taskkill fails."""
    try:
        k32 = _win_kernel32()
        handle = k32.OpenProcess(_WIN_PROCESS_TERMINATE, 0, int(pid))
        if handle:
            try:
                k32.TerminateProcess(handle, 1)
            finally:
                k32.CloseHandle(handle)
    except Exception:
        pass


def _taskkill_windows(pid: int, *, force: bool) -> bool:
    """Run ``taskkill /T [/F] /PID <pid>`` on Windows. Returns True on rc == 0."""
    cmd = ["taskkill", "/T"]
    if force:
        cmd.append("/F")
    cmd.extend(["/PID", str(int(pid))])
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        return res.returncode == 0
    except Exception:
        return False


def _signal_posix_group(pgid: int, sig: int, *, pid: int | None = None) -> None:
    try:
        os.killpg(pgid, sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    if isinstance(pid, int) and pid > 0 and pid_alive(pid):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def terminate_process_tree(
    pid: int,
    *,
    pgid: int | None = None,
    proc: subprocess.Popen[Any] | None = None,
    grace: float = 1.0,
    force_only: bool = False,
) -> None:
    """Terminate ``pid`` (and its process group/tree) cleanly across POSIX and Windows.

    - POSIX: sends ``SIGTERM`` to ``pgid`` (or ``pid``/``proc``), waits up to ``grace``,
      then escalates to ``SIGKILL``.
    - Windows: never touches ``signal.SIGKILL`` or ``os.killpg``; uses ``proc.terminate()``
      in graceful mode and ``taskkill /T /F /PID <pid>`` (+ ``proc.kill()`` /
      ``TerminateProcess`` fallback) for force tree termination.
    """
    if not isinstance(pid, int) or pid <= 0:
        return

    if is_windows():
        if proc is not None and proc.poll() is not None:
            return
        # Always use taskkill /T /F first while the parent->child tree link is intact;
        # calling proc.terminate() first kills only the parent and orphans grandchildren.
        killed = _taskkill_windows(pid, force=True)
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        elif not killed and pid_alive(pid):
            _terminate_pid_windows_fallback(pid)
        return

    # POSIX path
    target_pgid = pgid if isinstance(pgid, int) and pgid > 0 else pid
    use_pg = hasattr(os, "killpg") and (pgid is not None or proc is None)
    sig_term = signal.SIGTERM
    sig_kill = getattr(signal, "SIGKILL", signal.SIGTERM)

    if not force_only:
        if proc is not None and proc.poll() is not None:
            return
        if use_pg:
            _signal_posix_group(target_pgid, sig_term, pid=pid)
        elif proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        else:
            try:
                os.kill(pid, sig_term)
            except OSError:
                pass

        if proc is not None:
            try:
                proc.wait(timeout=max(0.05, float(grace)))
                return
            except subprocess.TimeoutExpired:
                pass
        else:
            deadline = time.monotonic() + max(0.05, float(grace))
            while pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            if not pid_alive(pid):
                return

    if proc is not None and proc.poll() is not None:
        return
    if use_pg:
        _signal_posix_group(target_pgid, sig_kill, pid=pid)
    elif proc is not None:
        try:
            proc.kill()
        except OSError:
            pass
    else:
        try:
            os.kill(pid, sig_kill)
        except OSError:
            pass
    if proc is not None:
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


# ---------------------------------------------------------------------------
# Threaded Pipe Streaming Pump (Zero `selectors` — Works on Windows Pipes)
# ---------------------------------------------------------------------------

class PipeStreamPump:
    """Drain one subprocess binary pipe via a daemon reader thread + ``queue.Queue``.

    Replaces ``selectors.DefaultSelector()`` (which raises ``OSError`` on Windows
    pipes because Win32 ``select()`` supports sockets only). Preserves exact
    incremental UTF-8 decoding and non-hanging ``finalize(stop_immediately=True)``
    even when a rogue orphan grandchild inherits the pipe fd.
    """

    def __init__(
        self,
        stream: Any,
        *,
        name: str = "offload-pipe",
        on_chunk: Callable[[str], None] | None = None,
    ) -> None:
        self._stream = stream
        self._on_chunk = on_chunk
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._eof = threading.Event()
        self._chunks: list[str] = []
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None

        try:
            fd = stream.fileno()
        except (OSError, ValueError):
            self._eof.set()
            return

        self._reader_thread = threading.Thread(
            target=self._raw_reader,
            args=(fd,),
            daemon=True,
            name=f"{name}-raw",
        )
        self._consumer_thread = threading.Thread(
            target=self._consume_queue,
            daemon=True,
            name=f"{name}-dec",
        )
        self._reader_thread.start()
        self._consumer_thread.start()

    def _raw_reader(self, fd: int) -> None:
        try:
            while True:
                try:
                    data = os.read(fd, 8192)
                except OSError:
                    break
                if not data:
                    break
                self._queue.put(data)
        finally:
            self._queue.put(None)

    def _emit_text(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._chunks.append(text)
        if self._on_chunk is not None:
            try:
                self._on_chunk(text)
            except Exception:
                pass

    def _consume_queue(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        post_stop_reads = 0
        try:
            while True:
                stopping = self._stop.is_set()
                if stopping and post_stop_reads >= 8:
                    break
                try:
                    item = self._queue.get_nowait() if stopping else self._queue.get(timeout=0.05)
                except queue.Empty:
                    if stopping:
                        break
                    continue
                if stopping:
                    post_stop_reads += 1
                if item is None:
                    self._emit_text(decoder.decode(b"", final=True))
                    self._eof.set()
                    break
                self._emit_text(decoder.decode(item, final=False))
        finally:
            if not self._eof.is_set():
                tail = decoder.decode(b"", final=True)
                self._emit_text(tail)

    @property
    def eof(self) -> bool:
        return self._eof.is_set()

    def snapshot(self) -> str:
        with self._lock:
            return "".join(self._chunks)

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float = 0.5) -> None:
        if self._consumer_thread is not None:
            self._consumer_thread.join(timeout=max(0.0, float(timeout)))

    def close_stream(self) -> None:
        """Close the underlying stream safely.

        On POSIX, always closes to prevent fd leaks across rounds.
        On Windows, only closes when the raw reader thread has exited to avoid
        blocking on CRT/Win32 pipe close-vs-read locks if an orphan holds the pipe.
        """
        if self._stream is None:
            return
        if is_windows() and self._reader_thread is not None and self._reader_thread.is_alive():
            return
        try:
            self._stream.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# CLI Prompt Temp-File Spill (Windows .cmd/.bat Metacharacters & Argv Limits)
# ---------------------------------------------------------------------------

_BATCH_META_CHARS = frozenset("\r\n&|<>^%!")
_BATCH_MAX_PROMPT_CHARS = 6000
_WIN_EXE_MAX_PROMPT_CHARS = 24000
_POSIX_MAX_PROMPT_CHARS = 100000


def is_batch_wrapper(binary: str | None) -> bool:
    """Return True when ``binary`` resolves to a Windows ``.cmd`` or ``.bat`` shim."""
    if not binary:
        return False
    lower = str(binary).strip().strip('"').strip("'").lower()
    return lower.endswith(".cmd") or lower.endswith(".bat")


@dataclasses.dataclass
class SpilledPrompt:
    """Result of ``prepare_cli_prompt()``."""

    argv_prompt: str
    spill_path: pathlib.Path | None = None
    spilled: bool = False
    reason: str | None = None

    def cleanup(self) -> None:
        if self.spill_path is not None:
            try:
                self.spill_path.unlink(missing_ok=True)
            except OSError:
                pass


def prepare_cli_prompt(
    prompt: str,
    *,
    binary: str | None = None,
    spill_dir: pathlib.Path | None = None,
    max_len: int | None = None,
    pointer_template: str | None = None,
) -> SpilledPrompt:
    """Spill ``prompt`` to a private temp file when argv limits or Windows batch metachars apply.

    Triggers when:
    - ``binary`` is a ``.cmd``/``.bat`` wrapper and prompt exceeds 6,000 chars or contains
      cmd.exe metacharacters (``\\r``, ``\\n``, ``&``, ``|``, ``<``, ``>``, ``^``, ``%``, ``!``).
    - Running on Windows (non-batch) and prompt exceeds 24,000 chars.
    - Prompt exceeds ``max_len`` (default 100,000 chars on POSIX).
    """
    reason: str | None = None
    batch = is_batch_wrapper(binary)
    if batch:
        limit = int(max_len) if max_len is not None else _BATCH_MAX_PROMPT_CHARS
        if len(prompt) > limit:
            reason = f"batch_length>{limit}"
        elif any(ch in _BATCH_META_CHARS for ch in prompt):
            reason = "batch_metachar"
    elif is_windows():
        limit = int(max_len) if max_len is not None else _WIN_EXE_MAX_PROMPT_CHARS
        if len(prompt) > limit:
            reason = f"windows_length>{limit}"
    else:
        limit = int(max_len) if max_len is not None else _POSIX_MAX_PROMPT_CHARS
        if len(prompt) > limit:
            reason = f"argv_length>{limit}"

    if reason is None:
        return SpilledPrompt(argv_prompt=prompt, spill_path=None, spilled=False, reason=None)

    target_dir = spill_dir
    if target_dir is not None:
        ensure_private_dir(target_dir)
    fd, raw_path = tempfile.mkstemp(
        prefix="ao-prompt-",
        suffix=".txt",
        dir=str(target_dir) if target_dir is not None else None,
    )
    spill_path = pathlib.Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(prompt)
        if not is_windows():
            try:
                os.chmod(spill_path, 0o600)
            except OSError:
                pass
    except Exception:
        try:
            spill_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    if pointer_template:
        argv_prompt = pointer_template.format(path=str(spill_path))
    else:
        argv_prompt = f"Read and follow the complete task instructions in file {spill_path} verbatim."
    return SpilledPrompt(
        argv_prompt=argv_prompt,
        spill_path=spill_path,
        spilled=True,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Shared State-Root & Lockless Offload Reset Markers (#130 / #131)
# ---------------------------------------------------------------------------


def default_state_root() -> pathlib.Path:
    """Resolve the shared XDG-compliant agent-offload state root (zero backends import)."""
    override = os.environ.get("AGENT_OFFLOAD_STATE_ROOT", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return pathlib.Path(xdg).expanduser() / "agent-offload"
    try:
        home = pathlib.Path.home()
        if str(home) and home.exists():
            return home / ".local" / "state" / "agent-offload"
    except Exception:
        pass
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return pathlib.Path(tempfile.gettempdir()) / f"agent-offload-{uid}"


def resolve_state_dir(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    """Resolve the shared ``state`` directory reconciling explicit/env overrides."""
    if state_dir is not None:
        return pathlib.Path(state_dir).expanduser()
    override = os.environ.get("AGENT_OFFLOAD_STATE_DIR", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    return default_state_root() / "state"


def resolve_repo_root_key(cwd: str | pathlib.Path | None = None) -> str:
    """Best-effort canonical git root (or realpath) for per-repo burst/reset markers."""
    try:
        base = pathlib.Path(cwd).expanduser().resolve() if cwd else pathlib.Path.cwd().resolve()
    except OSError:
        base = pathlib.Path(str(cwd or os.getcwd())).expanduser()
    cur = base if base.is_dir() else base.parent
    for candidate in (cur, *cur.parents):
        try:
            if (candidate / ".git").exists():
                return str(candidate)
        except OSError:
            break
    return str(cur)


def last_offload_marker_path(
    repo_root: str | pathlib.Path | None = None,
    *,
    state_dir: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Return `<state_dir>/last_offload_<sha256(repo_root)[:16]>.ts`."""
    import hashlib

    key = resolve_repo_root_key(repo_root)
    digest = hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()[:16]
    return resolve_state_dir(state_dir) / f"last_offload_{digest}.ts"


STATE_FILE_GC_TTL_SECONDS = 14 * 86400  # 14 days
STATE_FILE_GC_MIN_INTERVAL_SECONDS = 3600  # throttle lazy GC per state_dir to at most once/hour
_GC_LAST_RUN_GUARD = threading.Lock()
_GC_LAST_RUN_BY_DIR: dict[str, float] = {}


def prune_stale_state_files(
    state_dir: str | pathlib.Path | None = None,
    *,
    max_age_sec: float = STATE_FILE_GC_TTL_SECONDS,
    now: float | None = None,
    min_interval_sec: float = STATE_FILE_GC_MIN_INTERVAL_SECONDS,
) -> int:
    """Best-effort lazy GC for stale `last_offload_*.ts` and `guard_*.json` files (> max_age_sec).

    Throttled per state directory (default 1h) unless `min_interval_sec <= 0`.
    Safe under concurrent access: skips symlinks, ignores missing/locked files,
    and never removes files modified within `max_age_sec`.
    """
    target_dir = resolve_state_dir(state_dir)
    if not target_dir.is_dir():
        return 0
    now_ts = time.time() if now is None else float(now)
    if min_interval_sec > 0:
        try:
            dir_key = str(target_dir.resolve())
        except OSError:
            dir_key = str(target_dir)
        with _GC_LAST_RUN_GUARD:
            last_ts = _GC_LAST_RUN_BY_DIR.get(dir_key, 0.0)
            if now_ts - last_ts < min_interval_sec:
                return 0
            _GC_LAST_RUN_BY_DIR[dir_key] = now_ts

    cutoff = now_ts - max(0.0, float(max_age_sec))
    removed = 0
    try:
        entries = list(os.scandir(target_dir))
    except OSError:
        return 0
    for entry in entries:
        name = entry.name
        # The user's policy, not a per-session guard state: the state dir may be the config dir.
        if name == "guard_policy.json":
            continue
        if not (
            (name.startswith("last_offload_") and name.endswith(".ts"))
            or (name.startswith("guard_") and name.endswith(".json"))
        ):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            if st.st_mtime < cutoff:
                os.unlink(entry.path)
                removed += 1
        except OSError:
            continue
    return removed


def touch_last_offload_marker(
    cwd: str | pathlib.Path | None = None,
    *,
    state_dir: str | pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Touch the per-repo offload marker with a unique monotonic token (0o600, lockless)."""
    try:
        marker = last_offload_marker_path(cwd, state_dir=state_dir)
        ensure_private_dir(marker.parent)
        token = f"{time.time_ns()}-{os.getpid()}-{os.urandom(4).hex()}\n".encode("ascii")
        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, "O_BINARY", 0)
        fd = os.open(str(marker), flags, 0o600)
        try:
            os.write(fd, token)
        finally:
            os.close(fd)
        if not is_windows():
            try:
                os.chmod(marker, 0o600)
            except OSError:
                pass
        prune_stale_state_files(marker.parent)
        return marker
    except OSError:
        return None
