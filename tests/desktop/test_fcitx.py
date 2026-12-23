"""Fcitx seed files and personal schema history must have independent lifetimes."""
import configparser
import shutil
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from tests.desktop.hooks import PLUGINS, load_hook
from tests.utils import TempEnv


class TestFcitxHooks(unittest.TestCase):
    def setUp(self):
        self.ctx = TempEnv()
        self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__)
        self.activate = load_hook("fcitx5-rime", "activate")
        self.deactivate = load_hook("fcitx5-rime", "deactivate")
        self.data, self.marker = self.activate.paths()
        self.custom = self.data / "rime/default.custom.yaml"
        self.templates = self.data / "themes/nyxmellow/templates"
        self.which = patch.object(shutil, "which", return_value=None).start()
        self.addCleanup(patch.stopall)

    def test_fresh_install_and_remove_only_seeded_files(self):
        self.assertEqual(self.activate.main(), 0)
        self.assertEqual(self.custom.read_bytes(), self.activate.DEFAULT_PATCH)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.activate.main(), 0)
        for name in self.activate.SKIN:
            self.assertEqual((self.templates / name).read_bytes(),
                             (PLUGINS / "fcitx5-rime/hooks/skin/templates" / name).read_bytes())
        self.assertFalse((self.custom.parent / "user.yaml").exists())
        self.custom.write_text("edited seed")
        (self.templates / "highlight.svg").write_text("edited skin")
        self.assertEqual(self.deactivate.main(), 0)
        self.assertEqual(self.custom.read_text(), "edited seed")
        self.assertEqual((self.templates / "highlight.svg").read_text(), "edited skin")
        self.assertFalse((self.templates / "panel.svg").exists())
        self.assertFalse(self.marker.exists())

    def test_foreign_skin_schema_and_runtime_files_survive(self):
        self.custom.parent.mkdir(parents=True)
        self.templates.mkdir(parents=True)
        files = [self.custom, self.custom.parent / "user.yaml", self.custom.parent / "user.dict",
                 self.templates / "panel.svg", self.templates.parent / "theme.conf"]
        for path in files:
            path.write_text("personal")
        self.which.return_value = "/fake/binary"
        with patch.object(self.activate.subprocess, "run") as run:
            self.assertEqual(self.activate.main(), 0)
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            [*self.activate.RELOAD, "ReloadAddonConfig", "s", "classicui"],
            [*self.activate.RELOAD, "ReloadConfig"],
        ])
        self.assertEqual(self.deactivate.main(), 0)
        for path in files:
            self.assertEqual(path.read_text(), "personal")

    def test_legacy_leaves_need_an_enabled_record_and_never_replace_live_config(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from laxland.state.store import set_plugin

        config = self.ctx.env.config_dir
        legacy, live = config / "fcitx5-rime", config / "fcitx5"
        (legacy / "conf").mkdir(parents=True)
        (live / "conf").mkdir(parents=True)
        (legacy / "profile").write_text("personal legacy groups")
        (legacy / "conf/classicui.conf").write_text("legacy appearance")
        (legacy / "unrelated").write_text("personal notes")
        (live / "conf/classicui.conf").write_text("current appearance")
        self.assertEqual(self.activate.main(), 0)
        self.assertFalse((live / "profile").exists())
        set_plugin("fcitx5-rime", state="enabled", files={})
        diagnostics = StringIO()
        with redirect_stderr(diagnostics):
            self.assertEqual(self.activate.main(), 0)
        self.assertIn(str(legacy / "conf/classicui.conf"), diagnostics.getvalue())
        self.assertIn(str(live / "conf/classicui.conf"), diagnostics.getvalue())
        self.assertEqual((live / "conf/classicui.conf").read_text(), "current appearance")
        self.assertEqual((live / "profile").read_text(), "personal legacy groups")
        self.assertNotIn("profile", self.marker.read_text())
        self.assertFalse((live / "unrelated").exists())
        self.assertEqual(self.deactivate.main(), 0)
        self.assertEqual((live / "profile").read_text(), (legacy / "profile").read_text())
        self.assertEqual((legacy / "unrelated").read_text(), "personal notes")

    def test_fresh_patch_removed_only_with_receipt(self):
        self.assertEqual(self.activate.main(), 0)
        self.assertEqual(self.deactivate.main(), 0)
        self.assertFalse(self.custom.exists())
        self.custom.write_bytes(self.activate.DEFAULT_PATCH)
        self.assertEqual(self.deactivate.main(), 0)
        self.assertTrue(self.custom.is_file())

    def test_symlinked_rime_directory_never_written_through(self):
        other = self.ctx.home / "personal-rime"
        other.mkdir()
        self.data.mkdir(parents=True)
        self.custom.parent.symlink_to(other, target_is_directory=True)
        self.assertNotEqual(self.activate.main(), 0)
        self.assertEqual(list(other.iterdir()), [])


class TestThemeSlices(unittest.TestCase):
    def setUp(self):
        self.source = Path(__file__).resolve().parents[2] / "plugins/fcitx5-rime/hooks/skin/templates"

    def _load_theme(self):
        config = configparser.ConfigParser(interpolation=None)
        config.read(self.source / "theme.conf")
        return config

    def test_image_margins_leave_positive_center(self):
        with TempEnv() as env:
            target = env.home / "theme"
            shutil.copytree(self.source, target)
            config = configparser.ConfigParser(interpolation=None)
            config.read(target / "theme.conf")
            for section in config.sections():
                image = config[section].get("Image", "")
                margin_section = section + "/Margin"
                if not image or margin_section not in config:
                    continue
                with self.subTest(section=section):
                    svg = ET.parse(target / image).getroot()
                    margins = config[margin_section]
                    width = float(svg.attrib["width"])
                    height = float(svg.attrib["height"])
                    self.assertGreater(width - margins.getint("Left") - margins.getint("Right"), 0)
                    self.assertGreater(height - margins.getint("Top") - margins.getint("Bottom"), 0)

    def test_input_panel_slice_geometry_keeps_original_edges(self):
        config = self._load_theme()
        background = config["InputPanel/Background/Margin"]
        highlight = config["InputPanel/Highlight/Margin"]
        content_margin = config["InputPanel/ContentMargin"]
        panel = ET.parse(self.source / "panel.svg").getroot()
        highlight_svg = ET.parse(self.source / "highlight.svg").getroot()

        self.assertEqual(background.getint("Left"), 15)
        self.assertEqual(background.getint("Right"), 15)
        self.assertEqual(background.getint("Top"), 15)
        self.assertEqual(background.getint("Bottom"), 15)
        self.assertEqual(panel.attrib["viewBox"], "0 0 31 31")
        self.assertEqual(float(panel.attrib["width"]) - background.getint("Left") - background.getint("Right"), 1)
        self.assertEqual(float(panel.attrib["height"]) - background.getint("Top") - background.getint("Bottom"), 1)

        self.assertEqual(highlight.getint("Left"), 15)
        self.assertEqual(highlight.getint("Right"), 15)
        self.assertEqual(highlight.getint("Top"), 10)
        self.assertEqual(highlight.getint("Bottom"), 10)
        self.assertEqual(highlight_svg.attrib["viewBox"], "0 0 31 31")
        self.assertEqual(float(highlight_svg.attrib["width"]) - highlight.getint("Left") - highlight.getint("Right"), 1)
        self.assertEqual(content_margin.getint("Bottom"), 6)

    def test_theme_svg_templates_have_no_expensive_filters(self):
        for svg_name in ("panel.svg", "highlight.svg"):
            with self.subTest(svg=svg_name):
                content = (self.source / svg_name).read_text(encoding="utf-8")
                self.assertNotIn("filter=", content)
                self.assertNotIn("filter:", content)
                self.assertNotIn("<filter", content)
                self.assertNotIn("feGaussianBlur", content)
