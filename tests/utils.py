"""Shared test utilities: environment isolation, temp HOME, subprocess mocks.

Design principle: tests must NEVER touch the real ~/.config, ~/.local, or ~/.cache.
All Environment access is patched to point at a temp directory for the entire test.
"""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import laxland.system.env as core


class TempEnv:
    """Context manager that fully isolates the Laxland Environment to a temp HOME.

    Patches core._ENV, os.environ["HOME"], and get_env() so that every module
    that calls get_env() gets the temp environment — not the real one.
    """

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self._old_env = {}
        self._patcher = None
        self._theme_run_patcher = None

    def __enter__(self):
        home = self.home
        # Create directory skeleton
        (home / ".config").mkdir(parents=True, exist_ok=True)
        (home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
        (home / ".local" / "state" / "laxland").mkdir(parents=True, exist_ok=True)
        (home / ".local" / "share" / "laxland" / "plugins").mkdir(parents=True, exist_ok=True)
        (home / ".cache").mkdir(parents=True, exist_ok=True)
        (home / "Pictures").mkdir(parents=True, exist_ok=True)

        # Save and override environment variables
        for key in ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "WAYLAND_DISPLAY", "LAXLAND_TEST_MODE"):
            self._old_env[key] = os.environ.get(key)
        os.environ.pop("WAYLAND_DISPLAY", None)
        os.environ["HOME"] = str(home)
        os.environ["XDG_STATE_HOME"] = str(home / ".local" / "state")
        os.environ["XDG_CONFIG_HOME"] = str(home / ".config")
        os.environ["XDG_DATA_HOME"] = str(home / ".local" / "share")
        os.environ["XDG_CACHE_HOME"] = str(home / ".cache")
        os.environ["LAXLAND_TEST_MODE"] = "1"

        # Default sandbox protections: intercept external host-mutating runners
        import subprocess
        self._theme_run_patcher = patch(
            "laxland.system.theme.timed_run",
            return_value=subprocess.CompletedProcess([], 0, "", "")
        )
        self._theme_run_patcher.start()
        self._kitty_patch = patch("laxland.system.theme._reload_kitty", create=True)
        self._kitty_patch.start()
        self._reload_patch = patch("laxland.deploy.forms.timed_run", return_value=subprocess.CompletedProcess([], 0))
        self._reload_patch.start()

        # Existing package fixtures model Arch; never select a manager from the test host.
        self.release = home / "os-release"
        self.release.write_text("ID=arch\n", encoding="utf-8")
        self._release_patch = patch("laxland.system.platform._OS_RELEASE", self.release)
        self._release_patch.start()

        # Reset cached Environment so next get_env() picks up new HOME
        core._ENV = None
        # Reset module-level caches that leak across tests (isolation, §9).
        # _PICS_DIR_CACHE especially: get_pics_dir() otherwise returns a path
        # from a previously-deleted temp HOME, breaking wallpaper assertions.
        core._PICS_DIR_CACHE = None
        core._XDG_DIR_CACHE.clear()
        import laxland.deploy.deploy as _deploy_core
        import laxland.deploy.manifest as _deploy_manifest
        _deploy_core._CONFIG_ITEMS_CACHE = []
        _deploy_manifest._MANIFEST_CACHE = None

        # Build the Environment with temp HOME, then force repo mode
        env = core.get_env()
        env.run_mode = "repo"
        env.mode_label = "Local Path"
        env.repo_dir = Path(__file__).resolve().parent.parent
        env.plugins_src = env.repo_dir / "plugins"
        self.env = env

        return self

    def __exit__(self, *exc):
        self._reload_patch.stop()
        self._kitty_patch.stop()
        self._release_patch.stop()
        if self._theme_run_patcher:
            self._theme_run_patcher.stop()
        # Restore environment variables
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        # Reset cached Environment and module caches so subsequent tests never
        # see synthetic temp-dir state or deleted temp paths.
        core._ENV = None
        core._PICS_DIR_CACHE = None
        core._XDG_DIR_CACHE.clear()
        import laxland.deploy.deploy as _deploy_core
        import laxland.deploy.manifest as _deploy_manifest
        _deploy_core._CONFIG_ITEMS_CACHE = []
        _deploy_manifest._MANIFEST_CACHE = None
        self._tmp.cleanup()
        return False
