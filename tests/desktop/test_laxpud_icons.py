"""Run the real merge hooks in TempEnv; every external desktop command is a fixture."""
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys
import tomllib
import unittest
from unittest.mock import Mock, patch

from nyxuri.deploy import engine
from nyxuri.state import store
from tests.utils import TempEnv


class TestLaxpudIcons(unittest.TestCase):
    def setUp(self):
        self.box = self.enterContext(TempEnv())
        self.home = self.box.home
        self.hooks = self.box.env.plugins_src / 'laxpud-icons/hooks'
        self.theme = self.home / '.local/share/icons/Laxpud-Icons'
        self.svg = self.theme / 'apps/fcitx-rime.svg'
        self.root = self.box.env.state_dir / 'icons/laxpud-icons'
        self.noctalia = self.box.env.config_dir / 'noctalia'
        self.fragment = self.noctalia / 'zz-nyxuri-laxpud-rime.toml'
        self.config = self.noctalia / 'noctalia-config.toml'
        self.niri = self.box.env.config_dir / 'niri'
        self.services = self.box.env.config_dir / 'systemd/user'
        self.runtime = self.home / 'runtime'
        self.runtime.mkdir(mode=0o700)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        (self.bin / 'python3').symlink_to(sys.executable)
        self.enterContext(patch.dict(os.environ, PATH=str(self.bin), XDG_RUNTIME_DIR=str(self.runtime),
                                    DBUS_SESSION_BUS_ADDRESS='unix:path=' + str(self.runtime / 'bus'),
                                    WAYLAND_DISPLAY='offline-test'))
        self.enterContext(patch.object(engine, 'missing_packages', return_value=[]))
        self.log = self.home / 'commands'
        for command in ('systemctl', 'dbus-update-activation-environment', 'noctalia', 'gsettings'):
            self.stub(command, 'raise SystemExit("host command must not run")')
        self.stub('gtk-update-icon-cache', "assert args == ['-f', '-t', str(home / '.local/share/icons/Laxpud-Icons')]\n"
                  "(Path(args[2]) / 'icon-theme.cache').write_bytes(b'generated cache')")
        self.stub('dconf', "assert len(args) == 3 and args[0] == 'compile'\n"
                  "keys = Path(args[2]); assert sorted(str(p.relative_to(keys)) for p in keys.rglob('*') if p.is_file()) == ['00-icons', 'locks/00-icons']\n"
                  "assert (keys / '00-icons').read_text() == \"[org/gnome/desktop/interface]\\nicon-theme='Laxpud-Icons'\\ncursor-theme='breeze_cursors'\\ncursor-size=24\\n\"\n"
                  "assert (keys / 'locks/00-icons').read_text() == '/org/gnome/desktop/interface/icon-theme\\n/org/gnome/desktop/interface/cursor-theme\\n/org/gnome/desktop/interface/cursor-size\\n'\n"
                  "Path(args[1]).write_bytes(b'compiled settings')")

    def stub(self, name, body):
        script = self.bin / name
        script.write_text(f'#!{sys.executable}\nimport sys, json\nfrom pathlib import Path\n'
                          f'args = sys.argv[1:]; home = Path.home()\nwith (home / "commands").open("a") as f:\n'
                          f'    print(json.dumps([{name!r}, *args]), file=f)\n{body}\n')
        script.chmod(0o755)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def on(self, refresh=False):
        steps = engine.plugin_on('laxpud-icons', refresh=refresh)
        self.assertTrue(steps[-1].ok, steps)

    def off(self):
        steps = engine.plugin_off('laxpud-icons')
        self.assertTrue(steps[-1].ok, steps)

    def registration(self):
        return tomllib.loads(self.fragment.read_text())['theme']['templates']['user']['laxpud_rime_icon']

    def invoke(self, *argv):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_dynamic_render_aliases_and_exact_session_rollback(self):
        self.noctalia.mkdir()
        original = b'# handwritten\r\n[theme.templates]\r\nbuiltin_ids = [ "gtk3" ]\r\n'
        self.config.write_bytes(original)
        self.niri.mkdir()
        kdl = self.niri / 'icons.kdl'
        kdl.write_bytes(b'// empty icon include\r\n')
        kdl.chmod(0o640)
        self.stub('xsettingsd', 'raise SystemExit("service is not started by installation")')
        self.on()
        aliases = [self.svg.with_name(name) for name in ('org.fcitx.Fcitx5.fcitx-rime.svg',
                   'fcitx_rime_im.svg', 'org.fcitx.Fcitx5.fcitx_rime_im.svg')]
        self.assertIn(b'#e5e1e3', self.svg.read_bytes())
        self.assertEqual([os.readlink(p) for p in aliases], [self.svg.name] * 3)
        self.assertEqual((self.root / 'profile').read_text(), f'user-db:user\nfile-db:{self.root / "settings"}\n')
        self.assertEqual((self.root / 'default-profile').read_text(), 'user-db:user\n')
        kdl_text = kdl.read_text()
        self.assertIn(str(self.root / 'profile'), kdl_text)
        self.assertIn('XCURSOR_THEME "breeze_cursors"', kdl_text)
        self.assertIn('XCURSOR_SIZE "24"', kdl_text)
        self.assertIn('xcursor-theme "breeze_cursors"', kdl_text)
        self.assertIn('xcursor-size 24', kdl_text)
        xsettings_text = (self.root / 'xsettingsd.conf').read_text()
        self.assertIn('Gtk/CursorThemeName "breeze_cursors"', xsettings_text)
        self.assertIn('Gtk/CursorThemeSize 24', xsettings_text)
        env_service = self.services / 'nyxuri-laxpud-icons-env.service'
        x_service = self.services / 'nyxuri-laxpud-icons-xsettings.service'
        self.assertIn(f'"{self.root / "session-env.py"}" deactivate', env_service.read_text())
        self.assertIn(f'"{self.bin / "xsettingsd"}" -c', x_service.read_text())
        drop = self.services / 'niri.service.d/60-nyxuri-laxpud-icons.conf'
        drop_text = drop.read_text()
        self.assertIn(f'Wants={env_service.name} {x_service.name}', drop_text)
        self.assertIn('Environment="XCURSOR_THEME=breeze_cursors"', drop_text)
        self.assertIn('Environment="XCURSOR_SIZE=24"', drop_text)
        registration = self.registration()
        rendered = Path(registration['input_path']).read_text().replace('{{ colors.on_surface.default.hex }}', '#112233')
        staged = Path(registration['output_path'])
        self.assertTrue(staged.is_relative_to(self.root))
        self.assertEqual(self.config.read_bytes(), original)
        command = shlex.split(registration['post_hook'])
        self.assertEqual(command[0], str(self.hooks / 'commit-icon'))
        staged.write_text(rendered)
        aliases[0].unlink()
        self.invoke(*command)
        self.assertEqual(self.svg.read_text(), rendered)
        self.assertEqual(os.readlink(aliases[0]), self.svg.name)
        self.assertEqual(self.calls()[-1], ['gtk-update-icon-cache', '-f', '-t', str(self.theme)])
        self.on(refresh=True)
        self.assertEqual(self.svg.read_text(), rendered)
        self.off()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(kdl.read_bytes(), b'// empty icon include\r\n')
        self.assertEqual(kdl.stat().st_mode & 0o777, 0o640)
        for path in [self.fragment, self.root, self.theme, env_service, x_service, drop, *aliases]:
            self.assertFalse(path.exists() or path.is_symlink(), path)
        self.invoke(*command)
        self.assertFalse(self.root.exists())
        self.on()
        fresh = self.registration()
        Path(fresh['output_path']).write_text(rendered)
        self.invoke(*command)
        self.assertIn(b'#e5e1e3', self.svg.read_bytes())
        self.off()
        self.assertFalse({'noctalia', 'gsettings', 'systemctl', 'dbus-update-activation-environment'} & {c[0] for c in self.calls()})

    def test_missing_desktops_and_optional_tools(self):
        self.on()
        self.assertFalse(self.noctalia.exists())
        self.assertFalse(self.niri.exists())
        self.assertTrue((self.root / 'profile').is_file())
        self.assertFalse((self.services / 'nyxuri-laxpud-icons-xsettings.service').exists())
        self.off()
        (self.bin / 'dconf').unlink()
        self.niri.mkdir()
        self.on()
        self.assertTrue(self.svg.is_file())
        self.assertFalse((self.root / 'profile').exists())
        self.assertFalse((self.niri / 'icons.kdl').exists())
        self.off()
        self.assertFalse(self.root.exists())

    def test_foreign_files_alias_targets_and_edits_survive(self):
        self.noctalia.mkdir()
        self.config.write_text('[theme]\nmode="dark"\n')
        self.svg.parent.mkdir(parents=True)
        alias = self.svg.with_name('fcitx_rime_im.svg')
        alias.symlink_to('user.svg')
        cache = self.theme / 'icon-theme.cache'
        cache.write_bytes(b'user cache')
        self.niri.mkdir()
        kdl = self.niri / 'icons.kdl'
        kdl.write_text('environment { USER "custom"; }\n')
        self.on()
        target = self.registration()
        stage = Path(target['output_path'])
        stage.write_bytes(self.svg.read_bytes())
        self.svg.write_bytes(b'user-edit')
        alias2 = self.svg.with_name('org.fcitx.Fcitx5.fcitx-rime.svg')
        alias2.unlink()
        alias2.symlink_to('my-new-link')
        self.invoke(*shlex.split(target['post_hook']))
        self.on(refresh=True)
        self.assertFalse(self.fragment.exists())
        self.off()
        self.assertEqual(self.svg.read_bytes(), b'user-edit')
        self.assertEqual(cache.read_bytes(), b'user cache')
        self.assertEqual(os.readlink(alias), 'user.svg')
        self.assertEqual(os.readlink(alias2), 'my-new-link')
        self.assertIn('custom', kdl.read_text())
        # The surviving canonical icon is foreign on the next fresh activation, too.
        self.on()
        self.off()
        self.assertEqual(self.svg.read_bytes(), b'user-edit')
        self.assertNotIn('gtk-update-icon-cache', [c[0] for c in self.calls()])

    def test_noctalia_dropin_only_disabled_and_conflicting_config(self):
        self.noctalia.mkdir()
        other = self.noctalia / 'my-theme.toml'
        other.write_bytes(b'# my theme\n[theme]\nmode="light"\n')
        self.on()
        self.assertTrue(self.fragment.is_file())
        with self.fragment.open('ab') as f:
            f.write(b'\n[widget.notes]\ntext = "mine"\n')
        self.off()
        self.assertEqual(self.fragment.read_bytes(), b'\n[widget.notes]\ntext = "mine"\n')
        self.fragment.unlink()
        store.set_plugin('noctalia', state='disabled')
        self.on()
        self.assertFalse(self.fragment.exists())
        self.off()
        store.set_plugin('noctalia', state='enabled')
        other.write_text('[theme.templates.user.laxpud_rime_icon]\ninput_path="mine"\n')
        self.on()
        self.assertFalse(self.fragment.exists())
        self.off()
        self.assertIn('mine', other.read_text())

    def test_symlink_parents_are_not_output_directories(self):
        elsewhere = self.home / 'untouched'
        elsewhere.mkdir()
        self.theme.mkdir(parents=True)
        (self.theme / 'apps').symlink_to(elsewhere)
        self.niri.symlink_to(elsewhere)
        self.on()
        self.off()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertTrue((self.theme / 'apps').is_symlink())
        self.assertTrue(self.niri.is_symlink())

    def test_failed_session_restore_keeps_helpers_and_blocks_callbacks_until_retry(self):
        self.noctalia.mkdir()
        self.config.write_text('[theme]\nmode="dark"\n')
        self.stub('xsettingsd', 'raise SystemExit("not started by installation")')
        self.on()
        command = shlex.split(self.registration()['post_hook'])
        with patch.object(sys, 'path', [str(self.hooks), *sys.path]), patch.dict(sys.modules):
            import icons
            events = []
            def systemctl(*args):
                events.append(args)
                if args[0] == 'stop':
                    self.assertTrue((self.root / 'session-env.py').is_file())
                    self.assertTrue((self.root / 'default-profile').is_file())
                    self.assertFalse(self.fragment.exists())
                    self.assertFalse(json.loads((self.root / 'files.json').read_bytes())['enabled'])
            with patch.object(icons.niri, 'systemctl', side_effect=systemctl):
                with patch.dict(icons.niri.SESSION, sync=Mock(side_effect=OSError('bus offline'))):
                    with self.assertRaisesRegex(OSError, 'bus offline'):
                        icons.deactivate()
                self.invoke(*command)
                self.assertTrue((self.root / 'profile').exists())
                with patch.dict(icons.niri.SESSION, sync=lambda action: events.append(('sync', action))):
                    icons.deactivate()
            stop = ('stop', 'nyxuri-laxpud-icons-xsettings.service', 'nyxuri-laxpud-icons-env.service')
            self.assertEqual(events, [stop, stop, ('sync', 'deactivate'), ('daemon-reload',)])
        self.assertFalse(self.root.exists())

    def test_reload_requires_a_same_uid_daemon_not_a_noctalia_client(self):
        proc = self.home / 'proc'
        pid = proc / '2718'
        pid.mkdir(parents=True)
        (pid / 'exe').symlink_to('/usr/bin/noctalia')
        cmdline = pid / 'cmdline'
        with patch.object(sys, 'path', [str(self.hooks), *sys.path]), patch.dict(sys.modules):
            import icons
            for argv in (b'noctalia\0msg\0config-reload\0', b'noctalia\0config\0validate\0', b'noctalia\0--help\0'):
                cmdline.write_bytes(argv)
                self.assertFalse(icons.running(proc))
            cmdline.write_bytes(b'noctalia\0--daemon\0')
            self.assertTrue(icons.running(proc))
            with patch.object(icons.os, 'getuid', return_value=os.getuid() + 1):
                self.assertFalse(icons.running(proc))
            with patch.dict(icons.niri.SESSION, live_home=lambda: True), patch.object(icons, 'running') as live, \
                 patch.object(icons.subprocess, 'run') as run:
                live.return_value = False
                icons.reload_noctalia(apply=True)
                run.assert_not_called()
                live.return_value = True
                icons.reload_noctalia(apply=True)
                self.assertEqual([c.args[0] for c in run.call_args_list],
                                 [['noctalia', 'msg', 'config-reload'], ['noctalia', 'msg', 'templates-apply']])

    def test_session_helper_refuses_temp_home_even_when_called_directly(self):
        self.invoke(sys.executable, self.hooks / 'session-env.py', 'activate')
        self.invoke(sys.executable, self.hooks / 'session-env.py', 'deactivate')
        self.assertEqual(self.calls(), [])
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_first_snapshot_restores_manager_and_safe_bus_fallback(self):
        self.on()
        sync = runpy.run_path(str(self.root / 'session-env.py'))['sync']
        state = self.runtime / 'nyxuri-laxpud-icons-env.json'
        for previous in (None, '/a path/to/profile'):
            calls = []
            def fake_run(*args):
                calls.append(args)
                return '' if previous is None else f'DCONF_PROFILE={shlex.quote(previous)}\n'
            with patch.dict(sync.__globals__, live_home=lambda: True, run=fake_run):
                sync('activate')
                sync('activate')
                self.assertEqual(json.loads(state.read_bytes()), {'previous_profile': previous})
                self.assertEqual(state.stat().st_mode & 0o777, 0o600)
                sync('deactivate')
            self.assertFalse(state.exists())
            self.assertEqual(calls.count(('systemctl', '--user', 'show-environment')), 1)
            self.assertEqual(calls[1:3], [('dbus-update-activation-environment', '--systemd', f'DCONF_PROFILE={self.root / "profile"}')] * 2)
            if previous is not None:
                self.assertEqual(calls[3:], [('dbus-update-activation-environment', '--systemd', f'DCONF_PROFILE={previous}')])
            else:
                self.assertEqual(calls[3][:2], ('dbus-update-activation-environment', '--systemd'))
                fallback = calls[3][2].removeprefix('DCONF_PROFILE=')
                self.assertEqual(calls[4:], [('systemctl', '--user', 'unset-environment', 'DCONF_PROFILE')])
        self.off()
        if fallback != 'user':
            self.assertEqual(Path(fallback).read_bytes(), b'user-db:user\n')
            self.assertTrue(Path(fallback).is_relative_to(self.runtime))

    def test_clash_verge_icons_skip_when_app_absent_and_lifecycle_when_present(self):
        app_dir = self.home / '.local/share/io.github.clash-verge-rev.clash-verge-rev'
        icons_dir = app_dir / 'icons'
        assets = self.hooks / 'clash-verge'
        self.on()
        self.assertFalse(app_dir.exists())
        self.off()

        app_dir.mkdir(parents=True)
        verge_yaml = app_dir / 'verge.yaml'
        original = b'common_tray_icon: true\nsysproxy_tray_icon: false\n'
        verge_yaml.write_bytes(original)
        self.on()
        for slot in ('common', 'sysproxy', 'tun'):
            self.assertEqual((icons_dir / f'{slot}.png').read_bytes(), (assets / f'{slot}.png').read_bytes())
        self.assertEqual(verge_yaml.read_bytes(), original)

        output = self.invoke(sys.executable, self.hooks / 'activate')
        self.assertIn('sysproxy_tray_icon', output)
        self.assertIn('tun_tray_icon', output)
        self.assertNotIn('common_tray_icon', output)

        self.on(refresh=True)
        for slot in ('common', 'sysproxy', 'tun'):
            self.assertEqual((icons_dir / f'{slot}.png').read_bytes(), (assets / f'{slot}.png').read_bytes())
        self.assertEqual(verge_yaml.read_bytes(), original)

        self.off()
        for slot in ('common', 'sysproxy', 'tun'):
            self.assertFalse((icons_dir / f'{slot}.png').exists())
        self.assertFalse(icons_dir.exists())
        self.assertTrue(app_dir.is_dir())
        self.assertEqual(verge_yaml.read_bytes(), original)

    def test_clash_verge_icons_preserve_foreign_files_siblings_and_symlinks(self):
        app_dir = self.home / '.local/share/io.github.clash-verge-rev.clash-verge-rev'
        icons_dir = app_dir / 'icons'
        assets = self.hooks / 'clash-verge'
        icons_dir.mkdir(parents=True)
        sibling = icons_dir / 'common-1796007376522.png'
        sibling.write_bytes(b'old-common')
        foreign = icons_dir / 'sysproxy.png'
        foreign.write_bytes(b'user-sysproxy')

        self.on()
        self.assertFalse((icons_dir / 'common.png').exists())
        self.assertEqual(sibling.read_bytes(), b'old-common')
        self.assertEqual(foreign.read_bytes(), b'user-sysproxy')
        self.assertEqual((icons_dir / 'tun.png').read_bytes(), (assets / 'tun.png').read_bytes())

        (icons_dir / 'tun.png').write_bytes(b'user-tun')
        self.off()
        self.assertEqual(sibling.read_bytes(), b'old-common')
        self.assertEqual(foreign.read_bytes(), b'user-sysproxy')
        self.assertEqual((icons_dir / 'tun.png').read_bytes(), b'user-tun')
        self.assertTrue(icons_dir.is_dir())

        elsewhere = self.home / 'untouched-clash-verge'
        elsewhere.mkdir()
        for child in icons_dir.iterdir():
            child.unlink()
        icons_dir.rmdir()
        icons_dir.symlink_to(elsewhere)
        self.on()
        self.off()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertTrue(icons_dir.is_symlink())

        icons_dir.unlink()
        app_dir.rmdir()
        app_dir.symlink_to(elsewhere)
        self.on()
        self.off()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertTrue(app_dir.is_symlink())
