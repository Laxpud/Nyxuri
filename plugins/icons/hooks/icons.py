"""Noctalia writes a private staging file; only this hook may publish the live icon."""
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
import xml.etree.ElementTree as ET

from icon_files import ROOT, identity, locked, publish, regular
import clash_verge
import niri

HOOKS = Path(__file__).resolve().parent
THEME = Path.home() / '.local/share/icons/Laxland-Icons'
SVG = THEME / 'apps/fcitx-rime.svg'
TEMPLATE = THEME / 'templates/fcitx-rime.svg'
ALIASES = ('org.fcitx.Fcitx5.fcitx-rime.svg', 'fcitx_rime_im.svg', 'org.fcitx.Fcitx5.fcitx_rime_im.svg')
CACHE = THEME / 'icon-theme.cache'
NOCTALIA = Path.home() / '.config/noctalia'
FRAGMENT = NOCTALIA / 'zz-laxland-icons-rime.toml'
NAME = 'icons_rime_icon'


def matches(state, path):
    value = state.files.get(str(path.relative_to(Path.home())))
    return value is not None and value == identity(path)


def aliases_and_cache(state):
    for name in ALIASES:
        state.put(SVG.with_name(name), SVG.name, link=True)
    if not shutil.which('gtk-update-icon-cache') or (identity(CACHE) is not None and not matches(state, CACHE)):
        return
    try:
        subprocess.run(['gtk-update-icon-cache', '-f', '-t', str(THEME)], check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'[!] Icon cache update skipped: {exc}', file=sys.stderr)
    else:
        if regular(CACHE):
            state.files[str(CACHE.relative_to(Path.home()))] = identity(CACHE)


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
        with path.open('rb') as f:
            try:
                data = tomllib.load(f)
                if (data.get('include', {}).get('autoload') is False or
                        NAME in data.get('theme', {}).get('templates', {}).get('user', {})):
                    return False
            except (ValueError, AttributeError, TypeError):
                print(f'[!] Cannot safely register an icon template alongside {path}', file=sys.stderr)
                return False
    return True


def stage(generation):
    if not isinstance(generation, str) or not re.fullmatch('[a-f0-9]{32}', generation):
        raise ValueError('Invalid Noctalia render generation')
    return ROOT / generation / SVG.name


def unregister(state):
    body = state.data.pop('fragment', None)
    if body and not matches(state, FRAGMENT) and regular(FRAGMENT):
        # A user can append another table to our drop-in. Remove our original
        # prefix only if both the table and the independent suffix still parse.
        raw = FRAGMENT.read_bytes()
        prefix = body.encode()
        if raw.startswith(prefix):
            remainder = raw[len(prefix):]
            try:
                original = tomllib.loads(body)['theme']['templates']['user'][NAME]
                current = tomllib.loads(raw.decode())['theme']['templates']['user'][NAME]
                tomllib.loads(remainder.decode())
            except (KeyError, TypeError, ValueError):
                pass
            else:
                if current == original:
                    publish(FRAGMENT, remainder, FRAGMENT.stat().st_mode & 0o777)
    state.withdraw(FRAGMENT)
    return body is not None


def register(state):
    if not regular(TEMPLATE) or not noctalia_ready() or not matches(state, SVG):
        return unregister(state)
    generation = state.data['generation']
    target = stage(generation)
    if target.parent.resolve() != target.parent:
        raise ValueError('Unsafe Noctalia staging directory')
    target.parent.mkdir(mode=0o700, exist_ok=True)
    fields = {'input_path': str(TEMPLATE), 'output_path': str(target), 'requires_path': str(target.parent),
              'post_hook': shlex.join([str(HOOKS / 'commit-icon'), generation])}
    body = f'[theme.templates.user.{NAME}]\n' + ''.join(f'{key} = {json.dumps(value, ensure_ascii=False)}\n' for key, value in fields.items())
    if state.put(FRAGMENT, body.encode()):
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
            # The IPC client and every one-shot subcommand use the same executable.
            if argv in ([], [b'--daemon']):
                return True
        except OSError:
            continue
    return False


def reload_noctalia(apply=False):
    if not (niri.SESSION['live_home']() and shutil.which('noctalia') and running()):
        return
    for action in (['config-reload', 'templates-apply'] if apply else ['config-reload']):
        try:
            subprocess.run(['noctalia', 'msg', action], check=True, timeout=15)
        except (subprocess.SubprocessError, OSError) as exc:
            print(f'[!] Noctalia IPC unavailable: {exc}', file=sys.stderr)
            break


def activate():
    with locked(create=True) as state:
        if not state.data.get('enabled'):
            state.data['generation'] = secrets.token_hex(16)
        state.data['enabled'] = True
        # Refresh must not repaint the last successful palette with the offline color.
        if not matches(state, SVG):
            fallback = (HOOKS.parent / 'templates/fcitx-rime.svg').read_bytes().replace(b'{{ colors.on_surface.default.hex }}', b'#e5e1e3')
            state.put(SVG, fallback)
        if matches(state, SVG):
            aliases_and_cache(state)
        niri.install(state)
        clash_verge.install(state)
        reload_needed = register(state)
        registered = 'fragment' in state.data
    # Noctalia may wait for its post-hook: never request a render while holding the state lock.
    if reload_needed:
        reload_noctalia(apply=registered)


def commit(generation):
    with locked() as state:
        if not state or not state.data.get('enabled') or generation != state.data.get('generation'):
            return
        if not matches(state, FRAGMENT) or not noctalia_ready():
            return
        target = stage(generation)
        if not regular(target):
            return
        data = target.read_bytes()
        if b'{{' in data or ET.fromstring(data).tag != '{http://www.w3.org/2000/svg}svg':
            raise ValueError('Noctalia did not produce a rendered SVG')
        if state.put(SVG, data):
            aliases_and_cache(state)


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
        niri.remove(state)
        clash_verge.remove(state)
        for path in [SVG.with_name(name) for name in ALIASES] + [SVG, CACHE]:
            state.withdraw(path)
        for path in (SVG.parent, THEME):
            if path.resolve() == path:
                with suppress(OSError):
                    path.rmdir()
        state.data.pop('generation', None)
    if reload_needed:
        reload_noctalia()
