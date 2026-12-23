"""External render and plugin installs may only withdraw files they actually created."""
import os
import subprocess
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.desktop.hooks import PLUGINS, load_hook
from tests.utils import TempEnv


class TestFisher(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv())
        self.install = load_hook("fish", "install-fisher")
        self.remove = load_hook("fish", "remove-fisher")
        self.fish, self.marker = self.install.fish_paths()
        self.fish.mkdir(parents=True)
        self.enterContext(patch.object(self.install.shutil, "which", return_value="/usr/bin/fish"))
        self.fetch = self.enterContext(patch.object(self.install, "fetch_raw_with_fallback", return_value=True))
        self.extra = None
        self.run = self.enterContext(patch.object(subprocess, "run", side_effect=self._stage))

    def _stage(self, argv, *, env, cwd, timeout, check):
        self.assertEqual(argv[:3], ["fish", "--no-config", "-c"])
        self.assertEqual(argv[4], "--")
        self.assertEqual(argv[7:], list(self.install.PLUGINS))
        root, bootstrap, payload = Path(env["HOME"]), Path(argv[5]), Path(argv[6])
        self.assertEqual(cwd, root)
        self.assertNotEqual(root, self.env.home)
        self.fetch.assert_called_with("jorgebucaran/fisher", self.install.BOOTSTRAP_COMMIT, "functions/fisher.fish",
                                     bootstrap, self.install.BOOTSTRAP_SHA256)
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
            self.assertTrue(Path(env[key]).is_relative_to(root))
        self.assertTrue(payload.is_relative_to(root))
        for folder, filename in (("functions", "fisher"), ("conf.d", "fzf"), ("completions", "fisher")):
            (payload / folder).mkdir()
            (payload / folder / f"{filename}.fish").write_text("bundled")
        for name in ("fish_plugins", "fish_variables"):
            (payload / name).write_text("staged private data")
        if self.extra:
            self.extra(payload)
        return subprocess.CompletedProcess(argv, 0)

    def test_isolation_and_selective_removal(self):
        for name in ("fish_plugins", "fish_variables"):
            (self.fish / name).write_text("personal")
        (self.fish / "functions").mkdir()
        personal = self.fish / "functions/user.fish"
        personal.write_text("mine")
        self.assertEqual(self.install.main(), 0)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.install.main(), 0)
        (self.fish / "conf.d/fzf.fish").write_text("modified")
        self.assertEqual(self.remove.main(), 0)
        self.assertEqual(personal.read_text(), "mine")
        self.assertEqual((self.fish / "conf.d/fzf.fish").read_text(), "modified")
        for name in ("fish_plugins", "fish_variables"):
            self.assertEqual((self.fish / name).read_text(), "personal")
        self.assertFalse((self.fish / "functions/fisher.fish").exists())
        self.assertFalse(self.marker.exists())

    def test_personal_files_and_symlinks_are_never_adopted(self):
        (self.fish / "functions").mkdir()
        personal = self.fish / "functions/fisher.fish"
        personal.write_text("mine")
        self.assertNotEqual(self.install.main(), 0)
        self.assertEqual(personal.read_text(), "mine")
        self.assertFalse((self.fish / "conf.d/fzf.fish").exists())
        personal.write_text("bundled")
        self.extra = lambda payload: (payload / "functions/escape").symlink_to(personal)
        self.assertNotEqual(self.install.main(), 0)
        self.extra = None
        self.assertEqual(self.install.main(), 0)
        self.assertEqual(self.remove.main(), 0)
        self.assertEqual(personal.read_text(), "bundled")
        (self.fish / "conf.d").rmdir()
        (self.fish / "conf.d").symlink_to(self.env.home)
        self.assertNotEqual(self.install.main(), 0)
        self.assertFalse((self.env.home / "fzf.fish").exists())


