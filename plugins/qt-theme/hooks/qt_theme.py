"""Manage Noctalia drop-in, color scheme staging, and Niri Qt/KDE lifecycle."""
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tomllib

import niri_qt
from qt_files import ROOT, identity, locked, publish, regular


HOOKS = Path(__file__).resolve().parent
TEMPLATE = Path.home() / '.config/laxland/templates/qt-theme/kde-material-you.colors'
NOCTALIA = Path.home() / '.config/noctalia'
FRAGMENT = NOCTALIA / 'zz-laxland-qt-theme.toml'
SCHEME_OUT = Path.home() / '.local/share/color-schemes/LaxlandMaterialYou.colors'
RENDERED = ROOT / 'rendered.colors'
NAME = 'qt_theme_colors'

# Dark Material You fallback values used before the first live Noctalia render completes.
FALLBACK_RGB = {
    'primary': '196,197,220',
    'on_primary': '45,47,65',
    'primary_container': '38,40,58',
    'on_primary_container': '142,143,165',
    'tertiary': '221,190,207',
    'error': '255,180,171',
    'surface': '19,19,21',
    'on_surface': '229,225,227',
    'on_surface_variant': '199,197,205',
    'surface_container_low': '28,27,29',
    'surface_container': '32,31,33',
    'surface_container_high': '42,42,43',
}


def matches(state, path):
    value = state.files.get(str(path.relative_to(Path.home())))
    return value is not None and value == identity(path)


def _fallback_scheme():
    text = (HOOKS.parent / 'kde-material-you.colors').read_text(encoding='utf-8')
    for token, rgb in FALLBACK_RGB.items():
        text = text.replace(f'{{{{ colors.{token}.default.rgb_csv }}}}', rgb)
    niri_qt.SESSION['validate_colors_text'](text)
    return text.encode('utf-8')


def noctalia_ready():
    if NOCTALIA.resolve() != NOCTALIA or not NOCTALIA.is_dir():
        return False
    configs = [p for p in NOCTALIA.glob('*.toml') if p != FRAGMENT and regular(p)]
    if not configs:
        return False
    sys.path.insert(0, str(HOOKS.parents[2]))
    from laxland.state.store import get_plugin
    if (get_plugin('noctalia') or {}).get('state') == 'disabled':
        return False
    for path in configs:
        with path.open('rb') as handle:
            try:
                data = tomllib.load(handle)
                if (data.get('include', {}).get('autoload') is False or
                        NAME in data.get('theme', {}).get('templates', {}).get('user', {})):
                    return False
            except (ValueError, AttributeError, TypeError):
                print(f'[!] Cannot safely register Qt color template alongside {path}', file=sys.stderr)
                return False
    return True


def stage(generation):
    if not isinstance(generation, str) or not re.fullmatch('[a-f0-9]{32}', generation):
        raise ValueError('Invalid Noctalia render generation')
    return ROOT / generation / 'kde-material-you.colors'


def unregister(state):
    body = state.data.pop('fragment', None)
    if body and not matches(state, FRAGMENT) and regular(FRAGMENT):
        raw = FRAGMENT.read_bytes()
        prefix = body.encode('utf-8')
        if raw.startswith(prefix):
            remainder = raw[len(prefix):]
            try:
                original = tomllib.loads(body)['theme']['templates']['user'][NAME]
                current = tomllib.loads(raw.decode('utf-8'))['theme']['templates']['user'][NAME]
                tomllib.loads(remainder.decode('utf-8'))
            except (KeyError, TypeError, ValueError):
                pass
            else:
                if current == original:
                    publish(FRAGMENT, remainder, FRAGMENT.stat().st_mode & 0o777)
    state.withdraw(FRAGMENT)
    return body is not None


def register(state):
    if not regular(TEMPLATE) or not noctalia_ready():
        return unregister(state)
    generation = state.data['generation']
    target = stage(generation)
    if target.parent.resolve() != target.parent:
        raise ValueError('Unsafe Noctalia staging directory')
    target.parent.mkdir(mode=0o700, exist_ok=True)
    fields = {
        'input_path': str(TEMPLATE),
        'output_path': str(target),
        'requires_path': str(target.parent),
        'post_hook': shlex.join([str(HOOKS / 'commit-qt'), generation]),
    }
    body = (
        '# Managed by Laxland qt-theme: render Material You colors for Niri Qt/KDE.\n'
        f'[theme.templates.user.{NAME}]\n'
        + ''.join(f'{key} = {json.dumps(value, ensure_ascii=False)}\n' for key, value in fields.items())
    )
    if state.put(FRAGMENT, body.encode('utf-8')):
        state.data['fragment'] = body
        return True
    print(f'[!] Preserved foreign Noctalia drop-in: {FRAGMENT}', file=sys.stderr)
    return False


def running(proc=Path('/proc')):
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != os.getuid() or (entry / 'exe').readlink().name != 'noctalia':
                continue
            argv = (entry / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')[1:]
            if argv in ([], [b'--daemon'], [b'daemon']):
                return True
        except OSError:
            continue
    return False


def reload_noctalia(apply=False):
    if not (niri_qt.SESSION['live_home']() and shutil.which('noctalia') and running()):
        return
    for action in (['config-reload', 'templates-apply'] if apply else ['config-reload']):
        try:
            subprocess.run(['noctalia', 'msg', action], check=True, timeout=30)
        except (subprocess.SubprocessError, OSError) as exc:
            print(f'[!] Noctalia IPC unavailable: {exc}', file=sys.stderr)
            break


def activate():
    with locked(create=True) as state:
        if not state.data.get('enabled'):
            state.data['generation'] = secrets.token_hex(16)
        state.data['enabled'] = True
        if not matches(state, RENDERED):
            fallback = _fallback_scheme()
            state.put(RENDERED, fallback, 0o600)
            state.put(SCHEME_OUT, fallback, 0o644)
        niri_qt.install(state)
        reload_needed = register(state)
        registered = 'fragment' in state.data
    # Start the Niri session service and ask Noctalia to render outside the state lock.
    niri_qt.start_if_live()
    if reload_needed:
        reload_noctalia(apply=registered)


def commit(generation):
    should_apply = False
    with locked() as state:
        if not state or not state.data.get('enabled') or generation != state.data.get('generation'):
            return
        if not matches(state, FRAGMENT) or not noctalia_ready():
            return
        target = stage(generation)
        if not regular(target):
            return
        data = target.read_bytes()
        niri_qt.SESSION['validate_colors_text'](data.decode('utf-8'))
        state.put(RENDERED, data, 0o600)
        state.put(SCHEME_OUT, data, 0o644)
        should_apply = True
    if should_apply:
        niri_qt.SESSION['apply_live']()


def deactivate():
    with locked() as state:
        if not state:
            return
        state.data['enabled'] = False
        state.save()
        reload_needed = unregister(state)
        generation = state.data.get('generation')
        if generation:
            target = stage(generation)
            if target.parent.resolve() == target.parent:
                target.unlink(missing_ok=True)
                with suppress(OSError):
                    target.parent.rmdir()
        niri_qt.remove(state)
        for path in (SCHEME_OUT, RENDERED):
            state.withdraw(path)
        if SCHEME_OUT.parent.resolve() == SCHEME_OUT.parent:
            with suppress(OSError):
                SCHEME_OUT.parent.rmdir()
        state.data.pop('generation', None)
    if reload_needed:
        reload_noctalia()
