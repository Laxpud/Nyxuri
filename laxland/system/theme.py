"""Desktop theme synchronization without a shell-script dependency.

Propagation order: Noctalia IPC (when its daemon answers), then system-level
sync only. Toggles are absolute: read the owning shell's mode once, invert
locally, set the absolute value — never blind-toggle plus sleep-and-read-back.
Every child call captures stderr so a dead daemon can never leak a raw
``error:`` line into interactive output; the final summary line states the
channel that received the change.
"""

import configparser
import fcntl
import os
import shutil
import signal
import sys
from pathlib import Path

from laxland.system.env import get_env, get_env_var, timed_run


def _mode_from_system() -> str:
    if shutil.which("noctalia"):
        res = timed_run(["noctalia", "msg", "theme-mode-get"], 3, capture_output=True, text=True, check=False)
        if res is not None and res.returncode == 0:
            val = res.stdout.strip()
            if val in ("dark", "light"):
                return val

    if shutil.which("gsettings"):
        res = timed_run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], 5, capture_output=True, text=True, check=False)
        if res is not None and res.returncode == 0:
            out = res.stdout.lower()
            if "prefer-light" in out:
                return "light"
            if "prefer-dark" in out:
                return "dark"
    return get_env_var("DEFAULT_MODE", "dark")


def _write_ini(path: Path, key: str, value: str) -> None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if path.is_file():
        try:
            parser.read(path, encoding="utf-8")
        except (configparser.Error, UnicodeDecodeError) as exc:
            print(f"[!] settings.ini unreadable ({exc}); rewriting from scratch: {path}", file=sys.stderr)
            try:
                shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
            except OSError:
                pass
            parser = configparser.ConfigParser(interpolation=None)
            parser.optionxform = str
    if not parser.has_section("Settings"):
        parser.add_section("Settings")
    parser.set("Settings", key, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        parser.write(handle)
    os.replace(tmp, path)


def _noctalia_set(mode: str) -> bool:
    """Hand an absolute mode to Noctalia; False when it cannot answer."""
    if not shutil.which("noctalia"):
        return False
    res = timed_run(["noctalia", "msg", "theme-mode-set", mode], 3, capture_output=True, text=True, check=False)
    return res is not None and res.returncode == 0


def _noctalia_toggle() -> "str | None":
    """Toggle Noctalia by absolute set; returns the landed mode, or None."""
    if not shutil.which("noctalia"):
        return None
    res = timed_run(["noctalia", "msg", "theme-mode-get"], 3, capture_output=True, text=True, check=False)
    if res is None or res.returncode != 0:
        return None
    current = res.stdout.strip()
    if current not in ("dark", "light"):
        return None
    target = "light" if current == "dark" else "dark"
    return target if _noctalia_set(target) else None


def _propagate(mode: str, toggle: bool) -> "tuple[str, str | None]":
    """Hand the mode change to Noctalia when reachable.

    Returns ``(channel, landed_mode)``: ("noctalia" or "none") and the landed
    mode (or None when toggle fell back to local flip).
    """
    if toggle:
        landed = _noctalia_toggle()
        if landed is not None:
            return "noctalia", landed
        return "none", None
    if _noctalia_set(mode):
        return "noctalia", mode
    return "none", mode


def _reload_kitty(proc: Path = Path("/proc")) -> None:
    """Pin each process before inspection so PID reuse cannot redirect SIGUSR1."""
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        return
    mask = 1 << (signal.SIGUSR1 - 1)
    for entry in proc.glob("[0-9]*"):
        try:
            if entry.stat().st_uid != os.getuid() or (entry / "comm").read_bytes().strip() != b"kitty":
                continue
            fd = os.pidfd_open(int(entry.name))
            try:
                if entry.stat().st_uid != os.getuid() or (entry / "exe").readlink().name != "kitty":
                    continue
                argv = (entry / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
                if argv[0].rsplit(b"/", 1)[-1] != b"kitty" or any(
                    arg.startswith((b"+", b"@")) or arg in (b"--help", b"--version") for arg in argv[1:]
                ):
                    continue
                status = (entry / "status").read_text().splitlines()
                if any(line.startswith(("SigCgt:", "SigBlk:")) and int(line.split()[1], 16) & mask for line in status):
                    signal.pidfd_send_signal(fd, signal.SIGUSR1)
            finally:
                os.close(fd)
        except (OSError, ValueError):
            continue


def _reload_compositor(comp, timeout: int = 3) -> bool:
    if comp and comp.reload_argv and shutil.which(comp.reload_argv[0]):
        res = timed_run(list(comp.reload_argv), timeout, capture_output=True, text=True, check=False)
        return res is not None and res.returncode == 0
    return False


def _sync_glow_layout(current: str) -> None:
    """Swap the fixed-glow niri layout for the active mode, then reload niri."""
    from laxland.system.compositors import detect_preferred_wm
    if detect_preferred_wm() != "niri":
        return

    env = get_env()
    try:
        from laxland.deploy.forms import read_active_form
        if read_active_form("niri") != "glow":
            return
    except Exception:
        return
    niri_dir = env.config_dir / "niri"
    source = niri_dir / f"layout-{current}.kdl"
    dest = niri_dir / "layout.kdl"
    if not source.is_file():
        return
    if dest.is_file() and dest.read_bytes() == source.read_bytes():
        return
    tmp = dest.with_name(f".layout.kdl.{os.getpid()}.tmp")
    tmp.write_bytes(source.read_bytes())
    os.replace(tmp, dest)


def status() -> int:
    scheme = "unknown"
    if shutil.which("gsettings"):
        res = timed_run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], 5, capture_output=True, text=True, check=False)
        if res is not None and res.returncode == 0:
            scheme = res.stdout.strip().strip("'") or "unknown"
    noctalia_mode = "unknown"
    if shutil.which("noctalia"):
        res = timed_run(["noctalia", "msg", "theme-mode-get"], 5, capture_output=True, text=True, check=False)
        if res is not None and res.returncode == 0:
            noctalia_mode = res.stdout.strip() or "unknown"
    print(f"Current Scheme: {scheme} | Noctalia Mode: {noctalia_mode}")
    return 0


