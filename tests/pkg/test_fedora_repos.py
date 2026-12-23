"""Fedora third-party repository preflight (RPM Fusion + Terra) contracts."""

import contextlib
import io
import os
import re
import subprocess
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from laxland.deploy.manifest import load_manifest
from laxland.system import doctor, pkg, platform
from tests.utils import TempEnv


def _mk_plugin(root, plugin_id: str, manifest_toml: str) -> None:
    p = root / plugin_id
    p.mkdir(parents=True, exist_ok=True)
    (p / "manifest.toml").write_text(manifest_toml, encoding="utf-8")
    (p / "sample.conf").write_text("ok = true\n", encoding="utf-8")


class TestFedoraRepoDetectionAndMapping(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())
        self.enterContext(patch.object(platform, "_immutable_fedora", return_value=False))
        self.enterContext(patch("shutil.which", return_value=None))
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=44\n", encoding="utf-8")

    def test_parse_dnf_repolist_handles_dnf4_and_dnf5_output(self):
        dnf5_out = (
            "Updating and loading repositories:\n"
            "Repositories loaded.\n"
            "repo id                             repo name\n"
            "fedora                              Fedora 44 - x86_64\n"
            "rpmfusion-free                      RPM Fusion for Fedora 44 - Free\n"
            "updates                             Fedora 44 - x86_64 - Updates\n"
        )
        self.assertEqual(
            platform.parse_dnf_repolist(dnf5_out),
            {"fedora", "rpmfusion-free", "updates"},
        )

        dnf4_out = (
            "repo id               repo name\n"
            "fedora                Fedora 44 - x86_64\n"
            "terra                 Terra 44\n"
        )
        self.assertEqual(platform.parse_dnf_repolist(dnf4_out), {"fedora", "terra"})

    def test_enabled_fedora_repos_probes_dnf_repolist_readonly(self):
        out = "repo id  repo name\nfedora  Fedora 44\nrpmfusion-free  RPM Fusion Free\n"
        with patch.object(
            platform, "_query", return_value=subprocess.CompletedProcess([], 0, out, "")
        ) as query:
            enabled = platform.enabled_fedora_repos()
        self.assertEqual(enabled, {"fedora", "rpmfusion-free"})
        query.assert_called_once_with(["dnf", "repolist", "--enabled"], 15)

        with patch("shutil.which", side_effect=lambda n: "/usr/bin/dnf5" if n == "dnf5" else None), \
             patch.object(
                 platform, "_query", return_value=subprocess.CompletedProcess([], 0, out, "")
             ) as query:
            platform.enabled_fedora_repos()
        query.assert_called_once_with(["dnf5", "repolist", "--enabled"], 15)

    def test_package_to_repo_mapping_priority_and_official_packages(self):
        # Official Fedora packages require no third-party repos and never probe dnf.
        with patch.object(platform, "_query") as query:
            self.assertEqual(
                platform.missing_fedora_repos(["niri", "fish", "kitty", "nautilus", "nautilus-python"]),
                [],
            )
            query.assert_not_called()

        # Multimedia/thumbnailers -> RPM Fusion Free; remaining desktop packages -> Terra.
        missing = platform.missing_fedora_repos(
            plugins={
                "nautilus": ["nautilus", "nautilus-python", "ffmpegthumbnailer"],
                "mpv": ["mpv", "mpv-mpris"],
                "noctalia": ["noctalia", "gtk-layer-shell"],
                "palette": ["matugen"],
            },
            enabled={"fedora", "updates"},
        )
        self.assertEqual([r.id for r in missing], ["rpmfusion-free", "terra"])

        rpmf, terra = missing
        self.assertEqual(rpmf.packages, ("ffmpegthumbnailer", "mpv", "mpv-mpris"))
        self.assertEqual(rpmf.plugins, ("nautilus", "mpv"))
        self.assertEqual(
            rpmf.enable_argv,
            (
                "sudo", "dnf", "install", "-y",
                "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-44.noarch.rpm",
            ),
        )
        self.assertEqual(terra.packages, ("noctalia", "matugen"))
        self.assertEqual(terra.plugins, ("noctalia", "palette"))
        self.assertEqual(
            terra.enable_argv,
            (
                "sudo", "dnf", "install", "-y", "--nogpgcheck", "--repofrompath",
                "terra,https://repos.fyralabs.com/terra44", "terra-release",
            ),
        )

    def test_missing_fedora_repos_filters_already_enabled(self):
        repolist_both = "repo id  repo name\nfedora  Fedora 44\nrpmfusion-free  RPMF\nterra  Terra\n"
        repolist_only_rpmf = "repo id  repo name\nfedora  Fedora 44\nrpmfusion-free  RPMF\n"
        repolist_only_terra = "repo id  repo name\nfedora  Fedora 44\nterra  Terra\n"

        for output, expected_ids in (
            (repolist_both, []),
            (repolist_only_rpmf, ["terra"]),
            (repolist_only_terra, ["rpmfusion-free"]),
        ):
            with self.subTest(expected=expected_ids), patch.object(
                platform, "_query", return_value=subprocess.CompletedProcess([], 0, output, "")
            ):
                missing = platform.missing_fedora_repos(["ffmpegthumbnailer", "matugen"])
                self.assertEqual([r.id for r in missing], expected_ids)

    def test_declarative_manifest_repos_field_validation_and_default(self):
        src = self.ctx.home / "plugins-src"
        _mk_plugin(
            src,
            "media",
            'schemaVersion = 1\nid = "media"\nkinds = ["config"]\n'
            'packages = ["mpv"]\n'
            '[platforms.fedora]\npackages = ["custom-codec"]\nrepos = ["rpmfusion-free", "rpmfusion-nonfree"]\n',
        )
        _mk_plugin(
            src,
            "plain",
            'schemaVersion = 1\nid = "plain"\nkinds = ["config"]\n'
            'packages = ["kitty"]\n'
            '[platforms.fedora]\npackages = ["kitty"]\n',
        )
        media_req = platform.resolve_requirements(load_manifest(src / "media"), "fedora")
        plain_req = platform.resolve_requirements(load_manifest(src / "plain"), "fedora")
        self.assertEqual(media_req.repos, ("rpmfusion-free", "rpmfusion-nonfree"))
        self.assertEqual(plain_req.repos, ())

        missing = platform.missing_fedora_repos(
            plugins={"media": media_req},
            enabled={"fedora"},
        )
        self.assertEqual([r.id for r in missing], ["rpmfusion-free", "rpmfusion-nonfree"])
        self.assertEqual(missing[0].packages, ("custom-codec",))
        self.assertEqual(missing[0].plugins, ("media",))
        self.assertEqual(
            missing[1].enable_argv,
            (
                "sudo", "dnf", "install", "-y",
                "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-44.noarch.rpm",
            ),
        )

        # Invalid repo ID or ubuntu repos must fail manifest validation.
        _mk_plugin(
            src,
            "badrepo",
            'schemaVersion = 1\nid = "badrepo"\nkinds = ["config"]\n'
            '[platforms.fedora]\npackages = ["foo"]\nrepos = ["unknown-repo"]\n',
        )
        with self.assertRaises(ValueError):
            load_manifest(src / "badrepo")

        _mk_plugin(
            src,
            "badubuntu",
            'schemaVersion = 1\nid = "badubuntu"\nkinds = ["config"]\n'
            '[platforms.ubuntu]\npackages = ["foo"]\nrepos = ["terra"]\n',
        )
        with self.assertRaises(ValueError):
            load_manifest(src / "badubuntu")


