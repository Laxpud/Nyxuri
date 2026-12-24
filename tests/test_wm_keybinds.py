"""Contract tests for three-WM keybind alignment, screenshot gateway, and Niri/Mango rules."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from tests.utils import TempEnv

_REPO = Path(__file__).resolve().parents[1]
_SHELL_ACTION = _REPO / "laxland" / "data" / "scripts" / "shell-action.sh"
_NIRI_DIR = _REPO / "plugins" / "niri"
_UMBRIEL_DIR = _REPO / "plugins" / "umbriel"
_MANGO_DIR = _REPO / "plugins" / "mango"


def _parse_niri_binds(path: Path) -> dict[str, dict[str, str]]:
    """Parse single-line bind entries from plugins/niri/binds.kdl."""
    binds: dict[str, dict[str, str]] = {}
    pattern = re.compile(r"^\s*([A-Za-z0-9_+]+)\s*(.*?)\{\s*(.*?)\s*\}\s*$")
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line or line in ("binds {", "}"):
            continue
        m = pattern.match(line)
        if m:
            combo, props, action = m.group(1), m.group(2).strip(), m.group(3).rstrip(";").strip()
            binds[combo] = {"props": props, "action": action}
    return binds


def _parse_umbriel_binds(path: Path) -> dict[str, dict]:
    """Parse plugins/umbriel/binds.toml [keybinds] into uniform dicts."""
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    raw = parsed["keybinds"]
    out: dict[str, dict] = {}
    for combo, val in raw.items():
        if isinstance(val, str):
            out[combo] = {"action": val}
        else:
            out[combo] = dict(val)
    return out


def _parse_mango_binds(path: Path) -> list[tuple[str, str, str, str, str]]:
    """Parse bind=/bindl= entries from plugins/mango/config.conf -> (kind, mods, key, func, arg)."""
    rows: list[tuple[str, str, str, str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("bind=") or line.startswith("bindl="):
            kind, rest = line.split("=", 1)
            parts = [p.strip() for p in rest.split(",", 3)]
            if len(parts) >= 3:
                mods, key, func = parts[0], parts[1], parts[2]
                arg = parts[3] if len(parts) > 3 else ""
                rows.append((kind, mods, key, func, arg))
    return rows


def _mango_bind_map(path: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """Map (normalized_mods, key) -> (func, arg) for default/common Mango keybinds."""
    mapping: dict[tuple[str, str], tuple[str, str]] = {}
    in_resize = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("key_mode="):
            in_resize = line.split("=", 1)[1].strip() == "resize"
            continue
        if in_resize or not line or line.startswith("#"):
            continue
        if line.startswith("bind=") or line.startswith("bindl="):
            _, rest = line.split("=", 1)
            parts = [p.strip() for p in rest.split(",", 3)]
            if len(parts) >= 3:
                mods = "+".join(sorted(t.strip().upper() for t in parts[0].split("+") if t.strip()))
                key = parts[1]
                func = parts[2]
                arg = parts[3] if len(parts) > 3 else ""
                mapping[(mods, key)] = (func, arg)
    return mapping


class TestScreenshotGateway(unittest.TestCase):
    """Contract tests for screenshot-region/fullscreen/window in shell-action.sh."""

    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()
        self.home = self._ctx.home
        self.bin_dir = self.home / "bin"
        self.bin_dir.mkdir()
        self.safe_bin = self.home / "safebin"
        self.safe_bin.mkdir()
        for cmd in ("bash", "sh", "printf", "cat", "jq", "python3"):
            found = shutil.which(cmd)
            if found:
                (self.safe_bin / cmd).symlink_to(found)
        self.calls = self.home / "calls"

    def tearDown(self):
        self._ctx.__exit__()

    def _stub(self, name: str, body: str):
        script = self.bin_dir / name
        script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        script.chmod(0o755)

    def _run(self, action: str, extra_env: dict[str, str] | None = None):
        env = {
            "PATH": f"{self.bin_dir}:{self.safe_bin}",
            "HOME": str(self.home),
            "CALLS": str(self.calls),
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["/bin/bash", str(_SHELL_ACTION), action],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )

    def _read_calls(self) -> list[str]:
        if not self.calls.exists():
            return []
        return self.calls.read_text(encoding="utf-8").splitlines()

    def test_shell_action_bash_syntax_valid(self):
        res = subprocess.run(["bash", "-n", str(_SHELL_ACTION)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_noctalia_screenshot_dispatch(self):
        self._stub("noctalia", 'printf "noctalia:%s\\n" "$*" >>"$CALLS"')
        expected = {
            "screenshot-region": "noctalia:msg screenshot-region --freeze-screen --annotate",
            "screenshot-fullscreen": (
                "noctalia:msg screenshot-fullscreen --no-annotate --no-save-to-file "
                "--copy-to-clipboard --no-pipe-to-command all"
            ),
            "screenshot-window": "noctalia:msg screenshot-window",
        }
        for action, line in expected.items():
            self.calls.unlink(missing_ok=True)
            proc = self._run(action, {"XDG_CURRENT_DESKTOP": "niri"})
            self.assertEqual(proc.returncode, 0, f"{action}: {proc.stderr}")
            self.assertEqual(self._read_calls(), [line])

    def test_niri_fallback_when_noctalia_absent_or_disabled(self):
        self._stub("niri", 'printf "niri:%s\\n" "$*" >>"$CALLS"')

        # Also test disabled noctalia in state.json even when binary exists
        self._stub("noctalia", 'printf "noctalia:%s\\n" "$*" >>"$CALLS"')
        state_file = self.home / ".local" / "state" / "laxland" / "state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"plugins": {"noctalia": {"state": "disabled"}}}), encoding="utf-8")

        expected = {
            "screenshot-region": "niri:msg action screenshot",
            "screenshot-fullscreen": "niri:msg action screenshot-screen",
            "screenshot-window": "niri:msg action screenshot-window",
        }
        for action, line in expected.items():
            self.calls.unlink(missing_ok=True)
            proc = self._run(action, {"XDG_CURRENT_DESKTOP": "niri"})
            self.assertEqual(proc.returncode, 0, f"{action}: {proc.stderr}")
            self.assertEqual(self._read_calls(), [line])

    def test_niri_fallback_when_noctalia_daemon_not_running(self):
        self._stub("noctalia", "exit 1")
        self._stub("niri", 'printf "niri:%s\\n" "$*" >>"$CALLS"')

        proc = self._run("screenshot-window", {"XDG_CURRENT_DESKTOP": "niri"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._read_calls(), ["niri:msg action screenshot-window"])

    def test_umbriel_fallback_delegates_to_umbriel_screenshot_script(self):
        helper = self.home / ".config" / "umbriel" / "scripts" / "screenshot.sh"
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_text('#!/bin/sh\nprintf "umbriel:%s\\n" "$*" >>"$CALLS"\n', encoding="utf-8")
        helper.chmod(0o755)

        expected = {
            "screenshot-region": "umbriel:region",
            "screenshot-fullscreen": "umbriel:screen",
            "screenshot-window": "umbriel:window",
        }
        for action, line in expected.items():
            self.calls.unlink(missing_ok=True)
            proc = self._run(action, {"XDG_CURRENT_DESKTOP": "umbriel"})
            self.assertEqual(proc.returncode, 0, f"{action}: {proc.stderr}")
            self.assertEqual(self._read_calls(), [line])

    def test_mango_fallback_uses_grim_slurp_mmsg_wl_copy(self):
        self._stub("slurp", 'printf "10,20 300x200\\n"')
        self._stub("grim", 'printf "grim:%s\\n" "$*" >>"$CALLS"; printf "PNGDATA"')
        self._stub("wl-copy", 'data="$(cat)"; printf "wl-copy:%s\\n" "$data" >>"$CALLS"')
        self._stub(
            "mmsg",
            'if [ "$2" = "cursorpos" ]; then printf \'{"monitor":"DP-1"}\\n\'; '
            'elif [ "$2" = "focusing-client" ]; then printf \'{"x":5,"y":6,"width":800,"height":600}\\n\'; fi',
        )

        # Region
        proc = self._run("screenshot-region", {"XDG_CURRENT_DESKTOP": "mango"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._read_calls(), ["grim:-g 10,20 300x200 -", "wl-copy:PNGDATA"])

        # Fullscreen
        self.calls.unlink(missing_ok=True)
        proc = self._run("screenshot-fullscreen", {"XDG_CURRENT_DESKTOP": "mango"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._read_calls(), ["grim:-o DP-1 -", "wl-copy:PNGDATA"])

        # Window
        self.calls.unlink(missing_ok=True)
        proc = self._run("screenshot-window", {"XDG_CURRENT_DESKTOP": "mango"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._read_calls(), ["grim:-g 5,6 800x600 -", "wl-copy:PNGDATA"])

    def test_mango_region_cancel_exits_cleanly(self):
        self._stub("slurp", "exit 1")
        self._stub("grim", 'printf "grim:%s\\n" "$*" >>"$CALLS"')
        self._stub("wl-copy", 'printf "wl-copy\\n" >>"$CALLS"')

        proc = self._run("screenshot-region", {"XDG_CURRENT_DESKTOP": "mango"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._read_calls(), [])

    def test_usage_includes_screenshot_actions_and_restart(self):
        proc = self._run("unknown-verb")
        self.assertNotEqual(proc.returncode, 0)
        for token in ("screenshot-region", "screenshot-fullscreen", "screenshot-window", "restart}"):
            self.assertIn(token, proc.stderr)


class TestThreeWmKeybindParity(unittest.TestCase):
    """Assert unified keybind parity across Niri, Umbriel, and Mango."""

    def setUp(self):
        self.niri = _parse_niri_binds(_NIRI_DIR / "binds.kdl")
        self.umbriel = _parse_umbriel_binds(_UMBRIEL_DIR / "binds.toml")
        self.mango = _mango_bind_map(_MANGO_DIR / "config.conf")
        self.mango_rows = _parse_mango_binds(_MANGO_DIR / "config.conf")

    def test_directional_movement_four_tier_symmetry(self):
        # 1. Mod + Direction = focus
        for direction, niri_act, umb_act, mango_dir in (
            ("Left", "focus-column-or-monitor-left", "window-focus-or-output-left", "left"),
            ("Right", "focus-column-or-monitor-right", "window-focus-or-output-right", "right"),
            ("Down", "focus-window-or-workspace-down", "window-focus-or-workspace-down", "down"),
            ("Up", "focus-window-or-workspace-up", "window-focus-or-workspace-up", "up"),
        ):
            self.assertEqual(self.niri[f"Mod+{direction}"]["action"], niri_act)
            self.assertEqual(self.umbriel[f"Mod+{direction}"]["action"], umb_act)
            self.assertEqual(self.mango[("SUPER", direction)], ("focusdir", mango_dir))

        # 2. Mod + Shift + Direction = primary move (smart cross-output/workspace / move_client)
        for direction, niri_act, umb_act, mango_dir in (
            ("Left", "move-column-left-or-to-monitor-left", "window-move-or-output-left", "left"),
            ("Right", "move-column-right-or-to-monitor-right", "window-move-or-output-right", "right"),
            ("Down", "move-window-down-or-to-workspace-down", "window-move-or-workspace-down", "down"),
            ("Up", "move-window-up-or-to-workspace-up", "window-move-or-workspace-up", "up"),
        ):
            self.assertEqual(self.niri[f"Mod+Shift+{direction}"]["action"], niri_act)
            self.assertEqual(self.umbriel[f"Mod+Shift+{direction}"]["action"], umb_act)
            self.assertEqual(self.mango[("SHIFT+SUPER", direction)], ("move_client", mango_dir))

        # 3. Mod + Ctrl + Direction = in-monitor precise move / swap
        for direction, niri_act, umb_act, mango_dir in (
            ("Left", "move-column-left", "column-move-left", "left"),
            ("Right", "move-column-right", "column-move-right", "right"),
            ("Down", "move-window-down", "window-move-down", "down"),
            ("Up", "move-window-up", "window-move-up", "up"),
        ):
            self.assertEqual(self.niri[f"Mod+Ctrl+{direction}"]["action"], niri_act)
            self.assertEqual(self.umbriel[f"Mod+Ctrl+{direction}"]["action"], umb_act)
            self.assertEqual(self.mango[("CTRL+SUPER", direction)], ("exchange_client", mango_dir))

        # 4. Mod + Shift + Ctrl + Direction = force move to monitor
        for direction, mango_dir in (("Left", "left"), ("Right", "right"), ("Down", "down"), ("Up", "up")):
            self.assertEqual(self.niri[f"Mod+Shift+Ctrl+{direction}"]["action"], f"move-column-to-monitor-{mango_dir}")
            self.assertEqual(self.umbriel[f"Mod+Shift+Ctrl+{direction}"]["action"], f"column-move-to-output-{mango_dir}")
            self.assertEqual(self.mango[("CTRL+SHIFT+SUPER", direction)], ("tagmon", mango_dir))

    def test_workspace_binds_and_no_mango_alt_digit_conflict(self):
        for n in range(1, 10):
            s = str(n)
            self.assertEqual(self.niri[f"Mod+{s}"]["action"], f"focus-workspace {s}")
            self.assertEqual(self.niri[f"Mod+Shift+{s}"]["action"], f"move-column-to-workspace {s}")
            self.assertEqual(self.umbriel[f"Mod+{s}"]["action"], f"workspace-switch --index {s}")
            self.assertEqual(self.umbriel[f"Mod+Shift+{s}"]["action"], f"column-move-to-workspace --index {s}")
            self.assertEqual(self.mango[("SUPER", s)], ("view", f"{s},0"))
            self.assertEqual(self.mango[("SHIFT+SUPER", s)], ("tag", f"{s},0"))
            self.assertNotIn(("ALT", s), self.mango, f"Mango must not bind Alt+{s}")

    def test_core_actions_parity(self):
        # Mod+Q close window (repeat=false in Niri & Umbriel)
        self.assertEqual(self.niri["Mod+Q"]["action"], "close-window")
        self.assertIn("repeat=false", self.niri["Mod+Q"]["props"])
        self.assertEqual(self.umbriel["Mod+Q"]["action"], "window-close")
        self.assertIs(self.umbriel["Mod+Q"].get("repeat"), False)
        self.assertEqual(self.mango[("SUPER", "Q")], ("killclient", ""))

        # Mod+C center; Mod+Z freed across all 3
        self.assertEqual(self.niri["Mod+C"]["action"], "center-window")
        self.assertEqual(self.umbriel["Mod+C"]["action"], "column-center")
        self.assertEqual(self.mango[("SUPER", "C")], ("centerwin", ""))
        self.assertNotIn("Mod+Z", self.niri)
        self.assertNotIn("Mod+Z", self.umbriel)
        self.assertNotIn(("SUPER", "Z"), self.mango)

        # Mod+F maximize, Mod+Shift+F fullscreen
        self.assertEqual(self.niri["Mod+F"]["action"], "maximize-column")
        self.assertEqual(self.umbriel["Mod+F"]["action"], "window-toggle-maximize")
        self.assertEqual(self.mango[("SUPER", "F")], ("togglemaximizescreen", ""))

        self.assertEqual(self.niri["Mod+Shift+F"]["action"], "fullscreen-window")
        self.assertEqual(self.umbriel["Mod+Shift+F"]["action"], "window-toggle-fullscreen")
        self.assertEqual(self.mango[("SHIFT+SUPER", "F")], ("togglefullscreen", ""))

        # Mod+A Orbit radial-launcher
        self.assertIn("shell-action.sh", self.niri["Mod+A"]["action"])
        self.assertIn("radial-launcher", self.niri["Mod+A"]["action"])
        self.assertEqual(
            self.umbriel["Mod+A"]["action"],
            "spawn ~/.config/laxland/scripts/shell-action.sh radial-launcher",
        )
        self.assertEqual(
            self.mango[("SUPER", "A")],
            ("spawn", "/home/user/.config/laxland/scripts/shell-action.sh radial-launcher"),
        )
        self.assertNotIn(("CTRL+SUPER", "A"), self.mango)

        # Mod+Grave Scratchpad
        self.assertIn("niri-scratch-toggle.sh", self.niri["Mod+Grave"]["action"])
        self.assertEqual(self.umbriel["Mod+Grave"]["action"], "scratchpad-toggle terminal")
        self.assertEqual(self.mango[("SUPER", "Grave")], ("toggle_scratchpad", ""))

        # Mod+Alt+R shell-action.sh restart
        self.assertEqual(
            self.niri["Mod+Alt+R"]["action"],
            'spawn "~/.config/laxland/scripts/shell-action.sh" "restart"',
        )
        self.assertEqual(
            self.umbriel["Mod+Alt+R"]["action"],
            "spawn ~/.config/laxland/scripts/shell-action.sh restart",
        )
        self.assertEqual(
            self.mango[("ALT+SUPER", "R")],
            ("spawn", "/home/user/.config/laxland/scripts/shell-action.sh restart"),
        )

    def test_screenshot_binds_routed_through_shell_action_on_all_three_wms(self):
        matrix = (
            ("Print", ("NONE", "Print"), "screenshot-region"),
            ("Mod+Shift+S", ("SHIFT+SUPER", "S"), "screenshot-region"),
            ("Ctrl+Print", ("CTRL", "Print"), "screenshot-fullscreen"),
            ("Mod+Ctrl+S", ("CTRL+SUPER", "S"), "screenshot-fullscreen"),
            ("Alt+Print", ("ALT", "Print"), "screenshot-window"),
        )
        for combo, mango_key, verb in matrix:
            self.assertEqual(
                self.niri[combo]["action"],
                f'spawn "~/.config/laxland/scripts/shell-action.sh" "{verb}"',
                f"Niri {combo}",
            )
            self.assertIn("repeat=false", self.niri[combo]["props"], f"Niri {combo} repeat=false")

            self.assertEqual(
                self.umbriel[combo]["action"],
                f"spawn ~/.config/laxland/scripts/shell-action.sh {verb}",
                f"Umbriel {combo}",
            )
            self.assertIs(self.umbriel[combo].get("repeat"), False, f"Umbriel {combo} repeat=false")

            self.assertEqual(
                self.mango[mango_key],
                ("spawn", f"/home/user/.config/laxland/scripts/shell-action.sh {verb}"),
                f"Mango {mango_key}",
            )


class TestNiriUpgrades(unittest.TestCase):
    """Contract tests for Niri-specific upgrades, glow form defaults, and config hygiene."""

    def test_niri_consume_expel_and_shortcuts_inhibit(self):
        binds = _parse_niri_binds(_NIRI_DIR / "binds.kdl")
        self.assertEqual(binds["Mod+Comma"]["action"], "consume-or-expel-window-left")
        self.assertEqual(binds["Mod+Period"]["action"], "consume-or-expel-window-right")
        self.assertEqual(binds["Mod+Escape"]["action"], "toggle-keyboard-shortcuts-inhibit")
        self.assertIn("allow-inhibiting=false", binds["Mod+Escape"]["props"])

    def test_niri_glow_default_matches_promoted_clean_style(self):
        root_glow = (_NIRI_DIR / "glow.kdl").read_text(encoding="utf-8")
        form_default = (_NIRI_DIR / "__forms__" / "glow" / "default.kdl").read_text(encoding="utf-8")
        self.assertEqual(root_glow, form_default)
        self.assertIn("focus-ring {", root_glow)
        self.assertIn("width 0", root_glow)
        self.assertIn('inactive-color "transparent"', root_glow)
        self.assertIn("border {", root_glow)
        self.assertIn("off", root_glow)
        self.assertIn('color "#00000070"', root_glow)
        self.assertIn('inactive-color "#00000070"', root_glow)

    def test_niri_custom_clean_and_config_hygiene(self):
        custom = (_NIRI_DIR / "__custom__.kdl").read_text(encoding="utf-8")
        non_comment = [
            line.strip()
            for line in custom.splitlines()
            if line.strip() and not line.strip().startswith("//")
        ]
        self.assertEqual(non_comment, [], "__custom__.kdl must stay free of personal rules")

        rules = (_NIRI_DIR / "rules.kdl").read_text(encoding="utf-8")
        self.assertNotIn("org.kde.dolphin", rules)
        self.assertNotIn(r"org\.kde\.dolphin", rules)

        config = (_NIRI_DIR / "config.kdl").read_text(encoding="utf-8")
        self.assertIn('include optional=true "icons.kdl"', config)
        self.assertIn('include optional=true "qt.kdl"', config)
        self.assertNotIn("XDG_MENU_PREFIX", config)

    def test_niri_validate_accepts_config(self):
        if not shutil.which("niri"):
            self.skipTest("niri binary not installed")
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "niri"
            shutil.copytree(_NIRI_DIR, dest)
            # Niri includes effects.kdl (symlink at runtime)
            shutil.copyfile(dest / "effects_normal.kdl", dest / "effects.kdl")
            res = subprocess.run(
                ["niri", "validate", "-c", str(dest / "config.kdl")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"niri validate failed:\n{res.stderr}\n{res.stdout}")

    def test_niri_validate_accepts_custom_mouse_accel_override(self):
        if not shutil.which("niri"):
            self.skipTest("niri binary not installed")
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "niri"
            shutil.copytree(_NIRI_DIR, dest)
            shutil.copyfile(dest / "effects_normal.kdl", dest / "effects.kdl")
            (dest / "__custom__.kdl").write_text(
                "input {\n    mouse {\n        accel-speed -0.72\n    }\n}\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                ["niri", "validate", "-c", str(dest / "config.kdl")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"niri validate with __custom__ override failed:\n{res.stderr}\n{res.stdout}")


class TestThreeWmInputParity(unittest.TestCase):
    """Contract tests for Plan A: hardware-neutral input.* + personal sensitivity in __custom__.*."""

    def test_all_three_wms_ship_hardware_neutral_input_files(self):
        self.assertFalse((_NIRI_DIR / "input__custom__.kdl").exists())
        for path in (
            _NIRI_DIR / "input.kdl",
            _UMBRIEL_DIR / "input.toml",
            _MANGO_DIR / "input.conf",
        ):
            self.assertTrue(path.is_file(), f"Missing hardware-neutral input template: {path}")
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("-0.72", content, f"{path.name} must not hardcode personal sensitivity")

        # Neither main config nor __custom__ templates should hardcode -0.72
        for path in (
            _NIRI_DIR / "config.kdl",
            _NIRI_DIR / "__custom__.kdl",
            _UMBRIEL_DIR / "config.toml",
            _UMBRIEL_DIR / "__custom__.toml",
            _MANGO_DIR / "config.conf",
            _MANGO_DIR / "__custom__.conf",
        ):
            self.assertNotIn("-0.72", path.read_text(encoding="utf-8"), f"{path} must not hardcode -0.72")

    def test_input_loaded_before_custom_on_all_three_wms(self):
        # Niri
        niri_cfg = (_NIRI_DIR / "config.kdl").read_text(encoding="utf-8")
        self.assertNotIn("input__custom__.kdl", niri_cfg)
        niri_in = niri_cfg.index('include "input.kdl"')
        niri_custom = niri_cfg.index('include "__custom__.kdl"')
        self.assertLess(niri_in, niri_custom)

        # Umbriel
        umb_cfg = tomllib.loads((_UMBRIEL_DIR / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("input.toml", umb_cfg["include"]["files"])
        self.assertIn("__custom__.toml", umb_cfg["include"]["optional"]["files"])

        # Mango
        mango_cfg = (_MANGO_DIR / "config.conf").read_text(encoding="utf-8")
        mango_in = mango_cfg.index("source=~/.config/mango/input.conf")
        mango_custom = mango_cfg.index("source_optional=~/.config/mango/__custom__.conf")
        self.assertLess(mango_in, mango_custom)

    def test_hardware_neutral_defaults_parity(self):
        # Niri
        niri_in = (_NIRI_DIR / "input.kdl").read_text(encoding="utf-8")
        niri_active = [
            line.split("//", 1)[0].strip()
            for line in niri_in.splitlines()
            if line.split("//", 1)[0].strip()
        ]
        for token in ("hot-corners {", "off", "numlock", "tap", "natural-scroll", "dwt", "dwtp", "trackpoint"):
            self.assertIn(token, niri_active)
        self.assertFalse(any("accel-speed" in line for line in niri_active))

        # Umbriel
        umb_in = tomllib.loads((_UMBRIEL_DIR / "input.toml").read_text(encoding="utf-8"))
        self.assertIs(umb_in["hot_corners"]["top_left"]["enabled"], False)
        self.assertIs(umb_in["input"]["keyboard"]["numlock_toggle"], True)
        self.assertIs(umb_in["input"]["touchpad"]["tap"], True)
        self.assertIs(umb_in["input"]["touchpad"]["natural_scroll"], True)
        self.assertIs(umb_in["input"]["touchpad"]["disable_while_typing"], True)
        self.assertNotIn("sensitivity", umb_in["input"]["mouse"])

        # Mango
        mango_in_lines = [
            line.strip()
            for line in (_MANGO_DIR / "input.conf").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        mango_cfg_lines = [
            line.strip()
            for line in (_MANGO_DIR / "config.conf").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertIn("enable_hotarea=0", mango_cfg_lines)
        for kv in (
            "numlock_on=1",
            "tap_to_click=1",
            "trackpad_natural_scrolling=1",
            "trackpad_disable_while_typing=1",
        ):
            self.assertIn(kv, mango_in_lines)
        self.assertFalse(any(line.startswith("mouse_accel_speed=") for line in mango_in_lines))
        self.assertFalse(any(line.startswith("mouse_accel_speed=") for line in mango_cfg_lines))


class TestMangoUpgrades(unittest.TestCase):
    """Contract tests for Mango Nautilus rule and hotkey-helper parsing."""

    def test_mango_nautilus_floating_rule_matches_proportion(self):
        conf = (_MANGO_DIR / "config.conf").read_text(encoding="utf-8")
        nautilus_lines = [
            line.strip()
            for line in conf.splitlines()
            if line.strip().startswith("window_rule=") and "Nautilus" in line
        ]
        self.assertEqual(len(nautilus_lines), 1)
        rule = nautilus_lines[0]
        self.assertIn("is_floating:1", rule)
        self.assertIn("width:0.40", rule)
        self.assertIn("height:0.44", rule)

    def test_mango_hotkey_helper_reflects_unified_binds(self):
        helper_path = _MANGO_DIR / "scripts" / "hotkey-helper.py"
        spec = importlib.util.spec_from_file_location("mango_hotkey_helper", helper_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        entries = mod.parse_config(str(_MANGO_DIR / "config.conf"))
        keys = {e["key"] for e in entries}
        by_key = {e["key"]: e for e in entries}

        self.assertIn("Super + Shift + 1 ~ 9", keys)
        self.assertNotIn("Alt + 1 ~ 9", keys)
        self.assertEqual(by_key["Super + Alt + R"]["name"], "重启桌面外壳")
        self.assertEqual(by_key["Super + A"]["name"], "环形快捷启动器")
        self.assertEqual(by_key["Super + Grave"]["name"], "便签切换 (Scratchpad)")
        self.assertEqual(by_key["Super + F"]["name"], "切换最大化")
        self.assertEqual(by_key["Super + Shift + F"]["name"], "切换真全屏")
        self.assertEqual(by_key["Print"]["name"], "区域截图")
        self.assertEqual(by_key["Super + Shift + S"]["name"], "区域截图")
        self.assertEqual(by_key["Ctrl + Print"]["name"], "全屏截图")
        self.assertEqual(by_key["Super + Ctrl + S"]["name"], "全屏截图")
        self.assertEqual(by_key["Alt + Print"]["name"], "窗口截图")
        for direction in ("Left", "Right", "Up", "Down"):
            self.assertIn(f"Super + Shift + Ctrl + {direction}", keys)


if __name__ == "__main__":
    unittest.main()
