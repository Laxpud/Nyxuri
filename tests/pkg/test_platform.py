"""Platform selection, native databases and portable resource contracts."""

import subprocess
import unittest
from unittest.mock import patch

from nyxuri.deploy.manifest import load_manifest
from nyxuri.system import platform
from nyxuri.system.env import AUR_DEPS, CORE_DEPS
from tests.utils import TempEnv


class TestPlatform(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())

    def test_release_precedes_incidental_tools(self):
        for release, expected in (("ID=kubuntu", "ubuntu"), ('ID=mint\nID_LIKE="debian ubuntu"', "ubuntu"),
                                  ("ID=cachyos", "arch"), ('ID=x\nID_LIKE="arch"', "arch"),
                                  ("ID=rhel\nID_LIKE=fedora", "unsupported"), ("", "arch")):
            with self.subTest(release=release), patch("shutil.which", return_value="/bin/pacman"), \
                 patch("pathlib.Path.exists", return_value=False):
                self.ctx.release.write_text(release)
                self.assertEqual(platform.current_platform(), expected)
        self.ctx.release.write_text("ID=custom")
        with patch("pathlib.Path.exists", return_value=True):
            self.assertEqual(platform.current_platform(), "arch")

    def test_fedora_static_immutable_markers_skip_bootc(self):
        for variant in ("silverblue", "kinoite", "sericea", "onyx", "sway-atomic", "budgie-atomic",
                        "cosmic-atomic", "iot", "coreos", "workstation"):
            with self.subTest(variant=variant), patch("pathlib.Path.exists", return_value=variant == "workstation"), \
                 patch.object(platform, "_query") as query:
                self.ctx.release.write_text(f"ID=fedora\nVARIANT_ID={variant}\n")
                self.assertEqual(platform.current_platform(), "unsupported")
                self.assertIn("rpm-ostree or bootc", platform.unsupported_platform_reason())
                query.assert_not_called()

    def test_installed_bootc_does_not_imply_booted(self):
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=44\nVARIANT_ID=workstation\n")
        for booted, expected in (("{}", "unsupported"), ("null", "fedora")):
            result = subprocess.CompletedProcess([], 0, '{"status":{"booted":' + booted + '}}', "")
            with self.subTest(booted=booted), patch("pathlib.Path.exists", return_value=False), \
                 patch("shutil.which", return_value="/bin/bootc"), patch.object(platform, "_query", return_value=result) as query:
                self.assertEqual(platform.current_platform(), expected)
                query.assert_called_once_with(["bootc", "status", "--json"], 5)

    def test_native_database_names(self):
        with patch.object(platform, "_query", side_effect=[
            subprocess.CompletedProcess([], 0, "ii  alpha:amd64\nii  beta:i386\nrc  gone\nii  fish\niF  broken\n"),
            subprocess.CompletedProcess([], 0, "amd64\n"),
        ]) as query:
            self.assertEqual(platform.installed_package_names("ubuntu"), {"alpha", "alpha:amd64", "beta:i386", "fish"})
            self.assertEqual([call.args[0] for call in query.call_args_list], [
                ["dpkg-query", "-W", "-f=${db:Status-Abbrev} ${binary:Package}\\n"], ["dpkg", "--print-architecture"]])
        for distro, argv in (("arch", ["pacman", "-Qq"]), ("fedora", ["rpm", "-qa", "--qf", "%{NAME}\\n"])):
            with patch.object(platform, "_query", return_value=subprocess.CompletedProcess([], 0, "fish\n\nfish\n")) as query:
                self.assertEqual(platform.installed_package_names(distro), {"fish"})
                self.assertEqual(query.call_args.args[0], argv)

    def test_mapping_does_not_guess_native_or_flatpak_support(self):
        from dataclasses import replace
        manifest = replace(load_manifest(self.ctx.env.plugins_src / "fish"), platforms={},
                           packages_repo=["arch-name"], packages_aur=["aur-name"], packages_flatpak=["org.Example"])
        for mapping in ({}, {"reason": "notes"}, {"supported": True}, {"supported": False, "packages": ["fish"]}):
            m = replace(manifest, platforms={"fedora": mapping})
            self.assertFalse(platform.resolve_requirements(m, "fedora").supported)
        self.assertFalse(platform.resolve_requirements(manifest, "ubuntu").supported)
        m = replace(manifest, platforms={"ubuntu": {"packages": []}, "fedora": {"manual": ["fish"], "packages_flatpak": []}})
        self.assertEqual(platform.resolve_requirements(m, "ubuntu").packages_flatpak, ["org.Example"])
        self.assertEqual(platform.resolve_requirements(m, "fedora").description(), ["manual: fish"])
        self.assertEqual(platform.resolve_requirements(m, "arch").description(), ["arch-name", "aur-name", "org.Example"])

    def test_core_and_optional_shell_runtime_stay_distinct(self):
        arch = platform.core_requirements("arch")
        self.assertEqual(arch.packages_repo, [name for name in CORE_DEPS if name not in AUR_DEPS])
        self.assertEqual(arch.packages_aur, AUR_DEPS)
        for distro in ("ubuntu", "fedora"):
            core = platform.core_requirements(distro)
            self.assertNotIn("mpvpaper", core.description())
            self.assertNotIn("matugen", core.packages_repo)
            self.assertIn("JetBrainsMono Nerd Font", core.manual)
            self.assertIn("Material Symbols Outlined", platform.shell_runtime_requirements(distro).manual)
        core = platform.core_requirements("fedora")
        self.assertTrue({"cliphist", "ffmpeg-free"}.issubset(core.packages_repo))
        self.assertEqual(core.manual, ["starship", "JetBrainsMono Nerd Font"])
        shell = platform.shell_runtime_requirements("fedora")
        self.assertTrue({"quickshell", "matugen"}.issubset(shell.packages_repo))
        self.assertEqual(shell.manual, ["Material Symbols Rounded", "Material Symbols Outlined"])

    def test_fonts_require_exact_installed_family(self):
        families = "Some Font,Material Symbols Outlined\nJetBrainsMono Nerd Font Mono\nMaterial Symbols Rounded Extra\n"
        with patch.object(platform, "_query", return_value=subprocess.CompletedProcess([], 0, families)) as query:
            self.assertTrue(platform.manual_resource_installed("Material Symbols Outlined"))
            self.assertFalse(platform.manual_resource_installed("JetBrainsMono Nerd Font"))
            self.assertFalse(platform.manual_resource_installed("Material Symbols Rounded"))
            self.assertEqual({tuple(call.args[0]) for call in query.call_args_list}, {("fc-list", ":", "family")})

    def test_user_supplied_schema_theme_and_executable(self):
        schema = self.ctx.home / ".local/share/fcitx5/rime/rime_ice.schema.yaml"
        schema.parent.mkdir(parents=True)
        schema.touch()
        (self.ctx.home / ".local/share/themes/adw-gtk3-dark").mkdir(parents=True)
        binary = self.ctx.home / ".local/bin/nyx-sample"
        binary.touch(mode=0o755)
        for name in ("rime-ice", "adw-gtk3", "nyx-sample"):
            self.assertTrue(platform.manual_resource_installed(name))
        binary.chmod(0o644)
        self.assertFalse(platform.manual_resource_installed("nyx-sample"))

    def test_only_maintained_fedora_releases_offer_packages(self):
        niri = load_manifest(self.ctx.env.plugins_src / "niri")
        cases = [(f"VERSION_ID={v}", f"Fedora {v} is end of life") for v in (41, 42, 43)]
        cases += [("", "VERSION_ID"), ("VERSION_ID=rawhide", "VERSION_ID"),
                  ("VERSION_ID=44.1", "VERSION_ID"), ("VERSION_ID=46\nRELEASE_TYPE=development", "prerelease"),
                  ('VERSION_ID="44"', ""), ("VERSION_ID=45\nRELEASE_TYPE=stable", "")]
        with patch("pathlib.Path.exists", return_value=False), patch("shutil.which", return_value=None):
            for release, reason in cases:
                with self.subTest(release=release):
                    self.ctx.release.write_text(f"ID=fedora\n{release}\n")
                    self.assertEqual(platform.current_platform(), "unsupported" if reason else "fedora")
                    requirements = platform.resolve_requirements(niri)
                    self.assertEqual(requirements.supported, not reason)
                    if reason:
                        self.assertIn(reason, requirements.reason)
                        self.assertIn("Fedora 44+", requirements.reason)
                        self.assertFalse(platform.core_requirements().supported)
                        self.assertFalse(platform.shell_runtime_requirements().supported)

    def test_niri_uses_installed_validator_and_version(self):
        path = self.ctx.home / "config.kdl"
        self.ctx.release.write_text("ID=fedora\nVERSION_ID=44\n")
        with patch("shutil.which", return_value="/usr/bin/niri"), patch.object(platform, "_query", side_effect=[
            subprocess.CompletedProcess([], 0, "", ""), subprocess.CompletedProcess([], 0, "niri 25.11"),
        ]) as query:
            self.assertIn("26.04", platform.check_niri_config_compat(path))
            self.assertEqual([call.args[0] for call in query.call_args_list], [["niri", "validate", "-c", str(path)], ["niri", "--version"]])
        with patch("shutil.which", return_value=None), patch.object(platform, "_query") as query:
            self.assertEqual(platform.check_niri_config_compat(path), "")
            query.assert_not_called()
