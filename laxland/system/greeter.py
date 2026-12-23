"""Inspect Ubuntu's package-owned greeter without changing its configuration or data."""
import os
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path

UBUNTU_GREETER_CONFIG = Path("/etc/greetd/noctalia-greeter.toml")
SESSION = Path("/usr/bin/noctalia-greeter-session")
DISPLAY_MANAGER = Path("/etc/systemd/system/display-manager.service")


def read_root_file(path: Path) -> tuple[bool, str | None]:
    """An unprivileged existence check cannot distinguish a missing rule from a private rules.d."""
    script = (
        "import os, stat, sys\n"
        "try:\n"
        "    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)\n"
        "except FileNotFoundError:\n"
        "    sys.exit(3)\n"
        "with os.fdopen(fd, encoding='utf-8') as f:\n"
        "    if not stat.S_ISREG(os.fstat(fd).st_mode): sys.exit(1)\n"
        "    sys.stdout.write(f.read())\n"
    )
    try:
        result = subprocess.run(["sudo", "/usr/bin/python3", "-I", "-c", script, str(path)],
                                capture_output=True, text=True, check=False)
    except (OSError, UnicodeError):
        return False, None
    return result.returncode in (0, 3), result.stdout if result.returncode == 0 else None


def ubuntu_display_manager() -> str | None:
    """Resolve the actual boot selection; a static gdm3 alias can appear enabled even under greetd."""
    try:
        mode = DISPLAY_MANAGER.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISLNK(mode):
        raise ValueError(f"Not a service symlink: {DISPLAY_MANAGER}")
    service = DISPLAY_MANAGER.resolve(strict=True)
    if service.suffix != ".service" or not service.is_file():
        raise ValueError(f"Not a service file: {service}")
    return service.stem


def ubuntu_greeter_error() -> str | None:
    """Validate both the packaged session and the effective service after all systemd overrides."""
    try:
        session = tomllib.loads(UBUNTU_GREETER_CONFIG.read_text())["default_session"]
        argv = shlex.split(session["command"])
        if not argv or argv[0] != str(SESSION) or session["user"] != "_greetd":
            return f"{UBUNTU_GREETER_CONFIG}: expected {SESSION} as _greetd"
        if pwd.getpwnam("_greetd").pw_uid <= 0:
            return "_greetd must be an unprivileged account"
        st = SESSION.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022 or not os.access(SESSION, os.X_OK):
            return f"Not a trusted executable: {SESSION}"
        result = subprocess.run(["systemctl", "show", "greetd", "--property=ExecStart", "--value"],
                                capture_output=True, text=True, check=True, timeout=10)
        commands = re.findall(r"\bpath=(\S+)\s*;\s*argv\[\]=(.*?)\s*;", result.stdout)
        exe, args = commands[0] if len(commands) == 1 else ("", "")
        argv = shlex.split(args)
        if exe not in ("/usr/bin/greetd", "/usr/sbin/greetd", "/sbin/greetd", "/bin/greetd"):
            return "Cannot verify greetd ExecStart executable"
        if not argv or Path(argv[0]).name != "greetd" or argv[1:] not in (
            ["--config", str(UBUNTU_GREETER_CONFIG)], [f"--config={UBUNTU_GREETER_CONFIG}"]
        ):
            return f"greetd ExecStart must use --config {UBUNTU_GREETER_CONFIG}"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        return str(exc)
    return None


def restorecon_paths(*paths: Path) -> bool:
    """Relabel explicitly installed system files on SELinux hosts; other hosts need no action."""
    # sudo must not run a binary selected from the invoking user's PATH.
    tool = shutil.which("restorecon", path="/usr/sbin:/sbin:/usr/bin:/bin")
    if not tool or not paths:
        return True
    try:
        result = subprocess.run(["sudo", tool, "--", *map(str, paths)], check=False)
    except OSError:
        return False
    return result.returncode == 0
