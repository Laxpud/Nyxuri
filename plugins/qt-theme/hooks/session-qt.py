#!/usr/bin/env python3
"""Isolate Niri Qt/KDE Material You theme and Breeze icons without polluting Plasma."""
from contextlib import contextmanager, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


ROOT = Path.home() / '.local/state/laxland/qt/qt-theme'
KDEGLOBALS = Path.home() / '.config/kdeglobals'
BASELINE = ROOT / 'kdeglobals.baseline'
SESSION_STATE = ROOT / 'session.json'
RENDERED = ROOT / 'rendered.colors'
SESSION_LOCK = ROOT / 'session.lock'

COLOR_SECTIONS = (
    'ColorEffects:Disabled',
    'ColorEffects:Inactive',
    'Colors:Button',
    'Colors:Complementary',
    'Colors:Header',
    'Colors:Header][Inactive',
    'Colors:Selection',
    'Colors:Tooltip',
    'Colors:View',
    'Colors:Window',
    'WM',
)
REQUIRED_SECTIONS = (
    'Colors:Button',
    'Colors:Header',
    'Colors:Selection',
    'Colors:View',
    'Colors:Window',
    'General',
)
MANAGED_ENV = {
    'QT_QPA_PLATFORMTHEME': 'kde',
    'QT_QUICK_CONTROLS_STYLE': 'org.kde.desktop',
    'PLASMA_INTEGRATION_USE_PORTAL': '1',
}
NEUTRAL_DBUS_ENV = {
    'QT_QPA_PLATFORMTHEME': '',
    'QT_QUICK_CONTROLS_STYLE': '',
    'PLASMA_INTEGRATION_USE_PORTAL': '0',
}
RGB_RE = re.compile(r'^\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*$')


def live_home():
    try:
        return Path.home().resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError):
        return False


def _atomic_write(path, data, mode=0o600):
    if path.parent.resolve() != path.parent:
        raise OSError(f'Symlink in output path: {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
        os.fchmod(handle.fileno(), mode)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _parse_rgb(value):
    match = RGB_RE.match(value or '')
    if not match:
        return None
    parts = tuple(int(channel) for channel in match.groups())
    if any(channel > 255 for channel in parts):
        return None
    return parts


def parse_kconfig(text):
    """Parse KConfig INI preserving full section headers such as [Colors:Header][Inactive]."""
    blocks = []
    current_name = None
    current_lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']') and len(stripped) > 2:
            if current_name is not None or current_lines:
                blocks.append((current_name, current_lines))
            current_name = stripped[1:-1]
            current_lines = []
        else:
            current_lines.append(line)
    if current_name is not None or current_lines:
        blocks.append((current_name, current_lines))
    return blocks


def extract_kv(lines):
    result = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or stripped.startswith(';') or '=' not in stripped:
            continue
        key, _, value = stripped.partition('=')
        result[key.strip()] = value.strip()
    return result


def validate_colors_text(text):
    """Validate rendered Material You KDE color scheme and return parsed section map."""
    if '{{' in text or '}}' in text:
        raise ValueError('Unrendered template placeholders remain in KDE color scheme')
    blocks = parse_kconfig(text)
    sections = {}
    for name, lines in blocks:
        if name is not None:
            sections[name] = lines
    for required in REQUIRED_SECTIONS:
        if required not in sections:
            raise ValueError(f'Missing required section [{required}] in KDE color scheme')
    window_kv = extract_kv(sections['Colors:Window'])
    general_kv = extract_kv(sections['General'])
    if _parse_rgb(window_kv.get('BackgroundNormal')) is None:
        raise ValueError('Invalid [Colors:Window] BackgroundNormal RGB value')
    if _parse_rgb(general_kv.get('AccentColor')) is None:
        raise ValueError('Invalid [General] AccentColor RGB value')
    return sections


def is_dark_scheme(sections):
    """Infer dark vs light mode from rendered window background luminance."""
    r, g, b = _parse_rgb(extract_kv(sections['Colors:Window'])['BackgroundNormal'])
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) < 128.0


def _patch_section(lines, updates, removals=()):
    """Update or append keys in a KConfig section while keeping unrelated keys intact."""
    seen = set()
    output = []
    removal_set = set(removals)
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith('#') and not stripped.startswith(';') and '=' in stripped:
            key = stripped.partition('=')[0].strip()
            if key in removal_set:
                continue
            if key in updates:
                if key not in seen:
                    output.append(f'{key}={updates[key]}')
                    seen.add(key)
                continue
        output.append(line)
    # Trim trailing blank lines before appending missing keys to keep spacing tidy.
    trailing = []
    while output and not output[-1].strip():
        trailing.append(output.pop())
    for key, value in updates.items():
        if key not in seen:
            output.append(f'{key}={value}')
    output.extend(reversed(trailing))
    return output


