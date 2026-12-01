#!/usr/bin/env python3
"""仅在 Niri 会话内同步 D-Bus/systemd 的 DCONF_PROFILE，退出时恢复原会话环境。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PROFILE = str(ROOT / "profile")
DEFAULT_PROFILE = str(ROOT / "default-profile")


def _state_file() -> Path | None:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir:
        return None
    return Path(runtime_dir) / "nyxuri-laxpud-icons-env.json"


def _run(*args: str) -> str:
    """执行会话环境同步命令；失败直接抛出供 systemd 记录状态。"""
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout


def activate() -> None:
    """记录原 DCONF_PROFILE 并向 systemd 与 D-Bus 激活环境发布 Niri 专用 profile。"""
    if not (shutil.which("systemctl") and shutil.which("dbus-update-activation-environment")):
        return
    state = _state_file()
    # 1. 只在首次激活时记录原值，避免重复启动覆盖最初的恢复基线。
    if state is not None and not state.exists():
        environment = _run("systemctl", "--user", "show-environment").splitlines()
        previous = next(
            (line.partition("=")[2] for line in environment if line.startswith("DCONF_PROFILE=")),
            None,
        )
        with state.open("x", encoding="utf-8") as output:
            os.chmod(state, 0o600)
            json.dump({"previous_profile": previous}, output)
    # 2. 同步给 systemd --user 与 D-Bus 激活环境，使 portal 和按需启动的 GTK 应用一致生效。
    _run("dbus-update-activation-environment", "--systemd", f"DCONF_PROFILE={PROFILE}")


def deactivate() -> None:
    """退出 Niri 会话时撤回 DCONF_PROFILE，避免污染随后登录的 GNOME/KDE 会话。"""
    if not (shutil.which("systemctl") and shutil.which("dbus-update-activation-environment")):
        return
    state = _state_file()
    if state is None or not state.exists():
        return
    previous = json.loads(state.read_text(encoding="utf-8")).get("previous_profile")
    # D-Bus 没有删除激活变量的接口：原变量未设置时回退到等价于普通用户的 default-profile，
    # systemd --user 环境则直接 unset 还原。
    fallback = previous if previous is not None else DEFAULT_PROFILE
    _run("dbus-update-activation-environment", "--systemd", f"DCONF_PROFILE={fallback}")
    if previous is None:
        _run("systemctl", "--user", "unset-environment", "DCONF_PROFILE")
    state.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["activate"]:
        activate()
    elif sys.argv[1:] == ["deactivate"]:
        deactivate()
    else:
        raise SystemExit("Usage: session-env.py {activate|deactivate}")
