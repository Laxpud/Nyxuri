"""Shared package adapter contracts: argv, failure propagation and probe scope."""

import contextlib
import io
import subprocess
import unittest
from unittest.mock import patch

from laxland.system import pkg
from laxland.system import pkg as cli
from laxland.system.pkg import DependencyProbe
from tests.utils import TempEnv
# Imports consolidated from the dissolved bugfix ledger.
import json
import os
import sys
from pathlib import Path



class TestPackageAdapter(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.env.__enter__()
        self.addCleanup(self.env.__exit__, None, None, None)

    def test_install_command_shapes(self):
        cases = [
            ("pacman", "repo", ["sudo", "pacman", "-S", "--needed", "--noconfirm", "fish"]),
            ("paru", "aur", ["paru", "-S", "--needed", "--noconfirm", "fish"]),
            ("yay", "repo", ["yay", "-S", "--needed", "--noconfirm", "fish"]),
            ("shelly", "repo", ["shelly", "install", "standard", "--no-confirm", "fish"]),
            ("shelly", "aur", ["shelly", "install", "aur", "--no-confirm", "fish"]),
        ]
        for manager, source, expected in cases:
            with self.subTest(manager=manager, source=source), \
                 patch("laxland.system.pkg._filter_missing_packages", side_effect=lambda pkgs: pkgs), \
                 patch("laxland.system.pkg.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess(expected, 0)
                self.assertTrue(pkg.install(["fish", "fish"], source=source, manager=manager))
                run.assert_called_once_with(expected, check=False, capture_output=False, text=True, timeout=1800)

    def test_remove_and_upgrade_commands(self):
        self.assertEqual(pkg.command("remove", ["fish"], manager="pacman"), ["sudo", "pacman", "-Rns", "fish"])
        self.assertEqual(pkg.command("remove", ["fish"], manager="shelly"), ["shelly", "remove", "standard", "fish"])
        self.assertEqual(pkg.command("upgrade", manager="shelly"), ["shelly", "upgrade", "all"])
        self.assertEqual(pkg.command("upgrade", manager="yay"), ["yay", "-Syu"])
        with self.assertRaises(ValueError):
            pkg.command("install", ["aur-pkg"], source="aur", manager="pacman")

    def test_failure_and_timeout_are_not_success(self):
        for failure in (subprocess.CompletedProcess([], 1), subprocess.TimeoutExpired([], 1800), FileNotFoundError("missing")):
            with self.subTest(failure=failure), patch("laxland.system.pkg.subprocess.run") as run:
                if isinstance(failure, Exception):
                    run.side_effect = failure
                else:
                    run.return_value = failure
                self.assertFalse(pkg.install(["fish"], manager="pacman"))

    def test_upgrade_cancellation_does_not_retry_with_another_manager(self):
        with patch("laxland.system.pkg.preferred_manager", return_value="shelly"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 130)) as run:
            self.assertEqual(cli.main(["upgrade"]), 130)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ["shelly", "upgrade", "all"])

    def test_signal_exit_uses_shell_status(self):
        with patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], -2)):
            self.assertEqual(pkg.run(["paru", "-Syu"]).returncode, 130)

    def test_flatpak_remote_failure_stops_install(self):
        with patch("shutil.which", return_value="/usr/bin/flatpak"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 1)) as run:
            self.assertFalse(pkg.install_flatpaks(["com.qq.QQ"]))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ["flatpak", "remote-add", "--system", "--if-not-exists", "flathub", pkg.FLATHUB_REMOTE_URL])

    def test_probe_caches_only_within_one_inspection(self):
        with patch("shutil.which", return_value="/usr/bin/pacman"), \
             patch("laxland.system.platform.subprocess.run", side_effect=[
                 subprocess.CompletedProcess([], 0, "old\n"),
                 subprocess.CompletedProcess([], 0, "old\nnew\n"),
             ]) as run:
            first = DependencyProbe()
            self.assertEqual(first.packages, {"old"})
            self.assertEqual(first.packages, {"old"})
            self.assertEqual(DependencyProbe().packages, {"old", "new"})
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args, (["pacman", "-Qq"],))
        self.assertEqual(run.call_args.kwargs["timeout"], 30)

    def test_search_preserves_source_and_uses_bounded_query(self):
        with patch("laxland.system.pkg.preferred_manager", return_value="paru"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "some-app\n", "")) as run, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["search", "aur", "some"]), 0)
        self.assertEqual(output.getvalue(), "[AUR] some-app\n")
        self.assertEqual(run.call_args.args[0], ["paru", "-Ssq", "--aur", "--", "some"])
        self.assertEqual(run.call_args.kwargs["timeout"], 30)

    def test_installer_reports_failed_dependency_batch(self):
        from laxland.system.pkg import install_selected_deps
        with patch("laxland.system.pkg.preferred_manager", return_value="pacman"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 7)) as run:
            self.assertFalse(install_selected_deps(["fish"]))
        self.assertEqual(run.call_args.args[0], ["sudo", "pacman", "-S", "--needed", "--noconfirm", "fish"])

    def test_shelly_search_decodes_structured_names(self):
        with patch("laxland.system.pkg.preferred_manager", return_value="shelly"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 0, '[{"Name":"sample-bin","Description":"Name is not a package"}]', "")) as run, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["search", "aur sample"]), 0)
        self.assertEqual(output.getvalue(), "[AUR] sample-bin\n")
        self.assertEqual(run.call_args.args[0], ["shelly", "search", "aur", "--json", "--", "sample"])

    def test_block_page_is_not_a_package_list(self):
        with patch("laxland.system.pkg.preferred_manager", return_value="shelly"), \
             patch("laxland.system.pkg.subprocess.run", return_value=subprocess.CompletedProcess([], 0, '<html>Blocked</html>', "")), \
             contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["search", "aur sample"]), 1)
        self.assertEqual(output.getvalue(), "")

    def test_selected_sources_reach_shelly_install(self):
        with patch("laxland.system.pkg.preferred_manager", return_value="shelly"), \
             patch("laxland.system.pkg.subprocess.run", side_effect=[
                 subprocess.CompletedProcess([], 0, "fish\n", ""),
                 subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0),
             ]) as run:
            self.assertEqual(cli.main(["install", "repo/fish", "aur/sample-bin"]), 0)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["pacman", "-Slq"], ["shelly", "install", "standard", "fish"],
            ["shelly", "install", "aur", "sample-bin"],
        ])

    def test_tool_help_does_not_create_deployment_state(self):
        from pathlib import Path
        import os
        import sys
        before = set(self.env.home.rglob("*"))
        result = subprocess.run([sys.executable, "-m", "laxland", "clean", "--help"],
                                cwd=Path(__file__).resolve().parents[2],
                                env=dict(os.environ), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("clean", result.stdout)
        self.assertEqual(set(self.env.home.rglob("*")), before)


class TestPackageArgv(unittest.TestCase):
    def setUp(self):
        self.enterContext(TempEnv())

    def test_scalar_packages_is_not_split_into_characters(self):
        from laxland.system import pkg
        with patch.object(pkg, "preferred_manager", return_value="pacman"):
            argv = pkg.command("install", "fish")
        self.assertEqual(argv[-1], "fish")
        self.assertNotIn("f", argv)
        with patch.object(pkg, "preferred_manager", return_value="pacman"), \
             patch.object(pkg, "_filter_missing_packages", side_effect=lambda pkgs: pkgs), \
             patch.object(pkg, "run", return_value=type("R", (), {"returncode": 0})()) as runner:
            pkg.install("fish")
        self.assertEqual(runner.call_args.args[0][-1], "fish")

    def test_install_skips_packages_satisfied_by_provides(self):
        from laxland.system import pkg
        with patch("shutil.which", return_value="/usr/bin/pacman"), \
             patch.object(pkg, "preferred_manager", return_value="pacman"), \
             patch.object(pkg, "run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            self.assertTrue(pkg.install(["vim"]))
        runner.assert_called_once_with(["pacman", "-T", "--", "vim"], capture=True, timeout=pkg.QUERY_TIMEOUT)

    def test_install_filters_satisfied_packages_from_mixed_batch(self):
        from laxland.system import pkg
        with patch("shutil.which", return_value="/usr/bin/pacman"), \
             patch.object(pkg, "preferred_manager", return_value="pacman"), \
             patch.object(pkg, "run") as runner:
            runner.side_effect = [
                subprocess.CompletedProcess([], 127, "fish\n", ""),
                subprocess.CompletedProcess([], 0, "", ""),
            ]
            self.assertTrue(pkg.install(["vim", "fish"]))
        self.assertEqual([c.args[0] for c in runner.call_args_list], [
            ["pacman", "-T", "--", "vim", "fish"],
            ["sudo", "pacman", "-S", "--needed", "--noconfirm", "fish"],
        ])

    def test_probe_recognizes_packages_satisfied_by_provides(self):
        with patch("shutil.which", return_value="/usr/bin/pacman"), \
             patch("laxland.system.platform.installed_package_names", return_value={"gvim"}), \
             patch("laxland.system.pkg.timed_run", return_value=subprocess.CompletedProcess([], 0, "", "")) as trun:
            self.assertTrue(DependencyProbe(platform="arch").installed("vim"))
        self.assertEqual(trun.call_args.args[0], ["pacman", "-T", "--", "vim"])

    def test_shelly_aur_search_passes_the_separator(self):
        from laxland.system import pkg as cli
        with patch.object(cli, "preferred_manager", return_value="shelly"):
            with patch.object(cli, "run", return_value=type("R", (), {"returncode": 1, "stdout": "", "stderr": ""})()) as runner:
                cli.search("aur --regex")
        argv = runner.call_args.args[0]
        self.assertIn("--", argv)
        self.assertEqual(argv[-1], "--regex")

    def test_shelly_remove_classifies_aur_operands(self):
        from laxland.system import pkg as cli
        with patch.object(cli, "preferred_manager", return_value="shelly"), \
             patch.object(cli, "run") as runner:
            runner.side_effect = [
                type("R", (), {"returncode": 0, "stdout": "repo-pkg\n", "stderr": ""})(),
                type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            ]
            rc = cli.main(["remove", "aur-pkg"])
            calls = [call.args[0] for call in runner.call_args_list]
        self.assertEqual(rc, 0)
        self.assertEqual(calls[-1][:3], ["shelly", "remove", "aur"])


class TestNativePackageAdapters(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())
        self.enterContext(patch("shutil.which", return_value=None))
        self.enterContext(patch.object(pkg.hosts, "_immutable_fedora", return_value=False))

    def set_release(self, distro):
        self.ctx.release.write_text({"fedora": "ID=fedora\nVERSION_ID=44\n", "ubuntu": "ID=ubuntu\n"}[distro])

    @staticmethod
    def result(output="", rc=0, error=""):
        return subprocess.CompletedProcess([], rc, output, error)

    def test_remove_and_upgrade_have_no_extra_removals(self):
        for platform, manager in (("ubuntu", "apt"), ("fedora", "dnf"), ("fedora", "dnf5")):
            self.set_release(platform)
            exe = "apt-get" if manager == "apt" else manager
            option = [] if manager == "apt" else ["--setopt=clean_requirements_on_remove=False"]
            with self.subTest(manager=manager), patch.object(pkg, "run", return_value=self.result()) as run:
                self.assertTrue(pkg.remove("fish", manager=manager))
                self.assertEqual(run.call_args.args[0], ["sudo", exe, *option, "remove", "-y", "--", "fish"])
                self.assertTrue(pkg.upgrade(manager=manager))
                self.assertEqual(run.call_args.args[0], ["sudo", exe, "upgrade", "-y"])
                self.assertTrue(pkg.upgrade(manager=manager, automatic=False))
                self.assertEqual(run.call_args.args[0], ["sudo", exe, "upgrade"])

    def test_apt_accepts_index_backed_phased_and_pinned_versions(self):
        self.set_release("ubuntu")
        policy = "  Candidate: 3\n  Version table:\n     3 500 (phased 30%)\n        500 http://example.test index\n *** 2 100\n        100 /var/lib/dpkg/status\n     1 500\n        500 file:/repo index\n"
        with patch.object(pkg.hosts, "installed_package_names", return_value={"already", "pinned"}), \
             patch.object(pkg, "run", side_effect=[self.result(" 500 http://example.test index"), self.result(policy),
                                                   self.result(policy), self.result()]) as run:
            self.assertTrue(pkg.install(["already", "pinned=1", "fish", "fish"]))
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ["apt-cache", "policy"], ["apt-cache", "policy", "--", "pinned"],
                ["apt-cache", "policy", "--", "fish"], ["sudo", "apt-get", "install", "-y", "--", "pinned=1", "fish"],
            ])

    def test_apt_rejects_missing_indexes_status_only_and_absent_candidate(self):
        self.set_release("ubuntu")
        for outputs in ([" 100 /var/lib/dpkg/status"],
                        [" 500 https://repo", " Candidate: (none)\n 1 500\n 500 https://repo"],
                        [" 500 https://repo", " Candidate: 3\n *** 3 100\n 100 /var/lib/dpkg/status\n 2 500\n 500 https://repo"]):
            with self.subTest(outputs=outputs), patch.object(pkg.hosts, "installed_package_names", return_value=set()), \
                 patch.object(pkg, "run", side_effect=[self.result(out) for out in outputs]) as run:
                self.assertFalse(pkg.install("fish"))
                self.assertTrue(all(c.args[0][0] == "apt-cache" for c in run.call_args_list))

    def test_fedora_matugen_rpm_must_accept_the_shell_palette_option(self):
        requirements = pkg.hosts.PackageRequirements(packages_repo=["matugen"])
        probe = DependencyProbe("fedora")
        for code in (0, 2):
            with self.subTest(code=code), patch.object(probe, "installed", return_value=True), \
                 patch.object(pkg, "run", return_value=self.result(rc=code)) as run:
                problems = probe.missing(requirements)
                self.assertEqual(bool(problems), bool(code))
                if code:
                    self.assertIn("--source-color-index", problems[0])
                run.assert_called_once_with(["matugen", "--source-color-index", "0", "image", "--help"], capture=True, timeout=5)

    def test_eol_fedora_stops_before_rpm_or_dnf(self):
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=43\n")
        with patch.object(pkg, "run") as run, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertNotEqual(pkg.main(["install", "fish"]), 0)
            self.assertIn("Fedora 43 is end of life", err.getvalue())
            run.assert_not_called()

    def test_fedora_batch_filters_installed_duplicates_and_ffmpeg_provider(self):
        self.set_release("fedora")
        with patch("shutil.which", side_effect=lambda n: "/bin/ffmpeg" if n == "ffmpeg" else None), \
             patch.object(pkg, "run", side_effect=[self.result(), self.result(rc=1), self.result(rc=1),
                                                   self.result("fish\n\nfish\n"), self.result()]) as run:
            self.assertTrue(pkg.install(["already", "ffmpeg-free", "fish", "fish"], automatic=False))
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ["rpm", "-q", "--", "already"], ["rpm", "-q", "--", "ffmpeg-free"], ["rpm", "-q", "--", "fish"],
                ["dnf", "--cacheonly", "repoquery", "--available", "--queryformat", "%{name}\\n", "fish"],
                ["sudo", "dnf", "install", "--", "fish"],
            ])

    def test_fedora_cache_failure_is_distinct_from_missing_name(self):
        self.set_release("fedora")
        for result, diagnostic in ((self.result("fish\n\n"), "Not available"),
                                   (self.result(rc=1, error="missing cache"), "missing cache"),
                                   (self.result(error="Ignoring repositories: updates"), "Ignoring")):
            with patch.object(pkg, "_rpm_installed", return_value=False), \
                 patch.object(pkg, "run", return_value=result) as run, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertFalse(pkg.install(["fish", "other"]))
                self.assertIn(diagnostic, err.getvalue())
                self.assertEqual(run.call_args.args[0][:3], ["dnf", "--cacheonly", "repoquery"])
                self.assertEqual(run.call_count, 1)

    def test_bad_operands_and_aur_batches_never_reach_a_manager(self):
        for distro in ("ubuntu", "fedora"):
            self.set_release(distro)
            with self.subTest(distro=distro), patch.object(pkg, "run") as run:
                for bad in ("-y", "pkg*", "pkg\nname", "../file", "@group", "name;cmd"):
                    self.assertFalse(pkg.install(["fish", bad]))
                self.assertFalse(pkg.install("fish", source="aur", manager="yay"))
                self.assertNotEqual(pkg.main(["install", "repo/fish", "aur/other"]), 0)
                self.assertNotEqual(pkg.main(["remove", "aur/fish"]), 0)
                run.assert_not_called()

    def test_fedora_search_and_information_use_only_cached_metadata(self):
        self.set_release("fedora")
        with patch.object(pkg, "run", side_effect=[self.result("=== Name Matched ===\nfish.x86_64 : Friendly shell\n"),
                                                   self.result(rc=1), self.result("fish info\n")]) as run, \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pkg.search("repo fish"), 0)
            self.assertEqual(pkg.info("fish"), 0)
            self.assertIn("[DNF] fish\n", out.getvalue())
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ["dnf", "--cacheonly", "search", "--", "fish"], ["rpm", "-qi", "--", "fish"],
                ["dnf", "--cacheonly", "info", "--", "fish"],
            ])

    def test_clean_only_discards_downloaded_packages(self):
        from laxland.system import clean

        for distro, argv in (("ubuntu", ["apt-get", "clean"]), ("fedora", ["dnf", "clean", "packages"])):
            self.set_release(distro)
            with self.subTest(distro=distro), patch.object(clean, "HOME", self.ctx.home), patch.object(clean, "act") as act:
                tasks = {task["key"]: task for task in clean.build_tasks({}, [])}
                self.assertNotIn("orphans", tasks)
                tasks["scc"]["run"]()
                act.assert_called_once_with(argv, sudo=True)
