"""Prepare private Niri settings; service start/stop brackets the actual session."""
import json
import os
from contextlib import suppress
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

from icon_files import ROOT

HOOKS = Path(__file__).resolve().parent
CONFIG = Path.home() / '.config'
SYSTEMD = CONFIG / 'systemd/user'
ENV_SERVICE = SYSTEMD / 'nyxuri-laxpud-icons-env.service'
X_SERVICE = SYSTEMD / 'nyxuri-laxpud-icons-xsettings.service'
DROP_IN = SYSTEMD / 'niri.service.d/60-nyxuri-laxpud-icons.conf'
KDL = CONFIG / 'niri/icons.kdl'
HELPER = ROOT / 'session-env.py'
CURSOR_THEME = 'breeze_cursors'
CURSOR_SIZE = 24
# Use the blueprint for recovery: never execute a potentially edited state copy ourselves.
SESSION = runpy.run_path(str(HOOKS / 'session-env.py'))


def manager_available():
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    return SESSION['live_home']() and (runtime / 'systemd/private').is_socket()


def systemctl(*args):
    if manager_available():
        subprocess.run(['systemctl', '--user', *args], check=True, timeout=30)


def quoted(value):
    # systemd expands specifiers even inside quotes; Exec* also expands dollars.
    return json.dumps(str(value).replace('%', '%%'), ensure_ascii=False)


def executable(value):
    return quoted(str(value).replace('$', '$$'))


def install(state):
    if not shutil.which('dconf'):
        print('[i] dconf not installed; skipped Niri session icon isolation')
        return
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        work = Path(temporary)
        keys = work / 'keyfiles'
        (keys / 'locks').mkdir(parents=True)
        (keys / '00-icons').write_text(
            f"[org/gnome/desktop/interface]\n"
            f"icon-theme='Laxpud-Icons'\n"
            f"cursor-theme='{CURSOR_THEME}'\n"
            f"cursor-size={CURSOR_SIZE}\n"
        )
        (keys / 'locks/00-icons').write_text(
            '/org/gnome/desktop/interface/icon-theme\n'
            '/org/gnome/desktop/interface/cursor-theme\n'
            '/org/gnome/desktop/interface/cursor-size\n'
        )
        subprocess.run(['dconf', 'compile', str(work / 'settings'), str(keys)], check=True, timeout=10)
        settings = (work / 'settings').read_bytes()

    profile = ROOT / 'profile'
    for name, content in [('settings', settings), ('profile', f'user-db:user\nfile-db:{ROOT / "settings"}\n'.encode()),
                          ('default-profile', b'user-db:user\n'), (HELPER.name, (HOOKS / HELPER.name).read_bytes())]:
        if not state.put(ROOT / name, content, 0o600):
            raise ValueError(f'Conflicting private Niri file: {ROOT / name}')

    command = f'{executable(sys.executable)} {executable(HELPER)}'
    env_service = ('[Unit]\nDescription=Sync Niri icon profile for D-Bus activation\nBefore=niri.service\n'
                   'PartOf=niri.service graphical-session.target\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n'
                   f'ExecStart={command} activate\nExecStop={command} deactivate\n')
    service_dirs = (DROP_IN.parent, SYSTEMD, SYSTEMD.parent)
    state.data.setdefault('service_dirs', [p.name for p in service_dirs if not p.exists()])
    if not state.put(ENV_SERVICE, env_service.encode()):
        print(f'[!] Foreign service preserved; skipped Niri integration: {ENV_SERVICE}')
        return
    wants = [ENV_SERVICE.name]
    xsettingsd = shutil.which('xsettingsd')
    conf = ROOT / 'xsettingsd.conf'
    if xsettingsd:
        service = ('[Unit]\nDescription=Set Niri XWayland icon theme\nAfter=niri.service graphical-session.target\n'
                   'PartOf=niri.service graphical-session.target\nStartLimitIntervalSec=30\nStartLimitBurst=5\n'
                   f'\n[Service]\nExecStart={executable(xsettingsd)} -c {executable(conf)}\n'
                   'Restart=on-failure\nRestartSec=2\n')
        xsettings_conf = (
            f'Net/IconThemeName "Laxpud-Icons"\n'
            f'Gtk/CursorThemeName "{CURSOR_THEME}"\n'
            f'Gtk/CursorThemeSize {CURSOR_SIZE}\n'
        )
        if state.put(conf, xsettings_conf.encode(), 0o600) and state.put(X_SERVICE, service.encode()):
            wants.append(X_SERVICE.name)
    else:
        print('[i] xsettingsd not installed; skipped XWayland icon synchronization')
        if str(X_SERVICE.relative_to(Path.home())) in state.files:
            systemctl('stop', X_SERVICE.name)
            state.withdraw(X_SERVICE)
            state.withdraw(conf)
    drop = (f'[Unit]\nWants={" ".join(wants)}\nAfter={ENV_SERVICE.name}\n\n[Service]\n'
            f'Environment={quoted("DCONF_PROFILE=" + str(profile))}\n'
            f'Environment={quoted("XCURSOR_THEME=" + CURSOR_THEME)}\n'
            f'Environment={quoted("XCURSOR_SIZE=" + str(CURSOR_SIZE))}\n')
    state.put(DROP_IN, drop.encode())
    if KDL.parent.is_dir() and KDL.parent.resolve() == KDL.parent:
        kdl = (f'environment {{\n'
               f'    DCONF_PROFILE {json.dumps(str(profile), ensure_ascii=False)}\n'
               f'    XCURSOR_THEME {json.dumps(CURSOR_THEME, ensure_ascii=False)}\n'
               f'    XCURSOR_SIZE "{CURSOR_SIZE}"\n'
               f'}}\n\n'
               f'cursor {{\n'
               f'    xcursor-theme {json.dumps(CURSOR_THEME, ensure_ascii=False)}\n'
               f'    xcursor-size {CURSOR_SIZE}\n'
               f'}}\n')
        state.put(KDL, kdl.encode(), niri_slot=True)
    systemctl('daemon-reload')


def remove(state):
    installed = [path.name for path in (X_SERVICE, ENV_SERVICE) if str(path.relative_to(Path.home())) in state.files]
    if installed:
        systemctl('stop', *installed)
    # ExecStop normally consumed the snapshot. Retry before removing dependencies
    # if the service wasn't loaded, or if a previous ExecStop failed.
    SESSION['sync']('deactivate')
    state.withdraw(KDL, niri_slot=True)
    for path in (DROP_IN, X_SERVICE, ENV_SERVICE, ROOT / 'xsettingsd.conf', HELPER, ROOT / 'default-profile',
                 ROOT / 'profile', ROOT / 'settings'):
        state.withdraw(path)
    created = state.data.pop('service_dirs', [])
    for directory in (DROP_IN.parent, SYSTEMD, SYSTEMD.parent):
        if directory.name in created and directory.resolve() == directory:
            with suppress(OSError):
                directory.rmdir()
    if installed:
        systemctl('daemon-reload')
