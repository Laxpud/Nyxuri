"""Uninstall must preserve a verified recovery copy and never adopt foreign files."""

import hashlib
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from nyxuri.deploy.engine import Step
from nyxuri.state import backup, store, uninstall
from tests.utils import TempEnv

REPO = Path(__file__).resolve().parents[2]


def _load_hook(plugin: str, name: str):
    """Import a plugin hook script as a module (scripts guard on __main__)."""
    from importlib.machinery import SourceFileLoader

    path = REPO / "plugins" / plugin / "hooks" / name
    name = f"hook_{plugin}_{name}"
    spec = importlib.util.spec_from_file_location(name, path, loader=SourceFileLoader(name, str(path)))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestUninstallRecovery(unittest.TestCase):
    def setUp(self):
        self.ctx = self.enterContext(TempEnv())
        self.env = self.ctx.env
        self.enterContext(patch('sys.stdin.isatty', return_value=False))
        self.output = self.enterContext(patch('builtins.print'))
        self.env.plugins_src = self.env.home / 'blueprints'
        self.env.plugins_src.mkdir()

    def plugin(self, uid, dest=None, state='enabled', extra=''):
        dest = dest or self.env.config_dir / uid
        src = self.env.plugins_src / uid
        src.mkdir()
        (src / 'manifest.toml').write_text(f'schemaVersion=1\nid="{uid}"\nkinds=["config"]\n' + extra)
        (src / 'owned').write_bytes(b'original')
        dest.mkdir(parents=True, exist_ok=True)
        (dest / 'owned').write_bytes(b'original')
        (dest / 'personal').write_bytes(b'keep')
        store.set_plugin(uid, state=state, files={'owned': hashlib.sha256(b'original').hexdigest()})
        return dest

    def test_dynamic_selection_includes_optional_and_partial_records(self):
        self.plugin('laxpud-icons', extra='optional=true')
        self.plugin('partial', state='disabled')
        self.plugin('not-enabled', state='disabled')
        store.set_plugin('not-enabled', state='disabled', files={})
        calls = []

        def off(uid, *, cascade):
            recovery, = (self.env.state_dir / 'uninstall-backups').glob('snapshot_*')
            records, _ = backup.validate_snapshot(recovery)
            self.assertEqual((recovery / 'living' / uid / 'owned').read_bytes(), b'original')
            self.assertTrue(records['plugins'][uid]['files'])
            calls.append((uid, cascade))
            return [Step(uid, True, 'disabled')]

        with patch('nyxuri.deploy.engine.plugin_off', side_effect=off):
            self.assertTrue(uninstall.uninstall_nyxuri('safe'))
        self.assertEqual(calls, [('laxpud-icons', True), ('partial', True)])

    def test_purge_retains_foreign_leaves_and_restorable_protected_copy(self):
        shared = self.env.nyx_dir / 'templates'
        self.plugin('theme', shared, extra='target="~/.config/nyxuri/templates"\nmorphology="merge"')
        regular = self.plugin('demo')
        store.update_state(active_shell='nyxuri-shell', remember='global preference')
        store.set_source('not-enabled', url='source', ref='main', commit='revision')
        old_archive = self.env.config_dir / 'NyxNiri_archive_20250101_000000'
        old_archive.mkdir()
        hooks = self.env.hooks_dir
        hooks.mkdir()
        (hooks / 'custom').write_bytes(b'user hook')
        self.assertTrue(uninstall.uninstall_nyxuri('--purge'))
        self.assertFalse(old_archive.exists())
        self.assertFalse(hooks.exists())
        self.assertFalse(store.store_path().exists())
        for area in (shared, regular):
            self.assertEqual((area / 'personal').read_bytes(), b'keep')
            self.assertFalse((area / 'owned').exists())
        recovery, = backup.get_all_backups()
        self.assertEqual(recovery.parent, self.env.state_dir / 'uninstall-backups')
        backup.validate_snapshot(recovery)
        self.assertTrue(backup.rollback_configs(str(recovery)))
        for area in (shared, regular):
            self.assertEqual((area / 'owned').read_bytes(), b'original')
        self.assertEqual((hooks / 'custom').read_bytes(), b'user hook')
        self.assertEqual(store.get_plugin('demo')['state'], 'enabled')
        self.assertEqual(store.read_state()['remember'], 'global preference')
        self.assertEqual(store.active_shell(), 'nyxuri-shell')
        self.assertEqual(store.get_source('not-enabled')['commit'], 'revision')

    def test_standard_preserves_hooks_and_untracked_same_name_configs(self):
        src = self.env.plugins_src / 'kitty'
        src.mkdir()
        (src / 'kitty.conf').touch()
        dest = self.env.config_dir / 'kitty'
        dest.mkdir()
        (dest / 'kitty.conf').write_bytes(b'never managed')
        self.env.hooks_dir.mkdir(parents=True)
        (self.env.hooks_dir / 'custom').touch()
        with patch('nyxuri.deploy.engine.plugin_off') as off:
            self.assertTrue(uninstall.uninstall_nyxuri())
            off.assert_not_called()
        self.assertEqual((dest / 'kitty.conf').read_bytes(), b'never managed')
        self.assertTrue((self.env.hooks_dir / 'custom').exists())

    def test_failure_to_create_either_backup_aborts_before_off(self):
        dest = self.plugin('demo')
        with patch('nyxuri.deploy.engine.plugin_off') as off:
            with patch.object(uninstall, 'backup_configs', return_value=None):
                self.assertFalse(uninstall.uninstall_nyxuri('all'))
            # A copier may return success with an incomplete or corrupt tree.
            with patch.object(uninstall, 'copy_path'):
                self.assertFalse(uninstall.uninstall_nyxuri('all'))
            off.assert_not_called()
        self.assertEqual((dest / 'owned').read_bytes(), b'original')
        self.assertEqual(store.get_plugin('demo')['state'], 'enabled')
        self.assertEqual(list((self.env.state_dir / 'uninstall-backups').iterdir()), [])
        self.assertTrue(backup.get_all_backups())

    def test_off_failure_or_missing_step_keeps_state_cli_and_both_backups(self):
        dest = self.plugin('demo')
        for report in ([], [Step('demo', False, 'failed')], [Step('demo', True, 'hook-failed: cleanup')]):
            with self.subTest(report=report), patch('nyxuri.deploy.engine.plugin_off', return_value=report):
                self.assertFalse(uninstall.uninstall_nyxuri('3'))
                self.assertEqual(store.get_plugin('demo')['state'], 'enabled')
                self.assertEqual((dest / 'owned').read_bytes(), b'original')
        self.assertEqual(len(list((self.env.state_dir / 'uninstall-backups').glob('snapshot_*'))), 3)
        self.assertEqual(len(list(backup.get_backup_base_dir().glob('snapshot_*'))), 3)

    def test_old_protected_backups_survive_subsequent_purges(self):
        self.assertTrue(uninstall.uninstall_nyxuri('3'))
        original, = backup.get_all_backups()
        self.assertTrue(uninstall.uninstall_nyxuri('3'))
        self.assertIn(original, backup.get_all_backups())
        self.assertEqual(len(backup.get_all_backups()), 2)

    def test_restore_alias_returns_actual_result(self):
        snap = backup.backup_configs(interactive=False)
        with patch.object(uninstall, 'rollback_configs', return_value=False) as restore:
            self.assertFalse(uninstall.uninstall_nyxuri('restore'))
            restore.assert_called_once_with(str(snap))

    def test_failed_removal_is_not_reported_as_success(self):
        old = self.env.config_dir / 'NyxNiri_archive_20250101_000000'
        old.mkdir()
        with patch('sys.stdin.isatty', return_value=True), patch.object(uninstall, 'CheckboxList') as check, \
             patch.object(uninstall, 'remove_path'):
            check.return_value.run.return_value = ['archives']
            self.assertFalse(uninstall.uninstall_nyxuri())
        self.assertTrue(old.exists())

    def test_tty_purge_needs_destructive_confirmation_before_backup(self):
        with patch('sys.stdin.isatty', return_value=True), patch.object(uninstall, 'prompt_confirm', return_value=False) as ask, \
             patch.object(uninstall, 'backup_configs') as create:
            self.assertFalse(uninstall.uninstall_nyxuri('all'))
            ask.assert_called_once_with('purge_prompt', 'n', destructive=True)
            create.assert_not_called()

    def test_system_package_hint_uses_actual_platform(self):
        self.env.run_mode = 'system'
        for distro in ('arch', 'ubuntu', 'fedora'):
            release = 'ID=fedora\nVERSION_ID=45' if distro == 'fedora' else f'ID={distro}'
            self.ctx.release.write_text(release)
            with self.subTest(distro=distro), patch('nyxuri.system.platform._immutable_fedora', return_value=False), \
                 patch.object(uninstall, 'msg', side_effect=lambda key, *args: key):
                self.output.reset_mock()
                self.assertTrue(uninstall.uninstall_nyxuri('safe'))
                self.output.assert_any_call('uninstall_system_hint' if distro == 'arch' else 'uninstall_system_package_generic')


