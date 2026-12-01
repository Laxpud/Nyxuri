"""Small XDG path helper used by Nyxuri Shell source-tree utility scripts."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class NyxuriPaths:
    home: Path
    config_home: Path
    data_home: Path
    state_home: Path
    cache_home: Path
    runtime_home: Path

    @classmethod
    def from_environment(cls) -> "NyxuriPaths":
        home = Path(os.environ.get("HOME") or str(Path.home()))
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
        state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local/state")
        cache = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache")
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or cache / "nyxuri/runtime")
        return cls(
            home=home,
            config_home=Path(os.environ.get("NYXURI_SHELL_CONFIG_HOME") or config / "nyxuri"),
            data_home=Path(os.environ.get("NYXURI_SHELL_DATA_HOME") or data / "nyxuri"),
            state_home=Path(os.environ.get("NYXURI_SHELL_STATE_HOME") or state / "nyxuri"),
            cache_home=Path(os.environ.get("NYXURI_SHELL_CACHE_HOME") or cache / "nyxuri"),
            runtime_home=Path(os.environ.get("NYXURI_SHELL_RUNTIME_HOME") or runtime / "nyxuri"),
        )


__all__ = ["NyxuriPaths"]
