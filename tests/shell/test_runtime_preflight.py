"""Exercise shell preflight at the wrapper and private probe process boundaries."""

import os
import runpy
import signal
import subprocess
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from nyxuri.system import shell
from tests.utils import TempEnv


class RuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv())
        self.tree = self.env.home / "shell tree"
        self.tree.mkdir()
        self.entry = self.tree / "nyxuri-shell"
        self.entry.touch(mode=0o755)
        self.runtime = self.env.home / "private qs"
        self.runtime.touch(mode=0o755)
        (self.tree / "shell.qml").write_text('import QtQuick\nimport Root.Module\nimport qs\nimport qs.services\n')

    def test_offscreen_probe_loads_current_layers_and_requires_completion(self):
        for layer in ("commons", "services", "plugins", "ui"):
            module = self.tree / layer / "Module.qml"
            module.parent.mkdir()
            module.write_text(f'import Example.{layer} 1.0 as Probe\nimport "local.js" as Local\n')
        for inert in ("tests", "vendor"):
            nested = self.tree / "plugins" / inert
            nested.mkdir()
            (nested / "Fixture.qml").write_text("import Never.Installed")
        (self.tree / "ui/tst_probe.qml").write_text("import Never.Installed")
        proc = MagicMock(pid=321)
        roots = []

        def spawn(argv, *, env, cwd, stdout, stderr, start_new_session):
            root = cwd
            roots.append(root)
            self.assertEqual(argv, [str(self.runtime), "-p", str(root)])
            self.assertTrue(start_new_session)
            self.assertEqual(stderr, subprocess.STDOUT)
            for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                        "XDG_RUNTIME_DIR", "TMPDIR", "QML_DISK_CACHE_PATH"):
                self.assertTrue(Path(env[key]).is_relative_to(root), key)
            for key in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS"):
                self.assertTrue(env[key].startswith(f"unix:path={root}/"), key)
            for key in ("WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET"):
                self.assertNotIn(key, env)
            self.assertEqual(env["QT_QPA_PLATFORM"], "offscreen")
            self.assertEqual(env["QT_QUICK_BACKEND"], "software")
            self.assertEqual(Path(env["XDG_RUNTIME_DIR"]).stat().st_mode & 0o777, 0o700)
            for key in ("QML_IMPORT_PATH", "QML2_IMPORT_PATH"):
                self.assertEqual(env[key], "/mock/imports:" + str(self.tree / "ui/shapes"))
            source = (root / "shell.qml").read_text()
            imports = {line for line in source.splitlines() if line.startswith("import ")}
            self.assertEqual(imports, {"import QtQuick", "import Quickshell", "import Quickshell.Io", "import Root.Module"}
                             | {f"import Example.{layer} 1.0" for layer in ("commons", "services", "plugins", "ui")})
            marker = root / "probe.ready"
            self.assertIn(f'path: "{marker}"', source)
            self.assertIn(f'Component.onCompleted: ready.setText("{shell._PROBE_MARKER}")', source)
            if len(roots) == 1:
                marker.write_text(shell._PROBE_MARKER)
            else:
                # Logs can echo the source even when QML never instantiated it.
                stdout.write(shell._PROBE_MARKER.encode())
                stdout.flush()
            return proc

        resolved = subprocess.CompletedProcess([], 0, str(self.runtime) + "\n", "")
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-live", "DISPLAY": ":1", "NIRI_SOCKET": "live",
                                     "QML_IMPORT_PATH": "/mock/imports", "QML2_IMPORT_PATH": "/mock/imports",
                                     "QML_DISK_CACHE_PATH": "/live/cache"}), \
             patch.object(shell.subprocess, "run", return_value=resolved) as wrapper, \
             patch.object(shell.subprocess, "Popen", side_effect=spawn), patch.object(shell.os, "waitid") as waitid, \
             patch.object(shell.os, "killpg") as kill:
            self.assertEqual(shell.preflight_shell("custom", str(self.entry)), (True, str(self.entry), ""))
            ok, _, reason = shell.preflight_shell("custom", str(self.entry))
            self.assertFalse(ok)
            self.assertIn("did not become ready", reason)
        self.assertEqual([c.args[0] for c in wrapper.call_args_list], [[str(self.entry), "--runtime-path"]] * 2)
        self.assertEqual(kill.call_args_list, [call(321, signal.SIGTERM), call(321, signal.SIGKILL)] * 2)
        waitid.assert_called_with(os.P_PID, 321, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        self.assertTrue(all(c.kwargs["timeout"] <= 1 for c in proc.wait.call_args_list))
        self.assertFalse(any(root.exists() for root in roots))

    def test_runtime_resolution_failure_leaves_active_shell_untouched(self):
        missing = subprocess.CompletedProcess([], 127, "", "Quickshell is missing")
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-active"}), \
             patch.object(shell.subprocess, "run", return_value=missing) as wrapper, \
             patch.object(shell, "probe_running_shells") as inventory, \
             patch.object(shell, "stop_shell_process") as stop, patch.object(shell, "set_shell") as record:
            ok, message = shell.hot_switch_shell("nyxuri-shell", str(self.entry))
        self.assertFalse(ok)
        self.assertIn("Quickshell is missing", message)
        self.assertEqual(wrapper.call_args.args[0], [str(self.entry), "--runtime-path"])
        inventory.assert_not_called()
        stop.assert_not_called()
        record.assert_not_called()

    def test_readiness_ipc_and_sleep_share_one_monotonic_deadline(self):
        proc = MagicMock()
        proc.poll.return_value = None
        now = 10.0
        def run(argv, **kwargs):
            nonlocal now
            self.assertEqual(argv, [str(self.entry), "--check-ready"])
            self.assertAlmostEqual(kwargs["timeout"], 0.2)
            now += 0.18
            return subprocess.CompletedProcess(argv, 1)
        def sleep(seconds):
            nonlocal now
            self.assertAlmostEqual(seconds, 0.02)
            now += seconds
        with patch.object(shell.time, "monotonic", side_effect=lambda: now), \
             patch.object(shell.subprocess, "run", side_effect=run), patch.object(shell.time, "sleep", side_effect=sleep):
            self.assertIs(shell.wait_shell_ready("custom", proc, str(self.entry), timeout=0.2), False)
        self.assertAlmostEqual(now, 10.2)

    def test_empty_xdg_and_shell_overrides_use_home_defaults(self):
        # Discovery imports tests/shell as `shell`; load the script by its actual path.
        helper = Path(__file__).resolve().parents[2] / "shell/scripts/lib/nyxuri_paths.py"
        NyxuriPaths = runpy.run_path(str(helper))["NyxuriPaths"]
        empty = dict.fromkeys(("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
                               "NYXURI_SHELL_CONFIG_HOME", "NYXURI_SHELL_DATA_HOME", "NYXURI_SHELL_CACHE_HOME",
                               "NYXURI_SHELL_STATE_HOME", "NYXURI_SHELL_RUNTIME_HOME"), "")
        with patch.dict(os.environ, empty):
            paths = NyxuriPaths.from_environment()
        home = self.env.home
        self.assertEqual(paths, NyxuriPaths(home, home / ".config/nyxuri", home / ".local/share/nyxuri",
                                            home / ".local/state/nyxuri", home / ".cache/nyxuri",
                                            home / ".cache/nyxuri/runtime/nyxuri"))
