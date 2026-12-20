"""Regression tests for upstream defects fixed during the bug-hunt rounds.

Each test reproduces a concrete failure that shipped in v4.0.0-alpha.1 and
asserts the corrected behavior, so the defect cannot silently return.
"""

import contextlib
import io
import json
import os
import re
import posixpath
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.utils import TempEnv


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


class TestShellModuleImports(unittest.TestCase):

    def _shell(self):
        return Path(__file__).resolve().parents[2] / "shell"

    def test_card_layout_namespaces_in_a_real_qml_engine(self):
        import shutil
        runner = Path("/usr/lib/qt6/bin/qmltestrunner")
        if not runner.is_file():
            self.skipTest("Qt 6 QML test runner unavailable")
        with TempEnv() as isolated:
            root = isolated.home
            for relative in ("commons/cards", "plugins/desktopcards"):
                target = root / relative
                target.mkdir(parents=True)
                for script in (self._shell() / relative).glob("*.js"):
                    shutil.copyfile(script, target / script.name)
            (root / "tst_cards.qml").write_text('''import QtQuick
import QtTest
import "commons/cards/SystemCardGeometry.js" as Geometry
import "commons/cards/SystemCardState.js" as State
import "commons/cards/SystemCardGridLayout.js" as Layout
import "plugins/desktopcards/DesktopCardLayout.js" as Desktop
TestCase {
    name: "CardModules"
    function test_namespaces() {
        const ids = State.activeSidebarIds(State.defaultState());
        verify(ids.length > 0);
        verify(State.validDesktopLayoutMode("leastBusy"));
        const layout = Layout.defaultLayout(ids);
        verify(Layout.validateLayout(layout, ids));
        compare(layout[0].width, Geometry.widthFor(ids[0]));
        compare(Desktop.snapPoint(9, 9, 20, 20, 100, 100).x, 8);
        const cards = [{id: ids[0], width: 100, height: 100}];
        compare(Desktop.solveScreen(cards, 1000, 800, "screenCenter").length, 1);
    }
}
''')
            runtime = root / "qt-runtime"
            runtime.mkdir(mode=0o700)
            argv = [str(runner), "-input", str(root / "tst_cards.qml")]
            qt_env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                          XDG_RUNTIME_DIR=str(runtime), QML_DISK_CACHE_PATH=str(root / "qt-cache"),
                          DBUS_SESSION_BUS_ADDRESS=f"unix:path={runtime}/no-bus")
            with patch("subprocess.run", wraps=subprocess.run) as run:
                result = subprocess.run(argv, cwd=root, env=qt_env, text=True, capture_output=True, timeout=10)
            self.assertEqual(run.call_args.args[0], argv)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_files_declaring_desktop_action_import_quickshell(self):
        offenders = []
        for path in sorted(self._shell().rglob("*.qml")):
            source = path.read_text(encoding="utf-8")
            if "property DesktopAction" not in source:
                continue
            if not any(line.startswith("import Quickshell") for line in source.splitlines()):
                offenders.append(str(path.relative_to(self._shell())))
        self.assertEqual(offenders, [])

class TestDisabledOutputDetection(unittest.TestCase):

    def _service(self):
        return (Path(__file__).resolve().parents[2] / "shell" / "commons"
                / "CompositorModel.js")

    def test_enabled_state_is_derived_from_the_logical_output(self):
        source = self._service().read_text(encoding="utf-8")
        self.assertIn("enabled: !!out.logical,", source)
        self.assertNotIn("out.disabled", source)

class TestDockInirStructure(unittest.TestCase):
    """Refreshed iNiR-based Dock stays free of Qt5Compat, direct Niri dialects, and legacy tooltips."""

    def _dock_dir(self):
        return Path(__file__).resolve().parents[2] / "shell" / "plugins" / "dock"

    def test_dock_qml_files_follow_nyxuri_invariants(self):
        dock_dir = self._dock_dir()
        qml_files = sorted(dock_dir.glob("*.qml"))
        self.assertTrue(qml_files, "shell/plugins/dock must contain QML files")
        for qml_file in qml_files:
            content = qml_file.read_text(encoding="utf-8")
            self.assertNotIn("Qt5Compat.GraphicalEffects", content, qml_file.name)
            self.assertNotIn("NiriService", content, qml_file.name)
            self.assertNotIn("Clavis.Niri", content, qml_file.name)
            self.assertNotRegex(content, r"\b(?:M3ToolTip|StyledToolTip)\s*\{", qml_file.name)

    def test_dock_uses_compositor_driver(self):
        dock_dir = self._dock_dir()
        for name in ("DockService.qml", "DockSurface.qml"):
            content = (dock_dir / name).read_text(encoding="utf-8")
            self.assertIn("CompositorDriver", content, f"{name} must bind CompositorDriver")

class TestDesktopCardHostStructure(unittest.TestCase):

    def _source(self):
        return (Path(__file__).resolve().parents[2] / "shell" / "plugins" / "desktopcards"
                / "DesktopCardHost.qml").read_text(encoding="utf-8")

    def test_no_property_change_signal_is_redeclared(self):
        source = self._source()
        declared = re.findall(r"^\s*property\s+[A-Za-z_][\w.]*\s+(\w+)\s*:", source, re.MULTILINE)
        self.assertTrue(declared)
        for name in sorted(set(declared)):
            self.assertNotIn("signal %sChanged" % name, source, name)

    def test_wallpaper_analyzer_is_not_a_variants_delegate_child(self):
        source = self._source()
        self.assertIn("property QtObject wallpaperAnalyzer", source)
        self.assertNotIn("id: wallpaperAnalyzer", source)

