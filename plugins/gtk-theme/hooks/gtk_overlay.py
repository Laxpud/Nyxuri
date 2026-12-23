"""Manage the Noctalia drop-in that routes GTK3/GTK4 templates to personal overrides."""
from contextlib import suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import tomllib

HOOKS = Path(__file__).resolve().parent
HOME = Path.home()
ROOT = HOME / ".local/state/laxland/gtk/gtk-theme"
STATE = ROOT / "state.json"
LOCK = ROOT / "lock"
TEMPLATES = HOME / ".config/laxland/templates/gtk-theme"
NOCTALIA = HOME / ".config/noctalia"
FRAGMENT = NOCTALIA / "zz-laxland-gtk-theme.toml"


def _regular(path: Path) -> bool:
    return path.resolve() == path and path.is_file()


def _sha256(path: Path) -> str | None:
    if path.parent.resolve() != path.parent:
        return "foreign"
    if path.is_symlink():
        return "foreign"
    if path.is_file():
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    return "foreign" if path.exists() else None


def _atomic_write(path: Path, data: bytes, mode: int = 0o644) -> None:
    if path.parent.resolve() != path.parent:
        raise OSError(f"Symlink in output path: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), mode)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _live_home() -> bool:
    try:
        return HOME.resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError):
        return False


def _daemon_running(proc: Path = Path("/proc")) -> bool:
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != os.getuid() or (entry / "exe").readlink().name != "noctalia":
                continue
            argv = (entry / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
            if argv and argv[0].rsplit(b"/", 1)[-1] == b"noctalia":
                if len(argv) == 1 or argv[1] in (b"--daemon", b"daemon"):
                    return True
        except OSError:
            continue
    return False


def _reload_noctalia() -> None:
    if not (_live_home() and shutil.which("noctalia") and _daemon_running()):
        return
    for action, timeout in (("config-reload", 15), ("templates-apply", 30)):
        try:
            subprocess.run(["noctalia", "msg", action], check=True, timeout=timeout)
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"[!] Noctalia IPC unavailable: {exc}", file=sys.stderr)
            break


def _noctalia_ready() -> bool:
    if NOCTALIA.resolve() != NOCTALIA or not NOCTALIA.is_dir():
        return False
    configs = [p for p in NOCTALIA.glob("*.toml") if p != FRAGMENT and _regular(p)]
    if not configs:
        return False
    sys.path.insert(0, str(HOOKS.parents[2]))
    from laxland.state.store import get_plugin

    if (get_plugin("noctalia") or {}).get("state") == "disabled":
        return False
    for path in configs:
        with path.open("rb") as f:
            try:
                data = tomllib.load(f)
                if data.get("include", {}).get("autoload") is False:
                    return False
            except (ValueError, AttributeError, TypeError):
                print(f"[!] Cannot safely register GTK template alongside {path}", file=sys.stderr)
                return False
    return True


def _fragment_body() -> bytes:
    gtk3_in = json.dumps(str(TEMPLATES / "gtk-3.0.css"), ensure_ascii=False)
    gtk3_out = json.dumps(str(HOME / ".config/gtk-3.0/gtk.css"), ensure_ascii=False)
    gtk4_in = json.dumps(str(TEMPLATES / "gtk-4.0.css"), ensure_ascii=False)
    gtk4_out = json.dumps(str(HOME / ".config/gtk-4.0/gtk.css"), ensure_ascii=False)
    text = (
        "# Managed by Laxland gtk-theme: route GTK3/GTK4 templates to personal color-only overrides.\n"
        "[theme.templates.user.laxland_gtk3]\n"
        "index = 3\n"
        f"input_path = {gtk3_in}\n"
        f"output_path = {gtk3_out}\n"
        "\n"
        "[theme.templates.user.laxland_gtk4]\n"
        "index = 4\n"
        f"input_path = {gtk4_in}\n"
        f"output_path = {gtk4_out}\n"
    )
    return text.encode("utf-8")


def _load_receipt() -> dict:
    if not _regular(STATE):
        return {}
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def activate() -> None:
    """Publish the Noctalia drop-in and ask the live daemon to re-render GTK CSS."""
    if not (_regular(TEMPLATES / "gtk-3.0.css") and _regular(TEMPLATES / "gtk-4.0.css")):
        print(f"[!] Personal GTK templates missing under {TEMPLATES}", file=sys.stderr)
        return
    if not _noctalia_ready():
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        receipt = _load_receipt()
        current = _sha256(FRAGMENT)
        if current is not None and current != receipt.get("fragment"):
            print(f"[!] Preserved foreign Noctalia drop-in: {FRAGMENT}", file=sys.stderr)
            return
        body = _fragment_body()
        _atomic_write(FRAGMENT, body, 0o644)
        receipt["fragment"] = _sha256(FRAGMENT)
        _atomic_write(STATE, json.dumps(receipt, indent=2).encode("utf-8"), 0o600)
    _reload_noctalia()


def deactivate() -> None:
    """Withdraw our Noctalia drop-in if unmodified and restore upstream GTK rendering."""
    if not ROOT.is_dir():
        return
    removed = False
    with LOCK.open("a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        receipt = _load_receipt()
        expected = receipt.get("fragment")
        current = _sha256(FRAGMENT)
        if expected and current == expected:
            FRAGMENT.unlink(missing_ok=True)
            removed = True
        STATE.unlink(missing_ok=True)
    LOCK.unlink(missing_ok=True)
    with suppress(OSError):
        ROOT.rmdir()
    if removed:
        _reload_noctalia()
