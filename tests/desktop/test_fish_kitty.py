"""Tests for Track C: Fish proxy toolchain & UX helpers + Kitty ctrl+scroll & font fallback."""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.desktop.hooks import PLUGINS, load_hook
from tests.utils import TempEnv

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_SCRIPTS = REPO_ROOT / "laxland" / "data" / "scripts"


def _minimal_env(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "TERM": "xterm-256color",
    }
    if extra:
        env.update(extra)
    return env


class TestProxyScripts(unittest.TestCase):
    def test_sync_gateway_scripts_deploys_proxy_scripts_atomically(self):
        from laxland.deploy.deploy import PROXY_SCRIPTS, sync_gateway_scripts

        with TempEnv() as ctx:
            sync_gateway_scripts()
            dest_dir = ctx.env.config_dir / "laxland" / "scripts"
            for name in PROXY_SCRIPTS:
                src = DATA_SCRIPTS / name
                dest = dest_dir / name
                self.assertTrue(dest.is_file(), f"missing deployed script: {dest}")
                self.assertFalse(dest.is_symlink(), f"script must not be a symlink: {dest}")
                mode = dest.stat().st_mode
                self.assertTrue(mode & stat.S_IXUSR, f"script must be executable: {dest}")
                self.assertEqual(dest.read_bytes(), src.read_bytes())

            # Idempotent re-sync keeps content and permissions intact.
            sync_gateway_scripts()
            for name in PROXY_SCRIPTS:
                self.assertEqual((dest_dir / name).read_bytes(), (DATA_SCRIPTS / name).read_bytes())

            # Never overwrite through a symlinked destination.
            victim = ctx.home / "outside.txt"
            victim.write_text("untouched", encoding="utf-8")
            target = dest_dir / "proxy-env.bash"
            target.unlink()
            target.symlink_to(victim)
            sync_gateway_scripts()
            self.assertTrue(target.is_symlink())
            self.assertEqual(victim.read_text(encoding="utf-8"), "untouched")

    def test_proxy_env_bash_formats_and_validates(self):
        script = DATA_SCRIPTS / "proxy-env.bash"
        with TempEnv() as ctx:
            # Default 127.0.0.1:7890
            proc = subprocess.run(
                ["bash", str(script)],
                env=_minimal_env(ctx.home),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines())
            self.assertEqual(lines["http_proxy"], "http://127.0.0.1:7890")
            self.assertEqual(lines["https_proxy"], "http://127.0.0.1:7890")
            self.assertEqual(lines["HTTP_PROXY"], "http://127.0.0.1:7890")
            self.assertEqual(lines["HTTPS_PROXY"], "http://127.0.0.1:7890")
            self.assertEqual(lines["all_proxy"], "socks5h://127.0.0.1:7890")
            self.assertEqual(lines["ALL_PROXY"], "socks5h://127.0.0.1:7890")
            self.assertEqual(lines["no_proxy"], "localhost,127.0.0.1,::1")
            self.assertEqual(lines["NO_PROXY"], "localhost,127.0.0.1,::1")

            # Custom port + preserved bypass list
            proc = subprocess.run(
                ["bash", str(script), "10808"],
                env=_minimal_env(ctx.home, {"no_proxy": "corp.local,localhost"}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines())
            self.assertEqual(lines["http_proxy"], "http://127.0.0.1:10808")
            self.assertEqual(lines["all_proxy"], "socks5h://127.0.0.1:10808")
            self.assertEqual(lines["no_proxy"], "corp.local,localhost,127.0.0.1,::1")

            # IPv6 host:port
            proc = subprocess.run(
                ["bash", str(script), "[::1]:8888"],
                env=_minimal_env(ctx.home),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines())
            self.assertEqual(lines["http_proxy"], "http://[::1]:8888")

            # Invalid inputs exit 2 without emitting partial env lines
            for bad_args in (["http://127.0.0.1:7890"], ["99999"], ["0"], ["10808", "extra"]):
                proc = subprocess.run(
                    ["bash", str(script), *bad_args],
                    env=_minimal_env(ctx.home),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 2, f"expected exit 2 for {bad_args}")
                self.assertEqual(proc.stdout, "")

    def test_proxy_status_bash_no_check_and_redaction(self):
        script = DATA_SCRIPTS / "proxy-status.bash"
        with TempEnv() as ctx:
            proc = subprocess.run(
                ["bash", str(script), "--no-check"],
                env=_minimal_env(
                    ctx.home,
                    {
                        "http_proxy": "http://alice:s3cr3t@127.0.0.1:7890",
                        "no_proxy": "localhost,127.0.0.1,::1",
                    },
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("http_proxy=http://***@127.0.0.1:7890", proc.stdout)
            self.assertNotIn("s3cr3t", proc.stdout)
            self.assertIn("https_proxy=[unset]", proc.stdout)
            self.assertIn("no_proxy=localhost,127.0.0.1,::1", proc.stdout)
            self.assertNotIn("Connectivity", proc.stdout)

            bad = subprocess.run(
                ["bash", str(script), "--unknown-flag"],
                env=_minimal_env(ctx.home),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad.returncode, 2)


class TestFishConfig(unittest.TestCase):
    def test_config_fish_structure_and_cleaned_leftovers(self):
        fish_dir = PLUGINS / "fish"
        cfg = (fish_dir / "config.fish").read_text(encoding="utf-8")

        self.assertIn("function proxy ", cfg)
        self.assertIn("$HOME/.config/laxland/scripts", cfg)
        self.assertIn("proxy-env.bash", cfg)
        self.assertIn("proxy-status.bash", cfg)
        self.assertIn("complete -c proxy ", cfg)
        self.assertIn("function laxhelp ", cfg)
        self.assertIn('fish_add_path --path --prepend "$HOME/.local/bin"', cfg)
        self.assertIn("fzf_preview_file_cmd", cfg)
        self.assertIn("command -q bat", cfg)
        self.assertIn("command -q batcat", cfg)
        self.assertIn("cat -n", cfg)
        self.assertIn("function ll ", cfg)
        self.assertIn("function la ", cfg)
        self.assertIn("function l ", cfg)
        self.assertIn("function y ", cfg)
        self.assertIn("command -q yazi", cfg)

        # Updated cheatsheet entries and removed upstream/personal leftovers.
        self.assertIn("Mod + C", cfg)
        self.assertIn("Mod + Shift + S", cfg)
        self.assertIn("Mod + Ctrl + S", cfg)
        self.assertNotIn("ask_agy", cfg)
        self.assertNotIn("nyxhelp", cfg)
        for forbidden in ("linuxbrew", "HOMEBREW_PREFIX", ".cargo/bin", "conda", "mise"):
            self.assertNotIn(forbidden, cfg)

        # conf.d helpers stay clean and consistent.
        path_snippet = (fish_dir / "conf.d" / "laxland-path.fish").read_text(encoding="utf-8")
        self.assertIn('fish_add_path --path --prepend "$HOME/.local/bin"', path_snippet)
        custom_loader = (fish_dir / "conf.d" / "__custom__.fish").read_text(encoding="utf-8")
        self.assertIn("__custom__", custom_loader)
        self.assertIn('source "$f"', custom_loader)

    @unittest.skipUnless(shutil.which("fish"), "fish binary not installed")
    def test_fish_syntax_and_runtime_proxy_and_helpers(self):
        from laxland.deploy.deploy import sync_gateway_scripts

        fish_dir = PLUGINS / "fish"
        for rel in (
            "config.fish",
            "conf.d/laxland-path.fish",
            "conf.d/__custom__.fish",
            "completions/laxhelp.fish",
        ):
            check = subprocess.run(
                ["fish", "-n", str(fish_dir / rel)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check.returncode, 0, f"fish -n failed for {rel}: {check.stderr}")

        with TempEnv() as ctx:
            sync_gateway_scripts()
            env = _minimal_env(
                ctx.home,
                {
                    "XDG_CONFIG_HOME": str(ctx.home / ".config"),
                    "XDG_DATA_HOME": str(ctx.home / ".local/share"),
                    "XDG_STATE_HOME": str(ctx.home / ".local/state"),
                },
            )
            # Test proxy on -> status --no-check -> off round-trip inside fish.
            script = (
                f"source {fish_dir / 'config.fish'}; "
                "proxy on 10808; "
                "printf 'ON=%s|%s\\n' \"$http_proxy\" \"$all_proxy\"; "
                "proxy status --no-check; "
                "proxy off; "
                "printf 'OFF=%s|NP=%s\\n' \"$http_proxy\" \"$no_proxy\""
            )
            proc = subprocess.run(
                ["fish", "--no-config", "-c", script],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ON=http://127.0.0.1:10808|socks5h://127.0.0.1:10808", proc.stdout)
            self.assertIn("http_proxy=http://127.0.0.1:10808", proc.stdout)
            self.assertIn("OFF=|NP=localhost,127.0.0.1,::1", proc.stdout)

            # Test y guard when yazi is absent from PATH.
            empty_bin = ctx.home / "empty-bin"
            empty_bin.mkdir()
            no_yazi_env = dict(env, PATH=str(empty_bin))
            y_proc = subprocess.run(
                [shutil.which("fish"), "--no-config", "-c", f"source {fish_dir / 'config.fish'}; y"],
                env=no_yazi_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(y_proc.returncode, 127)
            self.assertIn("yazi is not installed", y_proc.stderr)

            # Test fzf_preview_file_cmd fallback in interactive mode + user override preservation.
            batcat_bin = ctx.home / "batcat-bin"
            batcat_bin.mkdir()
            fake_batcat = batcat_bin / "batcat"
            fake_batcat.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_batcat.chmod(0o755)
            preview_env = dict(env, PATH=str(batcat_bin))
            p_batcat = subprocess.run(
                [
                    shutil.which("fish"),
                    "--no-config",
                    "-i",
                    "-c",
                    f"source {fish_dir / 'config.fish'}; string join ' ' -- $fzf_preview_file_cmd",
                ],
                env=preview_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_batcat.returncode, 0, p_batcat.stderr)
            self.assertEqual(p_batcat.stdout.strip(), "batcat --style=numbers --color=always")

            p_cat = subprocess.run(
                [
                    shutil.which("fish"),
                    "--no-config",
                    "-i",
                    "-c",
                    f"source {fish_dir / 'config.fish'}; string join ' ' -- $fzf_preview_file_cmd",
                ],
                env=no_yazi_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_cat.returncode, 0, p_cat.stderr)
            self.assertEqual(p_cat.stdout.strip(), "cat -n")

            p_user = subprocess.run(
                [
                    shutil.which("fish"),
                    "--no-config",
                    "-i",
                    "-c",
                    f"set -g fzf_preview_file_cmd head -n 40; source {fish_dir / 'config.fish'}; string join ' ' -- $fzf_preview_file_cmd",
                ],
                env=preview_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_user.returncode, 0, p_user.stderr)
            self.assertEqual(p_user.stdout.strip(), "head -n 40")


class TestKittyConfigAndFontFallback(unittest.TestCase):
    def test_kitty_forms_and_manifest(self):
        kitty_dir = PLUGINS / "kitty"
        manifest = tomllib.loads((kitty_dir / "manifest.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["post_install"], "font-fallback")
        self.assertEqual(manifest["post_remove"], "remove-font-fallback")
        self.assertIn("font.conf", manifest["preserve"])

        for form_rel in ("kitty.conf", "__forms__/transparent/kitty.conf"):
            text = (kitty_dir / form_rel).read_text(encoding="utf-8")
            self.assertIn("font_family JetBrains Mono", text)
            self.assertIn("mouse_map ctrl+scroll_up change_font_size all +1.0", text)
            self.assertIn("mouse_map ctrl+scroll_down change_font_size all -1.0", text)
            font_pos = text.index("include font.conf")
            custom_pos = text.index("include __custom__.conf")
            self.assertLess(font_pos, custom_pos, f"{form_rel} must include font.conf before __custom__.conf")

        for custom_rel in ("__custom__.conf", "__forms__/transparent/__custom__.conf"):
            active_lines = [
                ln.strip()
                for ln in (kitty_dir / custom_rel).read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            self.assertEqual(active_lines, [], f"{custom_rel} must stay free of personal overrides")

    def test_kitty_font_probe_helper_argv_and_cases(self):
        from laxland.system.kitty_font import (
            FALLBACK_FONT,
            PREFERRED_FONT,
            format_fallback_tip,
            probe_kitty_font,
        )

        calls = []

        def fake_run_present(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(
                argv, 0, stdout="Maple Mono NF CN,Maple Mono NF CN Medium\nJetBrains Mono\n", stderr=""
            )

        probe = probe_kitty_font(which=lambda cmd: "/usr/bin/fc-list", run=fake_run_present)
        self.assertEqual(calls, [["/usr/bin/fc-list", ":", "family"]])
        self.assertTrue(probe.preferred_installed)
        self.assertFalse(probe.is_fallback)
        self.assertEqual(probe.selected, PREFERRED_FONT)
        self.assertEqual(format_fallback_tip(probe), "")

        def fake_run_missing(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, stdout="JetBrains Mono\nDejaVu Sans Mono\n", stderr="")

        probe_missing = probe_kitty_font(which=lambda cmd: "/usr/bin/fc-list", run=fake_run_missing)
        self.assertFalse(probe_missing.preferred_installed)
        self.assertTrue(probe_missing.is_fallback)
        self.assertEqual(probe_missing.selected, FALLBACK_FONT)
        tip = format_fallback_tip(probe_missing)
        self.assertIn(PREFERRED_FONT, tip)
        self.assertIn(FALLBACK_FONT, tip)

        probe_no_tool = probe_kitty_font(which=lambda cmd: None, run=fake_run_missing)
        self.assertFalse(probe_no_tool.preferred_installed)
        self.assertFalse(probe_no_tool.fc_list_available)
        self.assertEqual(probe_no_tool.selected, FALLBACK_FONT)

    def test_kitty_font_hooks_install_upgrade_preserve_and_remove(self):
        with TempEnv() as ctx:
            install = load_hook("kitty", "font-fallback")
            remove = load_hook("kitty", "remove-font-fallback")
            dest = ctx.env.config_dir / "kitty"
            marker = ctx.home / ".local/state/laxland/kitty-font.owned"
            env_overrides = {
                "LAXLAND_UNIT_DEST": str(dest),
                "XDG_STATE_HOME": str(ctx.home / ".local/state"),
            }
            with patch.dict(os.environ, env_overrides, clear=False):
                # 1. Preferred font missing -> writes JetBrains Mono + prints tip.
                buf = io.StringIO()
                with (
                    patch.object(install.shutil, "which", return_value="/usr/bin/fc-list"),
                    patch.object(
                        install.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess(
                            ["/usr/bin/fc-list", ":", "family"], 0, stdout="JetBrains Mono\n", stderr=""
                        ),
                    ) as mock_run,
                    redirect_stdout(buf),
                ):
                    self.assertEqual(install.main(), 0)
                    mock_run.assert_called_once()
                    self.assertEqual(mock_run.call_args.args[0], ["/usr/bin/fc-list", ":", "family"])

                font_conf = dest / "font.conf"
                self.assertTrue(font_conf.is_file())
                self.assertFalse(font_conf.is_symlink())
                self.assertIn("font_family JetBrains Mono\n", font_conf.read_text(encoding="utf-8"))
                self.assertTrue(marker.is_file())
                self.assertIn("Maple Mono NF CN", buf.getvalue())
                self.assertIn("JetBrains Mono", buf.getvalue())

                # 2. Preferred font installed later -> hook upgrades managed font.conf silently.
                buf2 = io.StringIO()
                with (
                    patch.object(install.shutil, "which", return_value="/usr/bin/fc-list"),
                    patch.object(
                        install.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess(
                            ["/usr/bin/fc-list", ":", "family"],
                            0,
                            stdout="Maple Mono NF CN,Maple Mono NF CN Bold\n",
                            stderr="",
                        ),
                    ),
                    redirect_stdout(buf2),
                ):
                    self.assertEqual(install.main(), 0)

                self.assertIn("font_family Maple Mono NF CN\n", font_conf.read_text(encoding="utf-8"))
                self.assertEqual(buf2.getvalue().strip(), "")

                # 3. Clean remove deletes unchanged font.conf and receipt with zero residue.
                self.assertEqual(remove.main(), 0)
                self.assertFalse(font_conf.exists())
                self.assertFalse(marker.exists())

                # 4. User-edited font.conf is neither clobbered nor deleted.
                dest.mkdir(parents=True, exist_ok=True)
                font_conf.write_text("font_family Fira Code\n", encoding="utf-8")
                with (
                    patch.object(install.shutil, "which", return_value="/usr/bin/fc-list"),
                    patch.object(
                        install.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess(
                            ["/usr/bin/fc-list", ":", "family"], 0, stdout="Maple Mono NF CN\n", stderr=""
                        ),
                    ),
                ):
                    self.assertEqual(install.main(), 0)
                self.assertEqual(font_conf.read_text(encoding="utf-8"), "font_family Fira Code\n")
                self.assertEqual(remove.main(), 0)
                self.assertEqual(font_conf.read_text(encoding="utf-8"), "font_family Fira Code\n")

                # 5. Symlinked font.conf is rejected safely.
                outside = ctx.home / "outside.conf"
                outside.write_text("keep\n", encoding="utf-8")
                font_conf.unlink()
                font_conf.symlink_to(outside)
                self.assertNotEqual(install.main(), 0)
                self.assertEqual(outside.read_text(encoding="utf-8"), "keep\n")

    def test_kitty_plugin_on_form_switch_off_lifecycle(self):
        from laxland.deploy import engine, forms

        with TempEnv() as ctx:
            dest = ctx.env.config_dir / "kitty"
            receipt = ctx.home / ".local/state/laxland/kitty-font.owned"
            vault = ctx.home / ".local/state/laxland/vault/kitty"
            fake_bin = ctx.home / "fake-bin"
            fake_bin.mkdir()
            fake_fc = fake_bin / "fc-list"
            fake_fc.write_text("#!/bin/sh\necho 'Maple Mono NF CN'\n", encoding="utf-8")
            fake_fc.chmod(0o755)

            env_patch = {
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "XDG_STATE_HOME": str(ctx.home / ".local/state"),
            }
            with (
                patch.dict(os.environ, env_patch, clear=False),
                patch.object(engine, "missing_packages", return_value=[]),
                patch.object(forms, "_reload", return_value=True),
            ):
                steps = engine.plugin_on("kitty")
                self.assertTrue(steps and all(s.ok for s in steps), steps)
                self.assertTrue((dest / "font.conf").is_file())
                self.assertIn("font_family Maple Mono NF CN\n", (dest / "font.conf").read_text(encoding="utf-8"))
                self.assertTrue(receipt.is_file())

                # Form switch preserves managed font.conf.
                self.assertTrue(forms.apply_form("kitty", "transparent"))
                self.assertIn("background_opacity 0.75", (dest / "kitty.conf").read_text(encoding="utf-8"))
                self.assertIn("font_family Maple Mono NF CN\n", (dest / "font.conf").read_text(encoding="utf-8"))

                # Disable wipes managed files and removes managed font.conf from vault + receipt.
                off_steps = engine.plugin_off("kitty")
                self.assertTrue(off_steps and all(s.ok for s in off_steps), off_steps)
                remaining_files = (
                    [p for p in dest.rglob("*") if p.is_file() or p.is_symlink()]
                    if dest.exists()
                    else []
                )
                self.assertEqual(remaining_files, [])
                self.assertFalse((dest / "font.conf").exists())
                self.assertFalse((vault / "font.conf").exists())
                self.assertTrue((vault / "__custom__.conf").is_file())
                self.assertFalse(receipt.exists())


if __name__ == "__main__":
    unittest.main()