def merge_kdeglobals(baseline_text, rendered_text):
    """Overlay dynamic Material You colors, Breeze style, and dark/light Breeze icons onto kdeglobals."""
    sections = validate_colors_text(rendered_text)
    dark = is_dark_scheme(sections)
    icon_theme = 'breeze-dark' if dark else 'breeze'
    accent = extract_kv(sections['General'])['AccentColor']

    patch_targets = {
        'General': (
            {
                'AccentColor': accent,
                'ColorScheme': 'LaxlandMaterialYou',
                'LastUsedCustomAccentColor': accent,
                'shadeSortColumn': 'true',
            },
            ('ColorSchemeHash',),
        ),
        'Icons': (
            {'Theme': icon_theme},
            (),
        ),
        'KDE': (
            {'widgetStyle': 'Breeze', 'contrast': '4'},
            (),
        ),
    }

    color_set = set(COLOR_SECTIONS)
    blocks = parse_kconfig(baseline_text)
    seen_sections = set()
    output_blocks = []

    for name, lines in blocks:
        if name is None:
            output_blocks.append((None, lines))
            continue
        if name in color_set:
            if name not in seen_sections and name in sections:
                body = [line for line in sections[name] if line.strip()]
                output_blocks.append((name, body))
                seen_sections.add(name)
            continue
        if name in patch_targets:
            updates, removals = patch_targets[name]
            output_blocks.append((name, _patch_section(lines, updates, removals)))
            seen_sections.add(name)
            continue
        output_blocks.append((name, lines))

    for name in COLOR_SECTIONS:
        if name not in seen_sections and name in sections:
            body = [line for line in sections[name] if line.strip()]
            output_blocks.append((name, body))
            seen_sections.add(name)

    for name, (updates, removals) in patch_targets.items():
        if name not in seen_sections:
            output_blocks.append((name, _patch_section([], updates, removals)))
            seen_sections.add(name)

    rendered_lines = []
    for index, (name, lines) in enumerate(output_blocks):
        cleaned = list(lines)
        while cleaned and not cleaned[-1].strip():
            cleaned.pop()
        if name is None:
            if cleaned:
                rendered_lines.extend(cleaned)
                if index + 1 < len(output_blocks):
                    rendered_lines.append('')
            continue
        if rendered_lines and rendered_lines[-1] != '':
            rendered_lines.append('')
        rendered_lines.append(f'[{name}]')
        rendered_lines.extend(cleaned)
    return '\n'.join(rendered_lines).rstrip('\n') + '\n', icon_theme


def _manager_available():
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    return live_home() and (runtime / 'systemd/private').is_socket()


def _run(*args, timeout=10):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=timeout).stdout


def _niri_active():
    if not (_manager_available() and shutil.which('systemctl')):
        return False
    res = subprocess.run(
        ['systemctl', '--user', 'is-active', 'niri.service'],
        capture_output=True,
        text=True,
        timeout=5,
    )
    return res.returncode == 0 and res.stdout.strip() == 'active'


def _snapshot_env():
    if not (_manager_available() and shutil.which('systemctl')):
        return {}
    try:
        lines = _run('systemctl', '--user', 'show-environment').splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    previous = {}
    for line in lines:
        try:
            item = shlex.split(line)[0]
        except (ValueError, IndexError):
            continue
        key, sep, value = item.partition('=')
        if sep and key in MANAGED_ENV:
            # Avoid snapshotting our own Niri values as the Plasma baseline.
            if value != MANAGED_ENV[key]:
                previous[key] = value
    return previous


def _publish_env():
    if not (_manager_available() and shutil.which('dbus-update-activation-environment')):
        return
    pairs = [f'{key}={value}' for key, value in MANAGED_ENV.items()]
    with suppress(OSError, subprocess.SubprocessError):
        _run('dbus-update-activation-environment', '--systemd', *pairs)


def _restore_env(previous):
    if not _manager_available():
        return
    dbus_pairs = []
    unset_keys = []
    for key in MANAGED_ENV:
        if key in previous:
            dbus_pairs.append(f'{key}={previous[key]}')
        else:
            dbus_pairs.append(f'{key}={NEUTRAL_DBUS_ENV[key]}')
            unset_keys.append(key)
    if dbus_pairs and shutil.which('dbus-update-activation-environment'):
        with suppress(OSError, subprocess.SubprocessError):
            _run('dbus-update-activation-environment', '--systemd', *dbus_pairs)
    if unset_keys and shutil.which('systemctl'):
        with suppress(OSError, subprocess.SubprocessError):
            _run('systemctl', '--user', 'unset-environment', *unset_keys)


def notify_kde(style_changed=False):
    """Broadcast KGlobalSettings change signals so live Qt/KDE apps reload immediately."""
    if not (live_home() and shutil.which('dbus-send')):
        return
    # KGlobalSettings::ChangeType: 0 = PaletteChanged, 2 = StyleChanged, 4 = IconChanged.
    codes = [0, 4]
    if style_changed:
        codes.append(2)
    for code in codes:
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [
                    'dbus-send',
                    '--session',
                    '--type=signal',
                    '/KGlobalSettings',
                    'org.kde.KGlobalSettings.notifyChange',
                    f'int32:{code}',
                    'int32:0',
                ],
                check=False,
                capture_output=True,
                timeout=3,
            )


