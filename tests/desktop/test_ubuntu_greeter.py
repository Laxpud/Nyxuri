"""Exercise Ubuntu's privileged boundaries with temp files and a fake next-boot selection."""
import os
import shutil
import stat
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from laxland.system import greeter
from tests.desktop.hooks import load_hook
from tests.utils import TempEnv


class TestUbuntuPackage(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv())

    def test_privileged_read_only_exit_three_means_absent(self):
        rule = self.env.home / "not-readable/polkit.rules"
        for code, expected in ((0, (True, "rule")), (3, (True, None)), (1, (False, None))):
            with patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout="rule")) as run:
                self.assertEqual(greeter.read_root_file(rule), expected)
            argv = run.call_args.args[0]
            self.assertEqual(argv[:4], ["sudo", "/usr/bin/python3", "-I", "-c"])
            self.assertIn("FileNotFoundError", argv[4])
            self.assertEqual(argv[5:], [str(rule)])

    def test_effective_execstart_account_and_executable(self):
        cfg = self.env.home / "noctalia-greeter.toml"
        executable = MagicMock()
        executable.__str__.return_value = "/usr/bin/noctalia-greeter-session"
        executable.stat.return_value = SimpleNamespace(st_mode=stat.S_IFREG | 0o755, st_uid=0)
        cfg.write_text('[default_session]\nuser="_greetd"\ncommand="/usr/bin/noctalia-greeter-session"\n')
        show = ["systemctl", "show", "greetd", "--property=ExecStart", "--value"]
        self.enterContext(patch.object(greeter, "UBUNTU_GREETER_CONFIG", cfg))
        self.enterContext(patch.object(greeter, "SESSION", executable))
        self.enterContext(patch.object(os, "access", return_value=True))
        account = self.enterContext(patch.object(greeter.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=109)))
        run = self.enterContext(patch.object(subprocess, "run"))
        run.return_value.stdout = f"{{ path=/usr/bin/greetd ; argv[]=/usr/bin/greetd --config {cfg} ; }}"
        self.assertIsNone(greeter.ubuntu_greeter_error())
        run.assert_called_once_with(show, capture_output=True, text=True, check=True, timeout=10)
        run.return_value.stdout = f"{{ path=/tmp/greetd ; argv[]=/usr/bin/greetd --config {cfg} ; }}"
        self.assertIn("ExecStart", greeter.ubuntu_greeter_error())
        run.return_value.stdout = "{ path=/usr/bin/greetd ; argv[]=/usr/bin/greetd --config /other.toml ; }"
        self.assertIn("ExecStart", greeter.ubuntu_greeter_error())
        account.return_value.pw_uid = 0
        self.assertIn("unprivileged", greeter.ubuntu_greeter_error())
        account.return_value.pw_uid = 109
        executable.stat.return_value.st_mode |= 0o002
        self.assertIn("trusted executable", greeter.ubuntu_greeter_error())
        cfg.write_text('[default_session]\nuser="greeter"\ncommand="/usr/bin/other"\n')
        self.assertIn("expected", greeter.ubuntu_greeter_error())

    def test_actual_display_manager_symlink_not_static_alias(self):
        selection = self.env.home / "display-manager.service"
        self.enterContext(patch.object(greeter, "DISPLAY_MANAGER", selection))
        self.assertIsNone(greeter.ubuntu_display_manager())
        (self.env.home / "gdm.service").touch()
        (self.env.home / "gdm3.service").symlink_to("gdm.service")
        selection.symlink_to("gdm3.service")
        self.assertEqual(greeter.ubuntu_display_manager(), "gdm")
        (self.env.home / "gdm.service").unlink()
        with self.assertRaises(FileNotFoundError):
            greeter.ubuntu_display_manager()

    def test_restorecon_optional_and_uses_explicit_paths(self):
        paths = [self.env.home / "rule", self.env.home / "record"]
        with patch.object(shutil, "which", return_value=None), patch.object(subprocess, "run") as run:
            self.assertTrue(greeter.restorecon_paths(*paths))
            run.assert_not_called()
        with patch.object(shutil, "which", return_value="/usr/sbin/restorecon"), patch.object(subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertTrue(greeter.restorecon_paths(*paths))
            run.assert_called_once_with(["sudo", "/usr/sbin/restorecon", "--", *map(str, paths)], check=False)


class TestUbuntuHooks(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv())
        self.hook = load_hook("greeter", "ubuntu_greeter.py")
        self.record = self.env.home / "laxland-display-manager"
        self.rule = self.env.home / "50-noctalia-greeter.rules"
        self.backup = Path(f"{self.rule}.laxland.bak")
        self.selection = "gdm"
        self.enterContext(patch.object(self.hook, "GREETER_DM_STATE", self.record))
        self.enterContext(patch.object(self.hook, "GREETER_POLKIT_RULE", self.rule))
        self.enterContext(patch.object(self.hook, "read_root_file", side_effect=lambda p: (True, p.read_text() if p.exists() else None)))
        self.enterContext(patch.object(self.hook, "ubuntu_display_manager", side_effect=lambda: self.selection))
        self.validation = self.enterContext(patch.object(self.hook, "ubuntu_greeter_error", return_value=None))
        self.run = self.enterContext(patch.object(subprocess, "run", side_effect=self._run))
        self.failing_command = []

    def _run(self, cmd, *, check):
        self.assertTrue(check)
        if cmd == self.failing_command:
            raise subprocess.CalledProcessError(1, cmd)
        if cmd[:3] == ["sudo", "systemctl", "disable"] and cmd[3:] == [self.selection]:
            self.selection = None
        elif cmd[:4] == ["sudo", "systemctl", "enable", "--force"] and cmd[4:] in (["gdm"], ["greetd"]):
            self.selection = cmd[4]
        elif cmd == ["sudo", "cp", "--preserve=all", "-nT", "--", str(self.rule), str(self.backup)]:
            self.assertFalse(self.backup.exists())
            shutil.copy2(self.rule, self.backup)
        elif cmd == ["sudo", "mv", "-T", "--", str(self.backup), str(self.rule)]:
            self.backup.replace(self.rule)
        elif cmd[:4] == ["sudo", "rm", "-f", "--"] and cmd[4:] in ([str(self.rule)], [str(self.record)], [str(self.backup)]):
            Path(cmd[-1]).unlink(missing_ok=True)
        else:
            self.fail(f"Unexpected privileged operation: {cmd}")

    def write(self, content, path, mode="644"):
        self.assertIn((path, mode), ((self.rule, "644"), (self.record, "600")))
        path.write_text(content)
        return True

    def test_replay_then_off_preserves_backup_and_boot_choice(self):
        self.rule.write_text("personal rule\n")
        self.assertEqual(self.hook.activate(self.write), 0)
        self.assertEqual(self.record.read_text(), "gdm\n")
        for gate in ('"org.noctalia.greeter.sync-appearance"', 'subject.local && subject.active', 'subject.isInGroup("sudo")'):
            self.assertIn(gate, self.rule.read_text())
        self.assertEqual(self.hook.activate(self.write), 0)
        self.assertEqual(self.backup.read_text(), "personal rule\n")
        self.assertEqual(self.hook.deactivate(), 0)
        self.assertEqual(self.selection, "gdm")
        self.assertEqual(self.rule.read_text(), "personal rule\n")
        self.assertFalse(self.record.exists())

    def test_failed_enable_restores_original_files_and_boot_selection(self):
        self.rule.write_text("personal rule")
        self.failing_command = ["sudo", "systemctl", "enable", "--force", "greetd"]
        self.assertNotEqual(self.hook.activate(self.write), 0)
        self.assertEqual(self.selection, "gdm")
        self.assertEqual(self.rule.read_text(), "personal rule")
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.record.exists())

    def test_retry_after_record_cleanup_failure_leaves_restored_rule_intact(self):
        self.rule.write_text("personal rule")
        self.assertEqual(self.hook.activate(self.write), 0)
        self.failing_command = ["sudo", "rm", "-f", "--", str(self.record)]
        self.assertNotEqual(self.hook.deactivate(), 0)
        self.assertEqual(self.rule.read_text(), "personal rule")
        self.assertEqual(self.selection, "gdm")
        self.failing_command = None
        self.assertEqual(self.hook.deactivate(), 0)
        self.assertFalse(self.record.exists())
        self.assertEqual(self.rule.read_text(), "personal rule")

    def test_original_greetd_or_no_dm_round_trip(self):
        for self.selection in ("greetd", None):
            original = self.selection
            self.assertEqual(self.hook.activate(self.write), 0)
            self.assertEqual(self.hook.deactivate(), 0)
            self.assertEqual(self.selection, original)
            self.assertFalse(self.rule.exists())

    def test_preflight_or_private_read_failure_changes_nothing(self):
        self.validation.return_value = "wrong service"
        self.assertNotEqual(self.hook.activate(self.write), 0)
        self.validation.return_value = None
        with patch.object(self.hook, "read_root_file", return_value=(False, None)):
            self.assertNotEqual(self.hook.activate(self.write), 0)
        self.run.assert_not_called()
        self.assertFalse(self.record.exists())

    def test_orphan_backup_or_edited_rule_is_never_consumed(self):
        self.backup.write_text("earlier backup")
        self.assertNotEqual(self.hook.activate(self.write), 0)
        self.run.assert_not_called()
        self.assertEqual(self.backup.read_text(), "earlier backup")
        self.backup.unlink()
        self.assertEqual(self.hook.activate(self.write), 0)
        self.rule.write_text("edited")
        self.assertNotEqual(self.hook.deactivate(), 0)
        self.assertEqual(self.rule.read_text(), "edited")
        self.assertTrue(self.record.exists())