class TestNoctalia(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv())
        self.render = load_hook("noctalia", "render-gtk")
        self.remove = load_hook("noctalia", "remove-gtk-css")
        self.css, self.marker = self.render.paths()

    def test_daemon_not_transient_client_or_other_uid(self):
        proc = self.env.home / "proc"
        entry = proc / "100"
        entry.mkdir(parents=True)
        (entry / "exe").symlink_to("/usr/bin/noctalia")
        args = entry / "cmdline"
        args.write_bytes(b"noctalia\0msg\0status\0")
        self.assertFalse(self.render.daemon_running(proc))
        args.write_bytes(b"/usr/bin/noctalia\0")
        self.assertTrue(self.render.daemon_running(proc))
        with patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assertFalse(self.render.daemon_running(proc))

    def test_absent_daemon_defers_but_failed_ipc_is_not_success(self):
        with patch.object(self.render, "daemon_running", return_value=False), patch.object(subprocess, "run") as run:
            self.assertEqual(self.render.main(), 0)
            run.assert_not_called()
        with patch.object(self.render, "daemon_running", return_value=True), \
             patch.object(self.render.shutil, "which", return_value="/usr/bin/noctalia"), \
             patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["noctalia"])) as run:
            self.assertNotEqual(self.render.main(), 0)
            run.assert_called_once_with(["noctalia", "msg", "config-reload"], timeout=15, check=True, capture_output=True)
        self.assertFalse(self.marker.exists())

    def test_render_and_remove_require_actual_output_identity(self):
        def fake_run(argv, *, timeout, check, capture_output):
            if argv == ["noctalia", "msg", "templates-apply"]:
                for path in self.css.values():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("/* rendered */")
            else:
                self.assertEqual(argv, ["noctalia", "msg", "config-reload"])
        with patch.object(self.render, "daemon_running", return_value=True), \
             patch.object(self.render.shutil, "which", return_value="/usr/bin/noctalia"), \
             patch.object(subprocess, "run", side_effect=fake_run) as run:
            self.assertEqual(self.render.main(), 0)
            self.assertEqual(run.call_count, 2)
            gtk3 = self.css["gtk-3.0"]
            gtk3.write_text("@define-color accent_bg_color red;")
            dark = gtk3.parent / "gtk-dark.css"
            dark.symlink_to("gtk.css")
            self.assertEqual(self.render.main(), 0)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(self.remove.main(), 0)
        self.assertTrue(dark.is_symlink())
        self.assertEqual(gtk3.read_text(), "@define-color accent_bg_color red;")
        self.assertFalse(self.css["gtk-4.0"].exists())


class TestDesktopBlueprints(unittest.TestCase):
    def test_shared_targets_only_seed_missing_files(self):
        from laxland.deploy.deploy import merge_deploy_plugin
        from laxland.deploy.manifest import living_path, load_manifest
        with TempEnv() as env:
            for name, target, foreign, seeded in (
                ("fcitx5-rime", "fcitx5", "profile", "conf/classicui.conf"),
                ("xdg-desktop-portal", "xdg-desktop-portal", "portals.conf", "niri-portals.conf"),
            ):
                with self.subTest(plugin=name):
                    manifest = load_manifest(PLUGINS / name)
                    self.assertTrue(manifest.merge)
                    dest = living_path(manifest, env.env.config_dir)
                    self.assertEqual(dest.name, target)
                    dest.mkdir()
                    (dest / foreign).write_text("personal")
                    self.assertIn(seeded, merge_deploy_plugin(name, manifest))
                    self.assertEqual((dest / foreign).read_text(), "personal")
        self.assertFalse((PLUGINS / "xdg-desktop-portal/portals.conf").exists())

    def test_only_registered_unmodified_global_portal_override_is_retired(self):
        import hashlib
        with TempEnv() as env:
            hook = load_hook("xdg-desktop-portal", "retire-global")
            dest = env.home / ".config/xdg-desktop-portal"
            dest.mkdir()
            path = dest / "portals.conf"
            stock = (PLUGINS / "xdg-desktop-portal/niri-portals.conf").read_bytes()
            # Use a fixture hash; hash and the previous ownership record must both agree.
            proof = hashlib.sha256(stock).hexdigest()
            with patch.object(hook, "STOCK", proof), patch.object(hook, "get_plugin") as previous:
                previous.return_value = None
                path.write_bytes(stock)
                self.assertEqual(hook.main(), 0)
                self.assertTrue(path.exists())
                previous.return_value = {"files": {"portals.conf": proof}}
                path.write_bytes(b"personal")
                self.assertEqual(hook.main(), 0)
                self.assertEqual(path.read_bytes(), b"personal")
                path.write_bytes(stock)
                self.assertEqual(hook.main(), 0)
                self.assertFalse(path.exists())

    def test_config_dialects_and_declared_runtime_paths(self):
        with TempEnv():
            def manifest(name):
                return tomllib.loads((PLUGINS / name / "manifest.toml").read_text())
            self.assertIn("fish_plugins", manifest("fish")["preserve"])
            self.assertIn("icons.kdl", manifest("niri")["preserve"])
            self.assertEqual(set(manifest("noctalia")["preserve_values"]["noctalia-config.toml"]),
                             {"enable_ddcutil", "builtin_ids"})
            for form in ("kitty.conf", "__forms__/transparent/kitty.conf"):
                kitty = (PLUGINS / "kitty" / form).read_text()
                self.assertIn("mouse_map ctrl+scroll_up change_font_size all +1.0", kitty)
                self.assertIn("mouse_map ctrl+scroll_down change_font_size all -1.0", kitty)
                for key in ("equal", "minus", "0"):
                    self.assertIn(f"map ctrl+{key} change_font_size", kitty)
            niri = (PLUGINS / "niri/config.kdl").read_text()
            self.assertIn('GTK_IM_MODULE "fcitx"', niri)
            self.assertIn('include optional=true "icons.kdl"', niri)
            self.assertIn('"systemctl" "--user" "--no-block" "start" "xdg-desktop-portal-gtk.service"', niri)
            gtk3 = (PLUGINS / "theme/gtk-3.0.css").read_text()
            self.assertNotIn("color-mix(", gtk3)
            self.assertEqual(gtk3.count("mix("), 2)