def sync(mode: str = "sync") -> int:
    env = get_env()
    lock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"laxland-{os.getuid()}-theme-sync.lock"
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock_handle = lock.open("w")
    except OSError:
        try:
            lock = env.state_dir / "theme-sync.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock_handle = lock.open("w")
        except OSError:
            lock_handle = open(os.devnull, "w")
    with lock_handle as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0

        channel = "none"
        current: str
        if mode == "toggle":
            channel, landed = _propagate("", True)
            if landed in ("dark", "light"):
                current = landed
            else:
                current = _mode_from_system()
                current = "light" if current == "dark" else "dark"
        elif mode in ("dark", "light"):
            current = mode
            channel, _ = _propagate(mode, False)
        else:
            current = _mode_from_system()
        current = "light" if current == "light" else "dark"
        dark = current == "dark"
        scheme_val = "prefer-dark" if dark else "prefer-light"
        gtk = get_env_var("GTK_THEME_DARK" if dark else "GTK_THEME_LIGHT", "adw-gtk3-dark" if dark else "adw-gtk3")
        if shutil.which("gsettings"):
            timed_run(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", scheme_val], 5, check=False, capture_output=True)
            timed_run(["gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", gtk], 5, check=False, capture_output=True)
        for version in ("gtk-3.0", "gtk-4.0"):
            path = env.config_dir / version / "settings.ini"
            _write_ini(path, "gtk-application-prefer-dark-theme", "true" if dark else "false")
            _write_ini(path, "gtk-theme-name", gtk)

        kvantum = get_env_var("KVANTUM_DARK" if dark else "KVANTUM_LIGHT",
                                 "KvLibadwaitaDark" if dark else "KvLibadwaita")
        kvantum_config = env.config_dir / "Kvantum" / "kvantum.kvconfig"
        if kvantum and ((Path("/usr/share/Kvantum") / kvantum).is_dir() or (env.config_dir / "Kvantum" / kvantum).is_dir()):
            _write_ini(kvantum_config, "theme", kvantum)

        _sync_glow_layout(current)

        from laxland.system.compositors import detect_preferred_wm, get_compositor
        active_comp = get_compositor(detect_preferred_wm())
        _reload_compositor(active_comp, timeout=2)
        _reload_kitty()

        from laxland.system import ask as _ask
        if (sys.stdout.isatty() or not _ask.owns_tty()) and mode != "sync":
            channel_label = {"noctalia": "shell: noctalia",
                             "none": "shell: none running"}.get(channel, channel)
            print(f"Theme synced to: {current} (Scheme: {scheme_val}, GTK: {gtk}, {channel_label})")
        return 0
