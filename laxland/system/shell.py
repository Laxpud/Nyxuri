"""Desktop shell runtime management (Noctalia) and compositor gateway script sync."""

import errno
import os
import secrets
import shutil
import signal
import stat
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional, Tuple

READY_TIMEOUT_COLD = 60.0
READY_TIMEOUT_WARM = 20.0


def normalize_shell_name(name: str) -> str:
    """Normalize shell slot names."""
    return str(name).strip().lower()


def preflight_shell(target: str = "noctalia") -> Tuple[bool, str, str]:
    """Validate target shell readiness without acquiring shared desktop resources.

    Returns:
        (ok, resolved_binary, error_reason)
    """
    target = normalize_shell_name(target)
    if target != "noctalia":
        return False, "", f"Unknown target shell: {target} (must be 'noctalia')"

    executable = shutil.which("noctalia")
    if not executable:
        return False, "", "Executable 'noctalia' not found in PATH"
    return True, executable, ""


def find_pids(pattern: str) -> list[int]:
    """Find running process IDs matching pattern using pure Python /proc parsing."""
    pids = []
    proc_dir = Path("/proc")
    if not proc_dir.is_dir():
        return pids

    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline_file = entry / "cmdline"
            if not cmdline_file.is_file():
                continue
            raw = cmdline_file.read_bytes()
            cmd = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
            if pattern in cmd and os.getpid() != int(entry.name):
                pids.append(int(entry.name))
        except (PermissionError, ProcessLookupError, FileNotFoundError):
            continue
    return pids


def probe_running_shells() -> "list[Tuple[str, int]]":
    """Inventory running Noctalia shell instances."""
    instances: "list[Tuple[str, int]]" = []
    my_pids = {os.getpid()}

    for pid in sorted(set(find_pids("noctalia"))):
        if pid in my_pids:
            continue
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            args = [a.decode("utf-8", errors="ignore") for a in raw.split(b"\x00") if a]
            if not args:
                continue
            prog = Path(args[0]).name
            cmd = " ".join(args)
            if any(bad in cmd for bad in ["laxland shell", "test_shell", "pytest"]):
                continue
            if (prog == "noctalia" or args[0].endswith("/noctalia")) and "python" not in prog:
                if "greeter" not in cmd:
                    instances.append(("noctalia", pid))
        except Exception:
            continue
    return instances


def probe_running_shell() -> Tuple[str, Optional[int]]:
    """Determine currently active running shell process and primary PID."""
    instances = probe_running_shells()
    noctalia = [pid for name, pid in instances if name == "noctalia"]
    if noctalia:
        return "noctalia", noctalia[0]
    return "none", None


def _is_pid_zombie(pid: int) -> bool:
    """Return True if /proc/<pid>/stat reports the process as zombie or dead."""
    try:
        stat_txt = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    rparen = stat_txt.rfind(")")
    if rparen == -1:
        return False
    rest = stat_txt[rparen + 1:].lstrip()
    return bool(rest) and rest[0] in ("Z", "X")


def _reap_child(pid: int) -> bool:
    """Attempt a non-blocking waitpid on pid; True when reaped."""
    try:
        reaped, _ = os.waitpid(pid, os.WNOHANG)
        return reaped == pid
    except OSError:
        return False


def _pid_exited(pid: int) -> bool:
    """Return True once pid is gone, reaped as our child, or already a zombie."""
    if _reap_child(pid):
        return True

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False

    if _is_pid_zombie(pid):
        _reap_child(pid)
        return True
    return False


def stop_shell_process(shell_name: str, pid: Optional[int], bin_path: str = "", timeout: float = 2.5) -> bool:
    """Gracefully terminate a shell process with bounded timeout."""
    if not pid:
        return True

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except Exception:
        pass

    deadline = time.time() + timeout
    while time.time() < deadline:
        if _pid_exited(pid):
            return True
        time.sleep(0.1)

    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    except Exception:
        pass

    deadline = time.time() + 1.0
    while time.time() < deadline:
        if _pid_exited(pid):
            return True
        time.sleep(0.1)
    return False


def stop_all_shell_instances(shell_name: str = "noctalia", bin_path: str = "", timeout: float = 2.5) -> bool:
    """Stop every running instance of the given shell kind."""
    norm = normalize_shell_name(shell_name)
    clean = True
    for kind, pid in probe_running_shells():
        if kind != norm:
            continue
        if not stop_shell_process(kind, pid, bin_path, timeout=timeout):
            clean = False
    return clean


def shell_log_path(shell_name: str = "noctalia") -> Path:
    """Resolve the session log path for the given shell."""
    norm = normalize_shell_name(shell_name)
    state_base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    return state_base / "laxland" / f"{norm}-session.log"


def read_shell_log_tail(shell_name: str = "noctalia", max_lines: int = 8) -> "list[str]":
    """Return the last non-empty lines from a shell session log."""
    path = shell_log_path(shell_name)
    if not path.is_file():
        return []
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    except OSError:
        return []
    return lines[-max_lines:] if max_lines > 0 else []


def spawn_shell(shell_name: str, bin_path: str) -> subprocess.Popen:
    """Launch target shell in an independent session with logging."""
    log_path = shell_log_path(shell_name)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as log_file:
        return subprocess.Popen(
            [bin_path],
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
        )