class TestTrayMenuScreenContract(unittest.TestCase):

    def test_tray_menu_does_not_shadow_the_window_screen(self):
        source = (Path(__file__).resolve().parents[2] / "shell" / "plugins" / "bar"
                  / "SysTrayMenu.qml").read_text(encoding="utf-8")
        self.assertNotIn("property var screen", source)

class TestShellPageSingletonImports(unittest.TestCase):

    def _page(self):
        return (Path(__file__).resolve().parents[2] / "shell" / "plugins" / "settings"
                / "ShellPage.qml").read_text(encoding="utf-8")

    def test_the_control_page_imports_the_singletons_it_binds_to(self):
        source = self._page()
        self.assertIn("Paths.configHome", source)
        self.assertIn("Paths.fileUrl", source)
        self.assertIn("Availability not checked", source)
        imports = [line.strip() for line in source.splitlines() if line.startswith("import ")]
        self.assertIn("import qs.services", imports)

class TestQmlSingletonImports(unittest.TestCase):
    """Every QML file must import the module that declares a singleton it reads.

    QML resolves identifiers against the importing file's own scope, so a
    singleton from another module is invisible unless that module is imported.
    The read silently yields a ReferenceError at runtime instead of a load
    failure, which is how three pages shipped with blank rows and dead buttons.
    """

    def _shell(self):
        return Path(__file__).resolve().parents[2] / "shell"

    @staticmethod
    def _is_upstream(relative):
        # references/archive: gitignored snapshots / frozen history.
        # vendor: inert upstream baselines (B0) keep their own import shape;
        # the check resumes once a file is promoted out of vendor/ (B5).
        return bool({"references", "archive", "vendor"} & set(relative.parts))

    def _singletons(self, shell):
        found = {}
        for path in shell.rglob("*.qml"):
            relative = path.relative_to(shell)
            if self._is_upstream(relative):
                continue  # gitignored upstream snapshots / frozen history, not shipped QML
            head = path.read_text(encoding="utf-8", errors="ignore").splitlines()[:4]
            if not any("pragma Singleton" in line for line in head):
                continue
            module = "qs" if len(relative.parts) == 1 else "qs." + ".".join(relative.parts[:-1])
            found[path.stem] = (module, relative.parent)
        return found

    def test_files_read_singletons_only_from_modules_they_import(self):
        shell = self._shell()
        singletons = self._singletons(shell)
        self.assertGreater(len(singletons), 50)
        offenders = []
        for path in sorted(shell.rglob("*.qml")):
            relative = path.relative_to(shell)
            if self._is_upstream(relative):
                continue  # gitignored upstream snapshots / frozen history, not shipped QML
            source = path.read_text(encoding="utf-8", errors="ignore")
            code = "\n".join(line.split("//", 1)[0] for line in source.splitlines())
            imports = set(re.findall(r"^import\s+([\w.]+)", source, re.M))
            # S0-2: a relative directory import that resolves into the
            # singleton's own directory reads its qmldir registration — an
            # equally valid resolution shape (loader-form rule 2 + 单例登记).
            relative_dirs = set()
            for rel_spec in re.findall(r'^import\s+"([^"]+)"', source, re.M):
                if not rel_spec.endswith(".js"):
                    resolved = posixpath.normpath(
                        posixpath.join(relative.parent.as_posix(), rel_spec))
                    relative_dirs.add(resolved)
            for name in sorted(set(re.findall(r"\b([A-Z][A-Za-z0-9_]*)\.", code))):
                if (relative.as_posix(), name) in {
                    ("plugins/bar/island/dashboard/DashboardPomodoroCard.qml", "TimerService"),
                    ("shell.qml", "ShellControlService"),
                    # The probe stages itself as the tree-root shell.qml, so
                    # its "plugins/bar" import is root-relative at runtime
                    # while this scan sees the scripts/dev source location.
                    ("scripts/dev/probe-bar.qml", "BarWidgetActions"),
                }:
                    continue
                entry = singletons.get(name)
                if entry is None:
                    continue
                module, parent = entry
                if parent == relative.parent:
                    continue
                if any(module == i or module.startswith(i + ".") or i.startswith(module + ".")
                       for i in imports):
                    continue
                if posixpath.normpath(parent.as_posix()) in relative_dirs:
                    continue
                offenders.append("%s reads %s from %s" % (relative, name, module))
        self.assertEqual(offenders, [])

class TestLockMarkerDirectory(unittest.TestCase):

    def test_lock_creates_the_runtime_directory_before_writing_the_marker(self):
        lock = Path(__file__).resolve().parents[2] / "shell" / "plugins" / "lock" / "Lock.qml"
        source = lock.read_text(encoding="utf-8")
        self.assertIn('command: ["mkdir", "-p", Paths.runtimeHome]', source)
        self.assertIn('path: root.markerReady ? root.lockMarkerPath : ""', source)
        self.assertIn("onLoaded: root.restoreLockAfterCrash()", source)