@contextmanager
def _session_locked(create=False):
    if ROOT.resolve() != ROOT:
        raise ValueError(f'Unsafe qt state directory: {ROOT}')
    if create:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(SESSION_LOCK, os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create else 0), 0o600)
    except FileNotFoundError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield True
    finally:
        os.close(fd)


def _read_session():
    if SESSION_STATE.is_symlink() or not SESSION_STATE.is_file():
        return {}
    try:
        data = json.loads(SESSION_STATE.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _apply_locked(session, style_changed=False):
    if not session.get('active'):
        return False
    if not (RENDERED.resolve() == RENDERED and RENDERED.is_file()):
        return False
    baseline_exists = bool(session.get('baseline_exists'))
    if baseline_exists:
        if not (BASELINE.resolve() == BASELINE and BASELINE.is_file()):
            raise ValueError('Refusing to overwrite kdeglobals without intact Plasma baseline')
        baseline_text = BASELINE.read_text(encoding='utf-8')
        mode = int(session.get('baseline_mode', 0o600))
    else:
        baseline_text = ''
        mode = 0o600

    merged_text, icon_theme = merge_kdeglobals(baseline_text, RENDERED.read_text(encoding='utf-8'))
    merged_bytes = merged_text.encode('utf-8')
    digest = hashlib.sha256(merged_bytes).hexdigest()
    changed = (not KDEGLOBALS.is_file()) or (hashlib.sha256(KDEGLOBALS.read_bytes()).hexdigest() != digest)
    if changed:
        _atomic_write(KDEGLOBALS, merged_bytes, mode=mode)
    session['last_applied_sha256'] = digest
    session['icon_theme'] = icon_theme
    _atomic_write(SESSION_STATE, json.dumps(session, sort_keys=True).encode('utf-8'), mode=0o600)
    if changed or style_changed:
        notify_kde(style_changed=style_changed)
    return True


def activate():
    if not live_home():
        return
    with _session_locked(create=True):
        session = _read_session()
        first_activation = not session.get('active')
        if first_activation:
            if KDEGLOBALS.is_symlink():
                raise ValueError(f'Refusing to snapshot symlinked kdeglobals: {KDEGLOBALS}')
            baseline_exists = KDEGLOBALS.is_file()
            if baseline_exists:
                raw = KDEGLOBALS.read_bytes()
                mode = stat.S_IMODE(KDEGLOBALS.stat().st_mode)
                _atomic_write(BASELINE, raw, mode=0o600)
            else:
                mode = 0o600
                BASELINE.unlink(missing_ok=True)
            session = {
                'active': True,
                'baseline_exists': baseline_exists,
                'baseline_mode': mode,
                'previous_env': _snapshot_env(),
            }
            _atomic_write(SESSION_STATE, json.dumps(session, sort_keys=True).encode('utf-8'), mode=0o600)
        _publish_env()
        _apply_locked(session, style_changed=first_activation)


def apply_live():
    if not live_home():
        return
    with _session_locked(create=False) as acquired:
        if not acquired:
            return
        session = _read_session()
        if session.get('active'):
            _apply_locked(session, style_changed=False)


def deactivate():
    if not live_home():
        return
    with _session_locked(create=False) as acquired:
        if not acquired:
            return
        session = _read_session()
        if not session.get('active'):
            return
        baseline_exists = bool(session.get('baseline_exists'))
        if baseline_exists:
            if BASELINE.resolve() == BASELINE and BASELINE.is_file():
                mode = int(session.get('baseline_mode', 0o600))
                _atomic_write(KDEGLOBALS, BASELINE.read_bytes(), mode=mode)
                BASELINE.unlink(missing_ok=True)
        else:
            last_sha = session.get('last_applied_sha256')
            if KDEGLOBALS.is_file() and not KDEGLOBALS.is_symlink():
                current_sha = hashlib.sha256(KDEGLOBALS.read_bytes()).hexdigest()
                if last_sha is None or current_sha == last_sha:
                    KDEGLOBALS.unlink(missing_ok=True)
        _restore_env(session.get('previous_env', {}))
        SESSION_STATE.unlink(missing_ok=True)
        notify_kde(style_changed=True)


def recover():
    """Restore Plasma kdeglobals if an earlier Niri session exited uncleanly."""
    if not live_home():
        return
    if _niri_active():
        return
    deactivate()


if __name__ == '__main__':
    action = sys.argv[1] if len(sys.argv) == 2 else None
    handlers = {
        'activate': activate,
        'apply': apply_live,
        'deactivate': deactivate,
        'recover': recover,
    }
    if action not in handlers:
        raise SystemExit('Usage: session-qt.py {activate|apply|deactivate|recover}')
    handlers[action]()