class TestFisherHook(unittest.TestCase):
    def test_install_noop_when_fish_absent(self):
        with TempEnv():
            hook = _load_hook("fish", "install-fisher")
            with patch.object(hook.shutil, "which", return_value=None), patch("builtins.print"):
                self.assertNotEqual(hook.main(), 0)

    def test_no_record_is_a_silent_noop(self):
        with TempEnv() as ctx:
            dest = ctx.env.config_dir / "fish/conf.d"
            dest.mkdir(parents=True)
            (dest / "user.fish").write_bytes(b"personal")
            hook = _load_hook("fish", "remove-fisher")
            with patch("builtins.print"):
                self.assertEqual(hook.main(), 0)
            self.assertEqual((dest / "user.fish").read_bytes(), b"personal")


class TestGreeterStateDirRemoval(unittest.TestCase):
    """The greeter off-hook removes /var/lib/noctalia-greeter via sudo rm -rf."""

    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()
        self.hook = _load_hook("greeter", "deactivate")

    def tearDown(self):
        self._ctx.__exit__()

    def test_var_lib_state_dir_removed(self):
        config = self._ctx.env.home / "greetd" / "config.toml"
        polkit = self._ctx.env.home / "polkit.rules"
        state_dir = self._ctx.env.home / "state-dir"
        dm_state = self._ctx.env.home / "display-manager"
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            result = MagicMock()
            result.returncode = 1 if command == ["systemctl", "is-enabled", "greetd"] else 0
            result.stdout = ""
            return result

        with patch.object(self.hook, "GREETER_ETC_CFG", config), \
             patch.object(self.hook, "GREETER_POLKIT_RULE", polkit), \
             patch.object(self.hook, "GREETER_STATE_DIR", state_dir), \
             patch.object(self.hook, "GREETER_DM_STATE", dm_state), \
             patch.object(self.hook.shutil, "which", return_value="/usr/bin/systemctl"), \
             patch.object(self.hook.subprocess, "run", side_effect=fake_run), \
             patch("builtins.print"):
            self.assertEqual(self.hook.main(), 0)

        self.assertTrue(
            any("rm" in c and "-rf" in c and str(state_dir) in " ".join(c) for c in calls),
            f"Expected sudo rm -rf {state_dir}, got: {calls}",
        )


if __name__ == "__main__":
    unittest.main()
