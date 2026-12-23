"""Manage Clash Verge Rev custom tray PNGs without touching its YAML config."""
from contextlib import suppress
from pathlib import Path
import re
import sys

from icon_files import regular

HOOKS = Path(__file__).resolve().parent
ASSETS = HOOKS / 'clash-verge'
APP_DIR = Path.home() / '.local/share/io.github.clash-verge-rev.clash-verge-rev'
ICONS_DIR = APP_DIR / 'icons'
VERGE_YAML = APP_DIR / 'verge.yaml'
SLOTS = ('common', 'sysproxy', 'tun')
FLAG_RE = re.compile(r'^(common_tray_icon|sysproxy_tray_icon|tun_tray_icon)\s*:\s*([^#\r\n]*)')


def foreign_siblings(slot, dest):
    # Clash Verge Rev matches icons by filename prefix in arbitrary read_dir order,
    # so deploying alongside another file with the same prefix is ambiguous.
    return sorted(
        entry
        for entry in ICONS_DIR.iterdir()
        if entry != dest and entry.name.startswith(slot) and (not entry.is_dir() or entry.is_symlink())
    )


def check_tray_flags():
    """Warn if verge.yaml leaves custom tray icons disabled; never rewrite it."""
    if not regular(VERGE_YAML):
        return
    enabled = set()
    for line in VERGE_YAML.read_text(encoding='utf-8', errors='replace').splitlines():
        match = FLAG_RE.match(line)
        if not match:
            continue
        value = match.group(2).strip().strip('"\'').lower()
        if value == 'true':
            enabled.add(match.group(1))
    missing = [f'{slot}_tray_icon' for slot in SLOTS if f'{slot}_tray_icon' not in enabled]
    if missing:
        print(f'[i] Enable {", ".join(missing)} in {VERGE_YAML} for Clash Verge Rev to use custom tray icons')


def install(state):
    if not APP_DIR.is_dir() or APP_DIR.resolve() != APP_DIR:
        return
    if ICONS_DIR.is_symlink() or (ICONS_DIR.exists() and (not ICONS_DIR.is_dir() or ICONS_DIR.resolve() != ICONS_DIR)):
        print(f'[!] Unsafe Clash Verge icons directory preserved: {ICONS_DIR}', file=sys.stderr)
        return
    existed = ICONS_DIR.exists()
    managed = False
    for slot in SLOTS:
        src = ASSETS / f'{slot}.png'
        dest = ICONS_DIR / f'{slot}.png'
        if not src.is_file():
            continue
        if ICONS_DIR.exists():
            siblings = foreign_siblings(slot, dest)
            if siblings:
                print(f'[!] Preserved foreign Clash Verge tray icon for {slot}: {siblings[0]}', file=sys.stderr)
                continue
        if state.put(dest, src.read_bytes()):
            managed = True
            if not existed:
                state.data['clash_verge_dir_created'] = True
            existed = True
        else:
            print(f'[!] Preserved foreign Clash Verge tray icon: {dest}', file=sys.stderr)
    if managed:
        check_tray_flags()


def remove(state):
    for slot in SLOTS:
        state.withdraw(ICONS_DIR / f'{slot}.png')
    created = state.data.pop('clash_verge_dir_created', False)
    if created and ICONS_DIR.is_dir() and ICONS_DIR.resolve() == ICONS_DIR:
        with suppress(OSError):
            ICONS_DIR.rmdir()
