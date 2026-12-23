"""File-only compatibility, P4 recovery and failure isolation in disposable homes."""

import hashlib
import json
import os
import shutil
import unittest
from unittest.mock import patch

from laxland.state import backup, store
from tests.utils import TempEnv


class TestBackupInteractiveFlag(unittest.TestCase):
    """interactive=False should suppress printing."""

    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__()

    def test_interactive_false_suppresses_output(self):
        """backup_configs with interactive=False should not print backing_up/done messages."""
        from laxland.state.backup import backup_configs

        with patch("builtins.print") as mock_print:
            with patch("laxland.deploy.deploy.discover_config_items", return_value=[]):
                backup_configs(note="test", interactive=False)

        mock_print.assert_not_called()

    def test_interactive_true_prints_output(self):
        """backup_configs with interactive=True should print."""
        from laxland.state.backup import backup_configs

        with patch("builtins.print") as mock_print:
            with patch("laxland.deploy.deploy.discover_config_items", return_value=[]):
                backup_configs(note="test", interactive=True)

        mock_print.assert_called()


class TestSnapshotRotation(unittest.TestCase):
    """_prune_old_snapshots keeps MAX_SNAPSHOTS, deletes oldest beyond that."""

    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()
        self.env = self._ctx.env
        self.base_dir = self.env.nyx_dir / "backups"
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self._ctx.__exit__()

    def test_excess_snapshots_pruned_oldest_first(self):
        """Beyond MAX_SNAPSHOTS, oldest (by name) are removed."""
        from laxland.state.backup import _prune_old_snapshots, MAX_SNAPSHOTS

        for i in range(MAX_SNAPSHOTS + 3):
            d = self.base_dir / f"snapshot_20260101_000000_{i:06d}"
            d.mkdir()

        _prune_old_snapshots(self.base_dir)

        remaining = sorted(d.name for d in self.base_dir.iterdir() if d.is_dir())
        self.assertEqual(len(remaining), MAX_SNAPSHOTS,
                         "Should keep exactly MAX_SNAPSHOTS")
        # Oldest 3 (indices 0,1,2) pruned; newest 30 (indices 3..32) kept
        self.assertNotIn("snapshot_20260101_000000_000000", remaining)
        self.assertIn("snapshot_20260101_000000_000003", remaining)
        self.assertIn("snapshot_20260101_000000_000032", remaining)

    def test_at_or_below_limit_no_prune(self):
        """At or below MAX_SNAPSHOTS → nothing removed."""
        from laxland.state.backup import _prune_old_snapshots, MAX_SNAPSHOTS

        for i in range(MAX_SNAPSHOTS):
            d = self.base_dir / f"snapshot_20260101_000000_{i:06d}"
            d.mkdir()

        _prune_old_snapshots(self.base_dir)

        remaining = [d for d in self.base_dir.iterdir() if d.is_dir()]
        self.assertEqual(len(remaining), MAX_SNAPSHOTS)