def wait_shell_ready(shell_name: str, proc: subprocess.Popen, bin_path: str, timeout: float = 3.5) -> bool:
    """Poll for Noctalia readiness within bounded timeout."""
    if normalize_shell_name(shell_name) != "noctalia":
        return False
    argv, probe_timeout = [bin_path, "msg", "theme-mode-get"], 1.0
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = subprocess.run(argv, timeout=min(probe_timeout, remaining), capture_output=True, check=False)
            if result.returncode == 0:
                return time.monotonic() <= deadline
        except (OSError, subprocess.TimeoutExpired):
            pass
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.15, remaining))
    return False


def is_shell_locked(shell_name: str = "noctalia", bin_path: str = "") -> bool:
    """Check if the current session is locked."""
    if normalize_shell_name(shell_name) == "noctalia":
        try:
            res = subprocess.run(
                ["loginctl", "show-session", "self", "-p", "LockedHint"],
                timeout=0.5, capture_output=True, text=True, check=False,
            )
            if "LockedHint=yes" in res.stdout:
                return True
        except Exception:
            pass
    return False


@contextmanager
def _gateway_directory(path: Path, create: bool = False):
    """Pin each directory before descending or creating its child; never resolve a link."""
    path = path.absolute()
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open(path.anchor, flags)
    try:
        for name in path.parts[1:]:
            if name == "..":
                raise ValueError("Invalid compositor gateway path")
            try:
                child = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(name, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _atomic_sync_script(src: Path, dest: Path, *, create_parent: bool = True) -> None:
    """Install a regular gateway without reading through links or chmodding existing inodes."""
    read_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with _gateway_directory(src.parent) as parent:
            with os.fdopen(os.open(src.name, read_flags, dir_fd=parent), "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    return
                content = source.read()
        with _gateway_directory(dest.parent, create=create_parent) as parent:
            try:
                old = os.open(dest.name, read_flags, dir_fd=parent)
            except FileNotFoundError:
                pass
            else:
                with os.fdopen(old, "rb") as current:
                    mode = os.fstat(old).st_mode
                    if not stat.S_ISREG(mode) or (mode & stat.S_IXUSR and current.read() == content):
                        return
            tmp = f".{dest.name}.{secrets.token_hex(12)}"
            new = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            try:
                with os.fdopen(new, "wb") as out:
                    out.write(content)
                    os.fchmod(out.fileno(), 0o755)
                os.replace(tmp, dest.name, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                os.unlink(tmp, dir_fd=parent)
                raise
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT, errno.EISDIR):
            raise


def ensure_compositor_gateway_scripts() -> None:
    """Ensure central gateway scripts are deployed and backward-compatible across compositors."""
    from laxland.system.compositors import COMPOSITORS
    from laxland.system.env import get_env
    env = get_env()

    data_scripts_dir = Path(__file__).resolve().parent.parent / "data" / "scripts"
    if not data_scripts_dir.is_dir() and hasattr(env, "repo_dir"):
        data_scripts_dir = env.repo_dir / "laxland" / "data" / "scripts"

    central_dest_dir = env.config_dir / "laxland" / "scripts"

    gateway_scripts = ("session-shell.sh", "shell-action.sh")
    for script_name in gateway_scripts:
        src = data_scripts_dir / script_name
        dest = central_dest_dir / script_name
        _atomic_sync_script(src, dest)

    for comp in COMPOSITORS.values():
        if not comp.scripts_subpath:
            continue
        legacy_dir = env.config_dir / comp.scripts_subpath

        for script_name in gateway_scripts:
            central_script = central_dest_dir / script_name
            legacy_dest = legacy_dir / script_name
            _atomic_sync_script(central_script, legacy_dest, create_parent=False)


def _terminate_spawned_proc(proc) -> None:
    try:
        proc.terminate()
        time.sleep(0.2)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=1.0)
    except Exception:
        pass


def restart_shell(timeout: float = READY_TIMEOUT_COLD) -> Tuple[bool, str]:
    """Hard-restart the running Noctalia desktop shell."""
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False, "No graphical Wayland session active; nothing to restart"

    ok, target_bin, err = preflight_shell("noctalia")
    if not ok:
        return False, f"Preflight failed: {err}"

    if is_shell_locked("noctalia", target_bin):
        return False, "Cannot restart the shell while screen is locked (security invariant violated)"

    if not stop_all_shell_instances("noctalia", target_bin, timeout=2.5):
        return False, "Failed to stop every running noctalia instance; restart aborted"

    try:
        new_proc = spawn_shell("noctalia", target_bin)
    except Exception as exc:
        return False, f"Failed to spawn noctalia: {exc}"

    if not wait_shell_ready("noctalia", new_proc, target_bin, timeout=timeout):
        _terminate_spawned_proc(new_proc)
        stop_all_shell_instances("noctalia", target_bin, timeout=1.5)
        log_path = shell_log_path("noctalia")
        tail = read_shell_log_tail("noctalia", max_lines=5)
        tail_note = f" Last log: {' | '.join(tail)}" if tail else ""
        return False, (
            f"noctalia failed the {timeout:.1f}s readiness probe and was stopped again. "
            f"See {log_path}.{tail_note}"
        )

    return True, f"noctalia restarted (PID: {new_proc.pid})"
