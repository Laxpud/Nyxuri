"""Tests for doctor form-drift check (§8/§11)."""

import contextlib
import io
import os
import unittest
from unittest.mock import patch

from tests.utils import TempEnv


class TestFormDrift(unittest.TestCase):
    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__()

    def _run_drift(self):
        from laxland.system.doctor import _check_form_drift
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _check_form_drift(self._ctx.env)
        return buf.getvalue()

    def test_default_active_no_warn(self):
        # All plugins at default → no drift.
        self.assertNotIn("已不在仓库", self._run_drift())

    def test_active_existing_form_no_warn(self):
        from laxland.deploy.forms import write_active_form
        # 'transparent' exists in the shipped kitty __forms__ → no drift.
        write_active_form("kitty", "transparent")
        self.assertNotIn("已不在仓库", self._run_drift())

    def test_active_missing_form_warns(self):
        from laxland.deploy.forms import write_active_form
        write_active_form("kitty", "ghost")  # not in repo or user forms
        out = self._run_drift()
        self.assertIn("kitty", out)
        self.assertIn("ghost", out)


class TestKittyFontDoctor(unittest.TestCase):
    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__()

    def _run_kitty_font(self):
        from laxland.system.doctor import _check_kitty_font
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _check_kitty_font(self._ctx.env)
        return buf.getvalue()

    def test_skipped_when_kitty_not_enabled(self):
        from laxland.system import kitty_font
        with patch.object(kitty_font, "probe_kitty_font") as probe_fn:
            out = self._run_kitty_font()
        self.assertEqual(out, "")
        probe_fn.assert_not_called()

    def test_reports_ok_when_preferred_font_installed(self):
        from laxland.state import store
        from laxland.system import kitty_font

        store.set_plugin("kitty", state="enabled")
        probe = kitty_font.KittyFontProbe(
            selected=kitty_font.PREFERRED_FONT,
            preferred_installed=True,
        )
        with patch.object(kitty_font, "probe_kitty_font", return_value=probe):
            out = self._run_kitty_font()
        self.assertIn("[✓]", out)
        self.assertIn("Maple Mono NF CN", out)
        self.assertFalse((self._ctx.env.config_dir / "kitty" / "font.conf").exists())

    def test_reports_warn_when_falling_back_to_jetbrains_mono(self):
        from laxland.state import store
        from laxland.system import kitty_font

        store.set_plugin("kitty", state="enabled")
        probe = kitty_font.KittyFontProbe(
            selected=kitty_font.FALLBACK_FONT,
            preferred_installed=False,
        )
        with patch.object(kitty_font, "probe_kitty_font", return_value=probe):
            out = self._run_kitty_font()
        self.assertIn("[!]", out)
        self.assertIn("Maple Mono NF CN", out)
        self.assertIn("JetBrains Mono", out)
        self.assertFalse((self._ctx.env.config_dir / "kitty" / "font.conf").exists())

    def test_reports_warn_with_reason_when_fc_list_missing(self):
        from laxland.state import store
        from laxland.system import kitty_font

        store.set_plugin("kitty", state="enabled")
        probe = kitty_font.KittyFontProbe(
            selected=kitty_font.FALLBACK_FONT,
            preferred_installed=False,
            fc_list_available=False,
            error="fc-list not found in PATH",
        )
        with patch.object(kitty_font, "probe_kitty_font", return_value=probe):
            out = self._run_kitty_font()
        self.assertIn("[!]", out)
        self.assertIn("fc-list not found in PATH", out)
        self.assertIn("JetBrains Mono", out)


if __name__ == "__main__":
    unittest.main()