class TestRollbackSafety(unittest.TestCase):
    """Rollback restores the selected snapshot without losing or overlaying it."""

    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()
        self.env = self._ctx.env
        self.base_dir = self.env.nyx_dir / "backups"
        self.base_dir.mkdir(parents=True)

    def tearDown(self):
        self._ctx.__exit__()

    def test_oldest_snapshot_survives_pre_rollback_rotation(self):
        """At the limit, rollback keeps and restores the chosen oldest snapshot."""
        from laxland.state.backup import MAX_SNAPSHOTS, rollback_configs

        oldest = None
        for index in range(MAX_SNAPSHOTS):
            snapshot = self.base_dir / f"snapshot_20260101_000000_{index:06d}"
            snapshot.mkdir()
            if index == 0:
                (snapshot / "niri").mkdir()
                (snapshot / "niri" / "config.kdl").write_text("historical")
                oldest = snapshot

        current = self.env.config_dir / "niri"
        current.mkdir()
        (current / "config.kdl").write_text("current")

        with patch("laxland.deploy.deploy.discover_config_items", return_value=["niri"]):
            self.assertTrue(rollback_configs(str(oldest)))

        self.assertTrue(oldest.is_dir())
        self.assertEqual((current / "config.kdl").read_text(), "historical")
        self.assertEqual(len(list(self.base_dir.iterdir())), MAX_SNAPSHOTS)

    def test_default_rollback_restores_snapshot_custom_bytes(self):
        """Rollback must not overlay snapshot custom files with current config."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        (snapshot / "niri").mkdir(parents=True)
        (snapshot / "niri" / "__custom__.kdl").write_text("historical custom")
        (snapshot / "niri" / "__custom__").mkdir()
        (snapshot / "niri" / "__custom__" / "rule.kdl").write_text("historical rule")
        current = self.env.config_dir / "niri"
        current.mkdir()
        (current / "__custom__.kdl").write_text("current custom")
        (current / "__custom__").mkdir()
        (current / "__custom__" / "rule.kdl").write_text("current rule")

        with patch("laxland.deploy.deploy.discover_config_items", return_value=["niri"]):
            self.assertTrue(rollback_configs(str(snapshot)))

        self.assertEqual((current / "__custom__.kdl").read_text(), "historical custom")
        self.assertEqual((current / "__custom__" / "rule.kdl").read_text(), "historical rule")

    def test_rollback_with_keep_custom_preserves_current_custom_bytes(self):
        """#56: rollback with keep_custom=True explicitly retains current custom files."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        (snapshot / "niri").mkdir(parents=True)
        (snapshot / "niri" / "__custom__.kdl").write_text("historical custom")
        (snapshot / "niri" / "config.kdl").write_text("historical main")
        current = self.env.config_dir / "niri"
        current.mkdir()
        (current / "__custom__.kdl").write_text("current custom")
        (current / "config.kdl").write_text("current main")

        with patch("laxland.deploy.deploy.discover_config_items", return_value=["niri"]):
            self.assertTrue(rollback_configs(str(snapshot), keep_custom=True))

        self.assertEqual((current / "config.kdl").read_text(), "historical main")
        self.assertEqual((current / "__custom__.kdl").read_text(), "current custom")

    def test_rollback_fails_when_selected_source_disappears(self):
        """A selected snapshot removed during the safety backup is a hard failure."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        (snapshot / "niri").mkdir(parents=True)
        (snapshot / "niri" / "config.kdl").write_text("historical")

        def remove_source(*_args, **_kwargs):
            shutil.rmtree(snapshot)
            return self.base_dir / "snapshot_20260102_000000"

        with patch("laxland.state.backup.backup_configs", side_effect=remove_source), \
             patch("laxland.deploy.deploy.discover_config_items", return_value=["niri"]), \
             patch("laxland.state.backup.msg", side_effect=lambda key, *_args: key), \
             patch("builtins.print") as mock_print:
            self.assertFalse(rollback_configs(str(snapshot)))

        self.assertIn("rollback_source_missing", str(mock_print.call_args_list))

    def test_rollback_fails_when_an_expected_item_disappears(self):
        """Rollback must not partly restore a snapshot whose item disappears."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        for item, content in (("niri", "historical niri"), ("kitty", "historical kitty")):
            (snapshot / item).mkdir(parents=True)
            (snapshot / item / "config").write_text(content)
            (self.env.config_dir / item).mkdir()
            (self.env.config_dir / item / "config").write_text(f"current {item}")

        def remove_niri(*_args, **_kwargs):
            shutil.rmtree(snapshot / "niri")
            return self.base_dir / "snapshot_20260102_000000"

        with patch("laxland.state.backup.backup_configs", side_effect=remove_niri), \
             patch("laxland.deploy.deploy.discover_config_items", return_value=["niri", "kitty"]), \
             patch("builtins.print"):
            self.assertFalse(rollback_configs(str(snapshot)))

        self.assertEqual((self.env.config_dir / "kitty" / "config").read_text(), "current kitty")

    def test_rollback_keeps_earlier_items_when_a_later_item_disappears(self):
        """All expected items must survive the safety backup before any restore."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        for item, content in (("niri", "historical niri"), ("kitty", "historical kitty")):
            (snapshot / item).mkdir(parents=True)
            (snapshot / item / "config").write_text(content)
            (self.env.config_dir / item).mkdir()
            (self.env.config_dir / item / "config").write_text(f"current {item}")

        def remove_kitty(*_args, **_kwargs):
            shutil.rmtree(snapshot / "kitty")
            return self.base_dir / "snapshot_20260102_000000"

        with patch("laxland.state.backup.backup_configs", side_effect=remove_kitty), \
             patch("laxland.deploy.deploy.discover_config_items", return_value=["niri", "kitty"]), \
             patch("builtins.print"):
            self.assertFalse(rollback_configs(str(snapshot)))

        self.assertEqual((self.env.config_dir / "niri" / "config").read_text(), "current niri")

    def test_rollback_fails_when_snapshot_has_no_restorable_items(self):
        """A snapshot that restores nothing must not report success."""
        from laxland.state.backup import rollback_configs

        snapshot = self.base_dir / "snapshot_20260101_000000"
        snapshot.mkdir()

        with patch("laxland.deploy.deploy.discover_config_items", return_value=["niri"]), \
             patch("builtins.print"):
            self.assertFalse(rollback_configs(str(snapshot)))


class TestPluginSnapshots(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(TempEnv()).env
        self.enterContext(patch('builtins.print'))
        self.env.plugins_src = self.env.home / 'blueprints'
        self.env.plugins_src.mkdir()

    def plugin(self, uid, declaration='', files=None, state='enabled'):
        src = self.env.plugins_src / uid
        src.mkdir()
        (src / 'manifest.toml').write_text(f'schemaVersion=1\nid="{uid}"\nkinds=["config"]\n' + declaration)
        (src / 'config').write_bytes(b'source')
        return store.set_plugin(uid, state=state, files=files or {})

    def take(self):
        snapshot = backup.backup_configs(interactive=False)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.parent, self.env.nyx_dir / 'backups')
        return snapshot

    def test_roundtrip_state_slots_vault_and_insurance(self):
        digest = hashlib.sha256(b'baseline').hexdigest()
        record = self.plugin('kitty', files={'config': digest, 'missing': digest})
        dest = self.env.config_dir / 'kitty'
        dest.mkdir()
        (dest / 'config').write_bytes(b'baseline')
        (dest / 'config').chmod(0o751)
        stored = self.env.state_dir / 'vault/kitty/archived'
        stored.parent.mkdir(parents=True)
        stored.write_bytes(b'personal archive')
        form = self.env.forms_dir / 'kitty/my-form/config'
        form.parent.mkdir(parents=True)
        form.write_bytes(b'my settings')
        store.update_state(active_shell='noctalia', forms={'kitty': {'colors': 'light'}, 'other': {'size': 'old'}})
        store.set_source('third-party', url='first', ref='main', commit='old')
        snap = self.take()

        (dest / 'config').write_bytes(b'edited')
        (dest / 'missing').write_bytes(b'recreated')
        (dest / 'new personal').write_bytes(b'foreign')
        stored.unlink()
        (stored.parent / 'stale').write_bytes(b'archived since snapshot')
        form.unlink()
        self.plugin('added', files={'config': digest})
        newer = self.env.config_dir / 'added'
        newer.mkdir()
        (newer / 'config').write_bytes(b'baseline')
        (newer / 'personal').write_bytes(b'later')
        store.set_plugin('kitty', state='disabled')
        store.update_state(active_shell='noctalia', unrelated={'keep': True},
                           forms={'kitty': {'colors': 'dark', 'new': 'extra'}, 'other': {'size': 'new'}})
        store.set_source('third-party', url='second', ref='main', commit='new')
        self.assertTrue(backup.rollback_configs(str(snap)))
        self.assertEqual(store.get_plugin('kitty'), record)
        self.assertEqual(store.get_form_slots('kitty'), {'colors': 'light'})
        self.assertEqual(store.get_form_slots('other'), {'size': 'new'})
        self.assertEqual(store.get_source('third-party')['commit'], 'new')
        self.assertEqual(store.active_shell(), 'noctalia')
        self.assertEqual(store.read_state()['unrelated'], {'keep': True})
        self.assertEqual((dest / 'config').read_bytes(), b'baseline')
        self.assertEqual((dest / 'config').stat().st_mode & 0o777, 0o751)
        self.assertFalse((dest / 'missing').exists())
        self.assertEqual((dest / 'new personal').read_bytes(), b'foreign')
        self.assertFalse((newer / 'config').exists())
        self.assertEqual((newer / 'personal').read_bytes(), b'later')
        self.assertEqual(store.get_plugin('added')['state'], 'disabled')
        self.assertEqual(stored.read_bytes(), b'personal archive')
        self.assertFalse((stored.parent / 'stale').exists())
        self.assertEqual(form.read_bytes(), b'my settings')
        insurance, = snap.parent.glob('pre_rollback_*')
        self.assertEqual((insurance / 'living/kitty/config').read_bytes(), b'edited')
        self.assertEqual((insurance / 'vault/kitty/stale').read_bytes(), b'archived since snapshot')

    def test_unclaimed_edits_and_modified_later_deployments_stay_in_place(self):
        self.plugin('demo')
        self.plugin('unclaimed')
        store.forget_plugin('unclaimed')
        foreign = self.env.config_dir / 'unclaimed/config'
        foreign.parent.mkdir()
        foreign.write_bytes(b'before')
        snap = self.take()
        foreign.write_bytes(b'never adopted')
        self.plugin('later', files={'config': hashlib.sha256(b'new template').hexdigest()})
        edited = self.env.config_dir / 'later/config'
        edited.parent.mkdir()
        edited.write_bytes(b'changed by user')
        self.assertTrue(backup.rollback_configs(str(snap)))
        self.assertEqual(foreign.read_bytes(), b'never adopted')
        self.assertEqual(edited.read_bytes(), b'changed by user')
        self.assertEqual(store.get_plugin('later')['state'], 'disabled')

    def test_recorded_atomic_plugin_does_not_adopt_foreign_siblings(self):
        digest = hashlib.sha256(b'history').hexdigest()
        self.plugin('partial', 'preserve=["settings", "monitor.conf"]', {'owned': digest}, state='disabled')
        dest = self.env.config_dir / 'partial'
        (dest / 'settings').mkdir(parents=True)
        names = ('owned', '__custom__.conf', 'settings/choice', 'monitor.conf', 'foreign')
        for name in names:
            (dest / name).write_bytes(b'history')
        snap = self.take()
        for name in names:
            (dest / name).write_bytes(b'today')
        self.assertTrue(backup.rollback_configs(str(snap)))
        for name in names[:-1]:
            self.assertEqual((dest / name).read_bytes(), b'history', name)
        self.assertEqual((dest / 'foreign').read_bytes(), b'today')
        self.assertEqual(store.get_plugin('partial')['state'], 'disabled')

    def test_file_only_fcitx_and_portal_use_old_paths_and_reversible_insurance(self):
        self.plugin('fcitx5-rime', 'morphology="merge"\ntarget="fcitx5"')
        self.plugin('xdg-desktop-portal', 'morphology="merge"')
        legacy = backup.get_backup_base_dir() / 'dotfiles_backup_old'
        old_fcitx = self.env.config_dir / 'fcitx5-rime'
        new_fcitx = self.env.config_dir / 'fcitx5'
        portal = self.env.config_dir / 'xdg-desktop-portal'
        old_fcitx.mkdir()
        (old_fcitx / 'config').write_bytes(b'pre-rollback')
        new_fcitx.mkdir()
        (new_fcitx / 'config').write_bytes(b'new real fcitx config')
        for uid in ('fcitx5-rime', 'xdg-desktop-portal'):
            (legacy / uid).mkdir(parents=True)
            (legacy / uid / 'config').write_bytes(b'old')
        self.assertTrue(backup.rollback_configs(str(legacy)))
        self.assertEqual((new_fcitx / 'config').read_bytes(), b'new real fcitx config')
        self.assertEqual((old_fcitx / 'config').read_bytes(), b'old')
        self.assertEqual((portal / 'config').read_bytes(), b'old')
        insurance, = legacy.parent.glob('pre_rollback_*')
        (portal / 'new personal').touch()
        self.assertTrue(backup.rollback_configs(str(insurance)))
        self.assertEqual((old_fcitx / 'config').read_bytes(), b'pre-rollback')
        self.assertFalse((portal / 'config').exists())
        self.assertTrue((portal / 'new personal').is_file())
        self.assertEqual((new_fcitx / 'config').read_bytes(), b'new real fcitx config')

    def test_single_file_merge_home_and_localized_xdg_targets(self):
        digest = hashlib.sha256(b'old').hexdigest()
        self.plugin('prompt', 'target="prompt.toml"', {'prompt.toml': digest})
        home_target = self.env.home / 'share/templates'
        pictures = self.env.home / '图片'
        xdg_target = pictures / 'collection'
        self.enterContext(patch('laxland.system.env.get_pics_dir', return_value=pictures))
        self.plugin('themes', 'morphology="merge"\ntarget="~/share/templates"', {'owned': digest})
        self.plugin('images', 'morphology="merge"\ntarget="xdg:PICTURES/collection"', {'owned': digest})
        single = self.env.config_dir / 'prompt.toml'
        single.write_bytes(b'old')
        for dest in (home_target, xdg_target):
            dest.mkdir(parents=True)
            (dest / 'owned').write_bytes(b'old')
            (dest / 'other').write_bytes(b'foreign')
        snap = self.take()
        single.unlink()
        for dest in (home_target, xdg_target):
            (dest / 'owned').unlink()
            (dest / 'other').write_bytes(b'new personal edit')
            (dest / 'addition').touch()
        self.assertTrue(backup.rollback_configs(str(snap)))
        self.assertEqual(single.read_bytes(), b'old')
        for dest in (home_target, xdg_target):
            self.assertEqual((dest / 'owned').read_bytes(), b'old')
            self.assertEqual((dest / 'other').read_bytes(), b'new personal edit')
            self.assertTrue((dest / 'addition').is_file())

    def test_snapshot_records_absent_single_and_empty_directories(self):
        digest = hashlib.sha256(b'new').hexdigest()
        self.plugin('single', 'target="absent.toml"', {'absent.toml': digest})
        self.plugin('folder')
        empty = self.env.config_dir / 'folder/empty'
        empty.mkdir(parents=True)
        snap = self.take()
        path = self.env.config_dir / 'absent.toml'
        path.write_bytes(b'new')
        empty.rmdir()
        self.assertTrue(backup.rollback_configs(str(snap)))
        self.assertFalse(path.exists())
        self.assertTrue(empty.is_dir())

    def test_root_directory_and_broken_links_are_saved_as_links(self):
        self.plugin('single', 'target="link.toml"')
        single = self.env.config_dir / 'link.toml'
        outside = self.env.home / 'outside-config'
        outside.mkdir()
        (outside / 'private').write_bytes(b'private')
        single.symlink_to(outside / 'private')
        self.plugin('folder')
        folder = self.env.config_dir / 'folder'
        folder.mkdir()
        (folder / 'link').symlink_to(outside, target_is_directory=True)
        (folder / 'dangling').symlink_to('../missing')
        snap = self.take()
        self.assertTrue((snap / 'living/folder/link').is_symlink())
        self.assertTrue((snap / 'living/single').is_symlink())
        for path in (single, folder / 'link', folder / 'dangling'):
            path.unlink()
        self.assertTrue(backup.rollback_configs(str(snap)))
        self.assertEqual(os.readlink(single), str(outside / 'private'))
        self.assertEqual(os.readlink(folder / 'link'), str(outside))
        self.assertEqual(os.readlink(folder / 'dangling'), '../missing')
        self.assertEqual((outside / 'private').read_bytes(), b'private')

    def test_linked_destination_parent_cannot_redirect_rollback(self):
        self.plugin('folder')
        dest = self.env.config_dir / 'folder/sub'
        dest.mkdir(parents=True)
        (dest / 'file').write_bytes(b'original')
        snap = self.take()
        dest.rename(dest.with_name('moved'))
        outside = self.env.home / 'not-managed'
        outside.mkdir()
        (outside / 'file').write_bytes(b'untouched')
        dest.symlink_to(outside, target_is_directory=True)
        self.assertFalse(backup.rollback_configs(str(snap)))
        self.assertEqual((outside / 'file').read_bytes(), b'untouched')
        self.assertTrue(dest.is_symlink())

    def test_tampering_and_failed_insurance_are_non_mutating(self):
        self.plugin('demo')
        dest = self.env.config_dir / 'demo'
        dest.mkdir()
        (dest / 'file').write_bytes(b'history')
        snap = self.take()
        (dest / 'file').write_bytes(b'today')
        with patch.object(backup, 'backup_configs', return_value=None):
            self.assertFalse(backup.rollback_configs(str(snap)))
        meta = snap / 'snapshot.json'
        data = json.loads(meta.read_bytes())
        for change in ('version', 'target', 'unsafe leaf', 'payload', 'state'):
            with self.subTest(change=change):
                meta.write_text(json.dumps(data))
                altered = json.loads(meta.read_bytes())
                if change == 'version':
                    altered['version'] = 99
                elif change == 'target':
                    altered['paths']['living/demo']['target'] = '../escape'
                elif change == 'unsafe leaf':
                    altered['paths']['living/demo']['nodes']['../escape'] = 'dir'
                elif change == 'payload':
                    (snap / 'living/demo/file').write_bytes(b'corrupt')
                else:
                    (snap / 'living/demo/file').write_bytes(b'history')
                    (snap / 'state.json').write_text('{}')
                meta.write_text(json.dumps(altered))
                with patch.object(backup, 'backup_configs') as create:
                    self.assertFalse(backup.rollback_configs(str(snap)))
                    create.assert_not_called()
                self.assertEqual((dest / 'file').read_bytes(), b'today')

    def test_refuses_linked_backup_base_without_writing_through_it(self):
        external = self.env.home / 'elsewhere'
        external.mkdir()
        self.env.nyx_dir.mkdir()
        backup.get_backup_base_dir().symlink_to(external, target_is_directory=True)
        self.assertIsNone(backup.backup_configs(interactive=False))
        self.assertEqual(list(external.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