class TestFedoraRepoInteractiveConsent(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())
        self.enterContext(patch.object(platform, "_immutable_fedora", return_value=False))
        self.enterContext(patch("shutil.which", return_value=None))
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=44\n", encoding="utf-8")

    def test_accept_runs_exact_enable_argv_and_discloses_commands(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(platform, "enabled_fedora_repos", return_value={"fedora", "updates"}), \
             patch.object(pkg, "prompt_confirm", return_value=True) as prompt, \
             patch.object(pkg, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pkg.ensure_fedora_repos(
                plugins={"nautilus": ["ffmpegthumbnailer"], "noctalia": ["noctalia"]}
            )

        self.assertTrue(ok)
        prompt.assert_called_once()
        # Prompt must default to No and be marked destructive so AUTO_YES never bypasses it.
        self.assertEqual(prompt.call_args.args[:2], ("fedora_repo_enable_prompt", "n"))
        self.assertTrue(prompt.call_args.kwargs.get("destructive"))

        self.assertEqual(
            [c.args[0] for c in run.call_args_list],
            [
                [
                    "sudo", "dnf", "install", "-y",
                    "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-44.noarch.rpm",
                ],
                [
                    "sudo", "dnf", "install", "-y", "--nogpgcheck", "--repofrompath",
                    "terra,https://repos.fyralabs.com/terra44", "terra-release",
                ],
            ],
        )
        stdout = out.getvalue()
        self.assertIn("RPM Fusion Free", stdout)
        self.assertIn("Terra (Fyra Labs)", stdout)
        self.assertIn("ffmpegthumbnailer", stdout)
        self.assertIn("nautilus", stdout)
        self.assertIn("rpmfusion-free-release-44.noarch.rpm", stdout)
        self.assertIn("terra-release", stdout)

    def test_decline_runs_zero_repo_commands_and_reports_affected_items(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "prompt_confirm", return_value=False), \
             patch.object(pkg, "run") as run, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pkg.ensure_fedora_repos(plugins={"mpv": ["mpv", "mpv-mpris"]})

        self.assertFalse(ok)
        run.assert_not_called()
        stderr = err.getvalue()
        self.assertIn("mpv", stderr)
        self.assertIn("mpv-mpris", stderr)

    def test_enable_command_failure_stops_and_reports_manual_command(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "prompt_confirm", return_value=True), \
             patch.object(pkg, "run", return_value=subprocess.CompletedProcess([], 1, "", "net err")) as run, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pkg.ensure_fedora_repos(["ffmpegthumbnailer", "matugen"])

        self.assertFalse(ok)
        self.assertEqual(run.call_count, 1)
        self.assertIn("rpmfusion-free-release-44.noarch.rpm", err.getvalue())

    def test_non_interactive_auto_yes_never_mutates_fedora_repos_silently(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"LAXLAND_AUTO_YES": "1"}), \
             patch("sys.stdin.isatty", return_value=False), \
             patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "run") as run, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pkg.ensure_fedora_repos(["ffmpegthumbnailer"])

        self.assertFalse(ok)
        run.assert_not_called()
        self.assertIn("ffmpegthumbnailer", err.getvalue())

    def test_plugin_package_installer_gates_fedora_packages_behind_repo_consent(self):
        src = self.ctx.home / "plugins-src"
        _mk_plugin(
            src,
            "nautilus",
            'schemaVersion = 1\nid = "nautilus"\nkinds = ["config"]\n'
            'packages = ["nautilus", "ffmpegthumbnailer"]\n'
            '[platforms.fedora]\npackages = ["nautilus", "nautilus-python", "ffmpegthumbnailer"]\n',
        )
        self.ctx.env.plugins_src = src

        # Declined: neither repo enablement nor package install runs.
        with patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "prompt_confirm", return_value=False), \
             patch.object(pkg, "run") as run, \
             patch.object(pkg, "install") as install_fn, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            ok = pkg.plugin_package_installer("nautilus", ["nautilus", "ffmpegthumbnailer"])
        self.assertFalse(ok)
        run.assert_not_called()
        install_fn.assert_not_called()
        self.assertIn("ffmpegthumbnailer", err.getvalue())

        # Accepted: exact RPM Fusion enable argv runs first, then package install runs.
        with patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "prompt_confirm", return_value=True), \
             patch.object(pkg, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run, \
             patch.object(pkg, "install", return_value=True) as install_fn, \
             contextlib.redirect_stdout(io.StringIO()):
            ok = pkg.plugin_package_installer("nautilus", ["nautilus", "ffmpegthumbnailer"])
        self.assertTrue(ok)
        run.assert_called_once_with([
            "sudo", "dnf", "install", "-y",
            "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-44.noarch.rpm",
        ])
        install_fn.assert_called_once_with(["nautilus", "ffmpegthumbnailer"])


class TestFedoraDoctorAndPreflight(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())
        self.enterContext(patch.object(platform, "_immutable_fedora", return_value=False))
        self.enterContext(patch("shutil.which", return_value=None))
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=44\n", encoding="utf-8")

    def test_doctor_reports_missing_fedora_repos_readonly(self):
        src = self.ctx.home / "plugins-src"
        _mk_plugin(
            src,
            "mpv",
            'schemaVersion = 1\nid = "mpv"\nkinds = ["config"]\n'
            'packages = ["mpv"]\n'
            '[platforms.fedora]\npackages = ["mpv", "mpv-mpris"]\n',
        )
        _mk_plugin(
            src,
            "noctalia",
            'schemaVersion = 1\nid = "noctalia"\nkinds = ["config"]\n'
            'packages = ["noctalia"]\n'
            '[platforms.fedora]\npackages = ["noctalia"]\n',
        )
        self.ctx.env.plugins_src = src

        repolist = "repo id  repo name\nfedora  Fedora 44\nupdates  Updates\n"
        out = io.StringIO()
        with patch.object(platform, "installed_package_names", return_value=set()), \
             patch.object(platform, "manual_resource_installed", return_value=True), \
             patch.object(
                 platform, "_query", return_value=subprocess.CompletedProcess([], 0, repolist, "")
             ) as query, \
             patch.object(pkg, "run") as pkg_run, \
             contextlib.redirect_stdout(out):
            doctor._check_core_deps(self.ctx.env)

        pkg_run.assert_not_called()
        self.assertEqual([c.args[0] for c in query.call_args_list], [["dnf", "repolist", "--enabled"]])
        text = out.getvalue()
        self.assertIn("rpmfusion-free", text)
        self.assertIn("mpv", text)
        self.assertIn("rpmfusion-free-release-44.noarch.rpm", text)
        self.assertIn("terra", text)
        self.assertIn("noctalia", text)
        self.assertIn("terra-release", text)

        # When both repos are enabled, doctor reports OK and no missing-repo warning.
        repolist_ok = "repo id  repo name\nfedora  Fedora 44\nrpmfusion-free  RPMF\nterra  Terra\n"
        out_ok = io.StringIO()
        with patch.object(platform, "installed_package_names", return_value=set()), \
             patch.object(platform, "manual_resource_installed", return_value=True), \
             patch.object(
                 platform, "_query", return_value=subprocess.CompletedProcess([], 0, repolist_ok, "")
             ), \
             contextlib.redirect_stdout(out_ok):
            doctor._check_core_deps(self.ctx.env)
        ok_text = out_ok.getvalue()
        self.assertIn("RPM Fusion Free", ok_text)
        self.assertIn("Terra (Fyra Labs)", ok_text)
        self.assertNotIn("rpmfusion-free-release-44.noarch.rpm", ok_text)

    def test_tui_preflight_context_and_explicit_consent(self):
        from laxland.tui import runtime_problem

        src = self.ctx.home / "plugins-src"
        _mk_plugin(
            src,
            "nautilus",
            'schemaVersion = 1\nid = "nautilus"\nkinds = ["config"]\n'
            'packages = ["nautilus"]\n'
            '[platforms.fedora]\npackages = ["nautilus", "ffmpegthumbnailer"]\n',
        )
        _mk_plugin(
            src,
            "noctalia",
            'schemaVersion = 1\nid = "noctalia"\nkinds = ["config"]\n'
            'packages = ["noctalia"]\n'
            '[platforms.fedora]\npackages = ["noctalia"]\n',
        )
        self.ctx.env.plugins_src = src

        stub_modules = {}
        if runtime_problem():
            fake_app = types.ModuleType("laxland.tui.app")
            fake_app.TaskScreen = object
            fake_app.plain = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)
            fake_core = types.ModuleType("laxland.tui.flows.core")
            fake_core.Cancelled = type("Cancelled", (Exception,), {})
            fake_core.Session = object
            fake_core._TaskReporter = object
            fake_core._needs_root = lambda _uids: False
            fake_core._run_outcome_task = lambda *a, **kw: None
            stub_modules = {
                "laxland.tui.app": fake_app,
                "laxland.tui.flows.core": fake_core,
            }

        with patch.dict(sys.modules, stub_modules):
            import importlib
            sys.modules.pop("laxland.tui.flows.install", None)
            tui_install = importlib.import_module("laxland.tui.flows.install")
            self.addCleanup(sys.modules.pop, "laxland.tui.flows.install", None)

            selection = {"configs": ["nautilus", "noctalia"], "wallpapers": False, "backup": False}
            with patch.object(platform, "installed_package_names", return_value=set()), \
                 patch.object(platform, "manual_resource_installed", return_value=True), \
                 patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}):
                info = tui_install._build_preflight_context(selection, is_update=False, mode="full")

            self.assertEqual([r.id for r in info["fedora_missing_repos"]], ["rpmfusion-free", "terra"])
            self.assertTrue(info["needs_sudo"])

            # Config-only mode skips package/repo probing.
            with patch.object(platform, "enabled_fedora_repos") as probe:
                cfg_info = tui_install._build_preflight_context(selection, is_update=False, mode="config")
            self.assertEqual(cfg_info["fedora_missing_repos"], [])
            probe.assert_not_called()

            # TUI confirmation defaults to No (default=1) and carries plain commands in context.
            fake_session = MagicMock()
            fake_session.backend.ensure_sudo.return_value = True
            fake_session.confirm.side_effect = [0, 1]  # Start install -> Decline enabling repos
            plan_declined = tui_install._confirm_preflight(fake_session, info, is_update=False, mode="full")
            self.assertIsNotNone(plan_declined)
            self.assertFalse(plan_declined["auto_fedora_repos"])
            second_call = fake_session.confirm.call_args_list[1]
            self.assertEqual(second_call.kwargs.get("default"), 1)
            repo_ctx = "\n".join(second_call.kwargs.get("context", ()))
            self.assertIn("rpmfusion-free-release-44.noarch.rpm", repo_ctx)
            self.assertIn("terra-release", repo_ctx)
            self.assertNotIn("\x1b[", repo_ctx)

            fake_session.confirm.reset_mock()
            fake_session.confirm.side_effect = [0, 0]  # Start install -> Accept enabling repos
            plan_accepted = tui_install._confirm_preflight(fake_session, info, is_update=False, mode="full")
            self.assertIsNotNone(plan_accepted)
            self.assertTrue(plan_accepted["auto_fedora_repos"])

    def test_workflow_enables_fedora_repos_once_or_fails_visibly_on_decline(self):
        from laxland.deploy import workflows

        src = self.ctx.home / "plugins-src"
        _mk_plugin(
            src,
            "mpv",
            'schemaVersion = 1\nid = "mpv"\nkinds = ["config"]\n'
            'packages = ["mpv"]\n'
            '[platforms.fedora]\npackages = ["mpv"]\n',
        )
        self.ctx.env.plugins_src = src

        selection = {"configs": ["mpv"], "wallpapers": False, "backup": False}

        # User declines in upfront preflight -> zero repo-enable commands, workflow reports failure.
        with patch.object(workflows, "get_missing_deps", return_value=[]), \
             patch.object(platform, "installed_package_names", return_value=set()), \
             patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "run") as pkg_run, \
             patch.object(pkg, "install") as pkg_install, \
             patch.object(workflows, "_sync_gateway_scripts"), \
             patch.object(workflows, "render_completion_screen"), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            ok = workflows.install_configs_workflow(
                "full", selection=selection, auto_fedora_repos=False
            )
        self.assertFalse(ok)
        pkg_run.assert_not_called()
        pkg_install.assert_not_called()

        # User accepts -> repo enabled exactly once upfront, then plugin installs packages cleanly.
        installed: set[str] = set()

        def fake_install(pkgs, **_kwargs):
            installed.update(pkgs)
            return True

        with patch.object(workflows, "get_missing_deps", return_value=[]), \
             patch.object(platform, "installed_package_names", side_effect=lambda *_a, **_kw: set(installed)), \
             patch.object(platform, "enabled_fedora_repos", return_value={"fedora"}), \
             patch.object(pkg, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as pkg_run, \
             patch.object(pkg, "install", side_effect=fake_install) as pkg_install, \
             patch.object(workflows, "_sync_gateway_scripts"), \
             patch.object(workflows, "_finish_successful_deploy"), \
             contextlib.redirect_stdout(io.StringIO()):
            ok = workflows.install_configs_workflow(
                "full", selection=selection, auto_fedora_repos=True
            )
        self.assertTrue(ok)
        pkg_run.assert_called_once_with([
            "sudo", "dnf", "install", "-y",
            "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-44.noarch.rpm",
        ])
        pkg_install.assert_called_once_with(["mpv"])

    def test_shipped_nautilus_and_mpv_manifests_map_to_rpmfusion_free(self):
        from laxland.deploy import catalog

        nautilus_reqs = platform.resolve_requirements(catalog.load_plugin("nautilus"), "fedora")
        mpv_reqs = platform.resolve_requirements(catalog.load_plugin("mpv"), "fedora")
        self.assertTrue(nautilus_reqs.supported)
        self.assertTrue(mpv_reqs.supported)

        missing = platform.missing_fedora_repos(
            plugins={"nautilus": nautilus_reqs, "mpv": mpv_reqs},
            enabled={"fedora", "updates"},
            release_version="44",
            manager="dnf",
        )
        self.assertEqual([r.id for r in missing], ["rpmfusion-free"])
        self.assertEqual(set(missing[0].plugins), {"nautilus", "mpv"})
        self.assertEqual(set(missing[0].packages), {"ffmpegthumbnailer", "mpv", "mpv-mpris"})


if __name__ == "__main__":
    unittest.main()
