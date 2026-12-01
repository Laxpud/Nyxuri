#!/usr/bin/env python3
"""Publish the Niri-only dconf profile without changing any desktop's settings."""
import json
import os
from pathlib import Path
import pwd
import shlex
import subprocess
import sys
import tempfile

ROOT = Path.home() / '.local/state/nyxuri/icons/laxpud-icons'


def live_home():
    try:
        return Path.home().resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError):
        return False


def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=10).stdout


def private_file(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    try:
        os.link(f.name, path)
    finally:
        os.unlink(f.name)


def sync(action):
    if not live_home():
        return
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    if not runtime.is_absolute() or runtime.resolve() != runtime or not runtime.is_dir():
        if action == 'activate':
            raise ValueError('Cannot snapshot the session without XDG_RUNTIME_DIR')
        return
    info = runtime.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f'Not a private runtime directory: {runtime}')
    state = runtime / 'nyxuri-laxpud-icons-env.json'
    if state.is_symlink() or (state.exists() and not state.is_file()):
        raise ValueError(f'Unsafe session snapshot: {state}')

    if action == 'activate':
        if not (ROOT / 'profile').is_file():
            raise ValueError('Niri icon profile is unavailable')
        if not state.exists():
            environment = run('systemctl', '--user', 'show-environment').splitlines()
            previous = next((shlex.split(line)[0].partition('=')[2] for line in environment
                             if line.startswith('DCONF_PROFILE=')), None)
            private_file(state, json.dumps({'previous_profile': previous}).encode())
        run('dbus-update-activation-environment', '--systemd', f'DCONF_PROFILE={ROOT / "profile"}')
    elif state.exists():
        previous = json.loads(state.read_bytes())['previous_profile']
        # Older installs could have left their soon-to-be-removed profile in
        # the manager. Restoring that path would strand the bus after off.
        if previous in (str(ROOT / 'profile'), str(ROOT / 'default-profile')):
            previous = None
        fallback = previous
        if previous is None:
            # D-Bus cannot unset variables. Its fallback must live as long as
            # the bus, not as long as the plugin or its systemd service files.
            if Path('/etc/dconf/profile/user').is_file():
                fallback = 'user'
            else:
                fallback = runtime / 'nyxuri-laxpud-icons-default-profile'
                if not fallback.exists():
                    private_file(fallback, b'user-db:user\n')
                if fallback.is_symlink() or not fallback.is_file() or fallback.read_bytes() != b'user-db:user\n':
                    raise ValueError(f'Unsafe fallback profile: {fallback}')
        run('dbus-update-activation-environment', '--systemd', f'DCONF_PROFILE={fallback}')
        if previous is None:
            run('systemctl', '--user', 'unset-environment', 'DCONF_PROFILE')
        state.unlink()


if __name__ == '__main__':
    if sys.argv[1:] not in (['activate'], ['deactivate']):
        raise SystemExit('Usage: session-env.py {activate|deactivate}')
    sync(sys.argv[1])
