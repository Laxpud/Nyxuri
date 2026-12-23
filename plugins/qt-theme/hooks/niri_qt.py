"""Install and withdraw Niri Qt environment slots and Plasma-safe systemd lifecycle units."""
from contextlib import suppress
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from qt_files import ROOT


HOOKS = Path(__file__).resolve().parent
CONFIG = Path.home() / '.config'
SYSTEMD = CONFIG / 'systemd/user'
SESSION_SERVICE = SYSTEMD / 'laxland-qt-theme-session.service'
RECOVER_SERVICE = SYSTEMD / 'laxland-qt-theme-recover.service'
RECOVER_WANTS = SYSTEMD / 'graphical-session-pre.target.wants/laxland-qt-theme-recover.service'
DROP_IN = SYSTEMD / 'niri.service.d/61-laxland-qt-theme.conf'
KDL = CONFIG / 'niri/qt.kdl'
HELPER = ROOT / 'session-qt.py'
# Load the blueprint directly so recovery never executes a mutated state copy.
SESSION = runpy.run_path(str(HOOKS / 'session-qt.py'))


def manager_available():
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    return SESSION['live_home']() and (runtime / 'systemd/private').is_socket()


def systemctl(*args, check=True):
    if manager_available() and shutil.which('systemctl'):
        return subprocess.run(['systemctl', '--user', *args], check=check, capture_output=True, text=True, timeout=30)
    return None


def niri_active():
    res = systemctl('is-active', 'niri.service', check=False)
    return res is not None and res.returncode == 0 and res.stdout.strip() == 'active'


def reload_niri():
    if SESSION['live_home']() and os.environ.get('NIRI_SOCKET') and shutil.which('niri'):
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(['niri', 'msg', 'action', 'load-config-file'], check=False, capture_output=True, timeout=10)


def quoted(value):
    return json.dumps(str(value).replace('%', '%%'), ensure_ascii=False)


def executable(value):
    return quoted(str(value).replace('$', '$$'))


def install(state):
    if not state.put(HELPER, (HOOKS / 'session-qt.py').read_bytes(), 0o700):
        raise ValueError(f'Conflicting private Niri Qt helper: {HELPER}')

    command = f'{executable(sys.executable)} {executable(HELPER)}'
    session_service = (
        '[Unit]\n'
        'Description=Isolate Laxland Qt/KDE Material You theme for Niri session\n'
        f'After=graphical-session-pre.target {RECOVER_SERVICE.name}\n'
        'Before=niri.service\n'
        'PartOf=niri.service graphical-session.target\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        f'ExecStart={command} activate\n'
        f'ExecStop={command} deactivate\n'
    )
    recover_service = (
        '[Unit]\n'
        'Description=Recover Plasma kdeglobals if a prior Niri session ended uncleanly\n'
        'Before=graphical-session-pre.target\n'
        f'ConditionPathExists={ROOT / "session.json"}\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        f'ExecStart={command} recover\n'
    )
    service_dirs = (DROP_IN.parent, RECOVER_WANTS.parent, SYSTEMD, SYSTEMD.parent)
    state.data.setdefault('service_dirs', [str(p.relative_to(CONFIG)) for p in service_dirs if not p.exists()])

    if not state.put(SESSION_SERVICE, session_service.encode('utf-8')):
        print(f'[!] Foreign service preserved; skipped Niri Qt integration: {SESSION_SERVICE}', file=sys.stderr)
        return
    if state.put(RECOVER_SERVICE, recover_service.encode('utf-8')):
        state.put(RECOVER_WANTS, f'../{RECOVER_SERVICE.name}', link=True)

    drop = (
        '[Unit]\n'
        f'Wants={SESSION_SERVICE.name}\n'
        f'After={SESSION_SERVICE.name}\n\n'
        '[Service]\n'
        'Environment="QT_QPA_PLATFORMTHEME=kde"\n'
        'Environment="QT_QUICK_CONTROLS_STYLE=org.kde.desktop"\n'
        'Environment="PLASMA_INTEGRATION_USE_PORTAL=1"\n'
    )
    state.put(DROP_IN, drop.encode('utf-8'))

    if KDL.parent.is_dir() and KDL.parent.resolve() == KDL.parent:
        kdl = (
            '// Managed by Laxland qt-theme: isolate Qt/KDE theme inside Niri.\n'
            'environment {\n'
            '    QT_QPA_PLATFORMTHEME "kde"\n'
            '    QT_QUICK_CONTROLS_STYLE "org.kde.desktop"\n'
            '    PLASMA_INTEGRATION_USE_PORTAL "1"\n'
            '}\n'
        )
        state.put(KDL, kdl.encode('utf-8'), niri_slot=True)
    systemctl('daemon-reload')


def start_if_live():
    """Apply immediately when enabling the plugin inside an already-running Niri session."""
    if niri_active():
        systemctl('start', SESSION_SERVICE.name, check=False)
        reload_niri()


def remove(state):
    installed = [p.name for p in (SESSION_SERVICE, RECOVER_SERVICE) if str(p.relative_to(Path.home())) in state.files]
    if installed:
        systemctl('stop', SESSION_SERVICE.name, check=False)
    # Retry restoration in case the systemd unit was not loaded or ExecStop failed.
    SESSION['deactivate']()
    state.withdraw(KDL, niri_slot=True)
    for path in (DROP_IN, RECOVER_WANTS, RECOVER_SERVICE, SESSION_SERVICE, HELPER):
        state.withdraw(path)
    (ROOT / 'session.lock').unlink(missing_ok=True)
    created = state.data.pop('service_dirs', [])
    for directory in (DROP_IN.parent, RECOVER_WANTS.parent, SYSTEMD, SYSTEMD.parent):
        rel = str(directory.relative_to(CONFIG))
        if rel in created and directory.resolve() == directory:
            with suppress(OSError):
                directory.rmdir()
    if installed:
        systemctl('daemon-reload', check=False)
    reload_niri()
