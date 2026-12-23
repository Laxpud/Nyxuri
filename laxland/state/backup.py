"""Versioned snapshots of plugin state and living files; legacy snapshots stay readable."""

import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

from laxland.state import store
from laxland.system.env import Colors, copy_path, get_env, is_safe_leaf_name, log_msg
from laxland.system.i18n import msg
from laxland.system.ask import CheckboxEntry, CheckboxList, Menu, MenuItem, prompt_confirm
from laxland.system.width import truncate_display


_MANAGED_SNAPSHOT_RE = re.compile(
    r"^(?:(?:snapshot|pre_rollback)_\d{8}_\d{6}(?:_\d+){0,2}|dotfiles_backup_.+)$"
)


def get_backup_base_dir() -> Path:
    """Resolve standard backup base directory ~/.config/laxland/backups."""
    return get_env().nyx_dir / "backups"


MAX_SNAPSHOTS = 30


SNAPSHOT_VERSION = 3
# File-only snapshots used these default config directories before their
# manifests became shared targets. Never redirect old Fcitx data into fcitx5.
_OLD_CONFIG_DIRS = ("fcitx5-rime", "xdg-desktop-portal")


def checked_path(path: Path, *, directory: bool = False) -> Path:
    """Only the leaf may be a link: no snapshot operation may traverse one."""
    home = get_env().home
    if (not path.is_relative_to(home) or path == home or '..' in path.parts
            or any(parent.is_symlink() for parent in path.parents)
            or (directory and path.is_symlink())):
        raise ValueError(f"Unsafe recovery path: {path}")
    return path


def _file_hash(path: Path) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _fingerprint(path: Path) -> str:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return 'link:' + os.readlink(path)
    if stat.S_ISDIR(mode):
        return 'dir'
    if stat.S_ISREG(mode):
        return f'file:{stat.S_IMODE(mode):o}:' + _file_hash(path)
    raise ValueError(f"Unsupported snapshot file type: {path}")


def _inventory(root: Path) -> dict[str, str]:
    """List actual leaves, not link referents. An empty inventory means absent."""
    checked_path(root)
    result = {}

    def visit(path, rel):
        try:
            result[rel] = _fingerprint(path)
        except FileNotFoundError:
            if rel == '.':
                return
            raise
        if result[rel] == 'dir':
            for child in sorted(path.iterdir()):
                visit(child, child.relative_to(root).as_posix())

    visit(root, '.')
    return result


def _valid_id(uid: str) -> None:
    if not is_safe_leaf_name(uid) or '\\' in uid:
        raise ValueError(f"Unsafe plugin id: {uid}")


def _living(manifest) -> Path:
    from laxland.deploy.manifest import living_path
    from laxland.system.env import get_pics_dir, get_xdg_user_dir

    env = get_env()
    try:
        target = living_path(manifest, env.config_dir)
    except ValueError:
        # Deployment refuses an escaping link; insurance must save the link itself.
        raw = manifest.target or (f'laxland/plugins/{manifest.id}' if manifest.origin == 'third-party' else manifest.id)
        if raw.startswith('xdg:'):
            kind, _, rest = raw[4:].partition('/')
            base = get_pics_dir() if kind == 'PICTURES' else get_xdg_user_dir(kind)
        elif raw.startswith('~/'):
            base, rest = env.home, raw[2:]
        elif raw.startswith(('~', '/')):
            raise
        else:
            base, rest = env.config_dir, raw
        if not all(is_safe_leaf_name(part) for part in rest.split('/')):
            raise
        target = base / rest
        if not target.is_symlink():
            raise
    checked_path(target)
    for private in (env.config_dir, env.state_dir, env.repo_dir, get_backup_base_dir(), env.forms_dir, env.hooks_dir):
        if private == target or private.is_relative_to(target) or (
            private != env.config_dir and target.is_relative_to(private)
        ):
            raise ValueError(f"Living path overlaps protected data: {target}")
    return target


def _layout(state: dict) -> tuple[dict[str, Path], set[str], dict[str, list[str]]]:
    from laxland.deploy import catalog

    env = get_env()
    paths = {'vault': env.state_dir / 'vault', 'forms': env.forms_dir, 'hooks': env.hooks_dir}
    singles, preserves = set(), {}
    records = state.get('plugins', {})
    for uid in sorted(set(catalog.plugin_ids()) | set(records)):
        _valid_id(uid)
        try:
            manifest = catalog.load_plugin(uid)
        except (KeyError, ValueError):
            if records.get(uid, {}).get('state') == 'enabled' or records.get(uid, {}).get('files'):
                raise ValueError(f"Cannot locate managed plugin: {uid}")
            continue
        if manifest.is_runtime or manifest.is_hook_only or not (manifest.is_deployable or uid in records):
            continue
        key = f'living/{uid}'
        paths[key] = _living(manifest)
        if not manifest.merge:
            preserves[key] = [*manifest.preserve, *(slot['target'] for slot in manifest.forms.values()
                                                      if isinstance(slot.get('target'), str))]
            if manifest.target:
                singles.add(key)
    for uid in _OLD_CONFIG_DIRS:
        old = env.config_dir / uid
        if old not in paths.values():
            paths[f'legacy/{uid}'] = old
    return paths, singles, preserves


def _state(data: dict) -> dict:
    store.validate_state(data)
    for uid, rec in data.get('plugins', {}).items():
        _valid_id(uid)
        if set(rec) != {'state', 'form', 'files', 'vault', 'updated'}:
            raise ValueError(f"Incomplete snapshot record: {uid}")
        if not isinstance(rec['updated'], str) or not rec['updated']:
            raise ValueError(f"Missing update time: {uid}")
        if rec['vault'] not in (None, str(get_env().state_dir / 'vault' / uid)):
            raise ValueError(f"Unexpected vault path: {uid}")
        for rel in rec['files']:
            if Path(rel).as_posix() != rel or '\\' in rel:
                raise ValueError(f"Invalid recorded path: {uid}/{rel}")
    for uid, origin in data.get('sources', {}).items():
        _valid_id(uid)
        if not isinstance(origin, dict) or any(field in origin and not isinstance(origin[field], str)
                                               for field in ('url', 'ref', 'commit', 'added')):
            raise ValueError(f"Invalid plugin source: {uid}")
    return data


def _read_json(path: Path):
    checked_path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or unsafe snapshot metadata: {path}")
    return json.loads(path.read_text(encoding='utf-8'))


def validate_snapshot(root: Path) -> tuple[dict, dict]:
    """Verify state, target bindings and every payload before authorizing changes."""
    checked_path(root, directory=True)
    meta = _read_json(root / 'snapshot.json')
    if not isinstance(meta, dict) or meta.get('version') != SNAPSHOT_VERSION:
        raise ValueError('Unsupported snapshot version')
    state = _state(_read_json(root / 'state.json'))
    if _file_hash(root / 'state.json') != meta['state_sha256']:
        raise ValueError('Snapshot state checksum mismatch')
    paths, _, _ = _layout(state)
    entries = meta['paths']
    if not isinstance(entries, dict) or not {'vault', 'forms', 'hooks'} <= entries.keys():
        raise ValueError('Incomplete snapshot paths')
    required = {f'living/{uid}' for uid in state.get('plugins', {})} & paths.keys()
    if not required <= entries.keys():
        raise ValueError('Missing managed living path')
    for key, entry in entries.items():
        if key not in paths or paths[key] != get_env().home / entry['target']:
            raise ValueError(f"Snapshot target changed or unknown: {key}")
        if _inventory(root / key) != entry['nodes']:
            raise ValueError(f"Snapshot payload mismatch: {key}")
        overlay = entry.get('legacy_overlay', {})
        if not isinstance(overlay, dict):
            raise ValueError('Invalid legacy insurance metadata')
        for rel, identity in overlay.items():
            if (not isinstance(identity, str) or not (identity == 'dir' or identity.startswith('link:')
                    or re.fullmatch(r'file:[0-7]{1,4}:[0-9a-f]{64}', identity)) or not rel
                    or Path(rel).is_absolute() or '..' in Path(rel).parts or Path(rel).as_posix() != rel):
                raise ValueError('Unsafe legacy insurance entry')
    return state, entries


def _sort_key(path: Path):
    stamp = re.search(r'\d{8}_\d{6}(?:_\d+)*', path.name)
    return stamp.group() if stamp else '', path.name


def _prune_old_snapshots(base_dir: Path, protected_snapshot: Optional[Path] = None,
                         published: Optional[Path] = None) -> None:
    if not checked_path(base_dir, directory=True).is_dir():
        return
    snapshots = sorted((p for p in base_dir.iterdir() if not p.is_symlink() and p.is_dir()
                        and _MANAGED_SNAPSHOT_RE.fullmatch(p.name)), key=_sort_key)
    candidates = [p for p in snapshots if p not in (protected_snapshot, published)]
    for old in candidates[:max(0, len(snapshots) - MAX_SNAPSHOTS)]:
        shutil.rmtree(old)


def backup_configs(note: str = '', interactive: bool = True,
                   protected_snapshot: Optional[Path] = None, *, legacy_entries: Optional[dict] = None) -> Optional[Path]:
    """Publish only a complete, rereadable snapshot; callers can fail closed on None."""
    try:
        checked_path(store.store_path().parent, directory=True)
        if store.store_path().is_symlink():
            raise ValueError('Unsafe state.json symlink')
        state = _state(store.read_state())
        paths, _, _ = _layout(state)
        base = checked_path(get_backup_base_dir(), directory=True)
        base.mkdir(parents=True, exist_ok=True)
        if interactive:
            print(msg('backing_up'))
        with tempfile.TemporaryDirectory(prefix='.snapshot.', dir=base) as stage:
            root = Path(stage)
            records = state.get('plugins', {})
            entries = {}
            overlays = {entry['target']: entry['nodes'] for entry in (legacy_entries or {}).values()}
            for key, dest in paths.items():
                target = str(dest.relative_to(get_env().home))
                if key.startswith('legacy/') and target not in overlays:
                    continue
                nodes = _inventory(dest)
                if not nodes and key.startswith('living/') and key[7:] not in records and target not in overlays:
                    continue
                if nodes:
                    (root / key).parent.mkdir(parents=True, exist_ok=True)
                    copy_path(dest, root / key)
                    if interactive and dest.is_relative_to(get_env().config_dir):
                        print(msg("log_backup_item", dest.relative_to(get_env().config_dir)))
                entries[key] = {'target': target, 'nodes': nodes}
                if target in overlays:
                    # File-only restores have no plugin records. Remember exactly
                    # which bytes they will overlay, so their insurance is usable.
                    entries[key]['legacy_overlay'] = overlays[target]
            state_file = root / 'state.json'
            state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            meta = {'version': SNAPSHOT_VERSION, 'state_sha256': _file_hash(state_file), 'paths': entries}
            (root / 'snapshot.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            if note.strip():
                (root / 'note.txt').write_text(note.strip(), encoding='utf-8')
            validate_snapshot(root)
            if store.read_state() != state:
                raise ValueError('Plugin state changed during backup; retry the snapshot')
            prefix = 'pre_rollback' if protected_snapshot is not None else 'snapshot'
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            result = base / f'{prefix}_{stamp}'
            root.rename(result)
        _prune_old_snapshots(base, protected_snapshot, result)
        if interactive:
            print(msg('backup_done', str(result)))
        return result
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        log_msg('ERROR', f'Snapshot failed: {exc}')
        print(f'Snapshot failed: {exc}', file=sys.stderr)
        return None


def get_all_backups() -> List[Path]:
    """Include pre-purge insurance and old file-only directories in normal rollback."""
    env = get_env()
    backups = []
    for base in (get_backup_base_dir(), env.state_dir / 'uninstall-backups', env.config_dir,
                 env.config_dir / 'NyxNiri/backups', env.config_dir / 'nyxniri/backups'):
        if base.is_symlink() or any(p.is_symlink() for p in base.parents) or not base.is_dir():
            continue
        backups.extend(p for p in base.iterdir() if not p.is_symlink() and p.is_dir()
                       and _MANAGED_SNAPSHOT_RE.fullmatch(p.name))
    return sorted(backups, key=_sort_key)


def _legacy_entries(root: Path) -> dict:
    from laxland.deploy import catalog
    from laxland.deploy.deploy import discover_config_items

    result = {}
    for uid in sorted(set(discover_config_items()) | set(_OLD_CONFIG_DIRS)):
        _valid_id(uid)
        nodes = _inventory(root / uid)
        if nodes:
            dest = (checked_path(get_env().config_dir / uid) if uid in _OLD_CONFIG_DIRS
                    else _living(catalog.load_plugin(uid)))
            result[uid] = {'target': str(dest.relative_to(get_env().home)), 'nodes': nodes}
    if not result:
        raise ValueError(msg('rollback_no_items'))
    return result


def _restore(root: Path, saved: Optional[dict], entries: dict, keep_custom: bool) -> None:
    from laxland.deploy.atomic import atomic_replace_item

    env = get_env()
    fresh_state = not store.store_path().exists()
    current = _state(store.read_state())
    paths, singles, preserves = _layout(current)
    before = (saved or {}).get('plugins', {})
    after = current.get('plugins', {})
    writes, dirs, drops, prune = {}, set(), set(), set()

    for key, entry in entries.items():
        dest = checked_path(env.home / entry['target'])
        uid = key.removeprefix('living/')
        is_living = key.startswith(('living/', 'legacy/'))
        managed = before.get(uid, {}).get('files', {}).keys() | after.get(uid, {}).get('files', {}).keys()
        enrolled = uid in before or uid in after
        overlay = entry.get('legacy_overlay', {})
        for rel, kind in entry['nodes'].items():
            path = checked_path(dest / rel)
            name = dest.name if key in singles and rel == '.' else rel
            if keep_custom and '__custom__' in name and os.path.lexists(path):
                continue
            if kind == 'dir':
                dirs.add(path)
                continue
            if saved is not None and is_living and name not in managed and os.path.lexists(path):
                # Capturing the whole directory for insurance does not adopt a
                # foreign sibling. Only the explicit custom contract is restored.
                custom = key in preserves and enrolled and ('__custom__' in name or any(
                    name == prefix or name.startswith(prefix + '/') for prefix in preserves[key]))
                if not custom and not (rel in overlay and _fingerprint(path) == overlay[rel]):
                    continue
            writes[path] = root / key / rel
        for rel in overlay.keys() - entry['nodes'].keys():
            path = checked_path(dest / rel)
            if os.path.lexists(path) and _fingerprint(path) == overlay[rel]:
                (prune if overlay[rel] == 'dir' else drops).add(path)

    if saved is not None:
        # Only recorded leaves authorize withdrawal. A new sibling in the same
        # directory is not part of a rollback, even when its parent was absent.
        for uid in after.keys() | before.keys():
            key = f'living/{uid}'
            if key not in paths:
                continue
            dest = paths[key]
            nodes = entries.get(key, {}).get('nodes', {})
            current_files = after.get(uid, {}).get('files', {})
            old_files = before.get(uid, {}).get('files', {})
            for name in current_files.keys() | old_files.keys():
                if key in singles and name != dest.name:
                    raise ValueError(f'Invalid single-file baseline: {uid}/{name}')
                rel = '.' if key in singles else name
                if rel not in nodes and not (keep_custom and '__custom__' in name):
                    path = checked_path(dest / rel)
                    # A later deployment may have laid this leaf, but a subsequent
                    # personal edit is not disposable merely because it has a baseline.
                    if name not in old_files and os.path.lexists(path):
                        identity = ('link:' + os.readlink(path) if path.is_symlink() else
                                    _file_hash(path) if path.is_file() else None)
                        if identity != current_files[name]:
                            continue
                    drops.add(path)
                    prune.update(p for p in path.parents if p.is_relative_to(dest))
            if not nodes:
                prune.add(dest)
        # An off since the snapshot may have moved files into the vault. Remove
        # those stale copies only in the restored plugins' private archives.
        vault = paths['vault']
        old_nodes = entries['vault']['nodes']
        for rel, kind in _inventory(vault).items():
            if rel not in old_nodes and rel.split('/')[0] in before:
                (prune if kind == 'dir' else drops).add(vault / rel)

    # Refuse file/directory conflicts before the first change; never clear a
    # directory to make room for a file, even when a baseline names that file.
    for path in writes.keys() | dirs | drops:
        if (path in writes and path in dirs) or any(parent in writes for parent in path.parents):
            raise ValueError(f'Conflicting snapshot paths: {path}')
    for path in dirs:
        if os.path.lexists(path) and (path.is_symlink() or not path.is_dir()):
            raise ValueError(f'Not a real directory: {path}')
    for path in writes.keys() | drops:
        if not path.is_symlink() and path.is_dir():
            raise ValueError(f'Directory at snapshot leaf: {path}')
        if any(p.exists() and not p.is_dir() for p in path.parents):
            raise ValueError(f'Non-directory ancestor: {path}')
    for path in sorted(drops - writes.keys()):
        path.unlink(missing_ok=True)
    for path in sorted(dirs):
        path.mkdir(parents=True, exist_ok=True)
    for path, src in sorted(writes.items()):
        if not atomic_replace_item(src, path, preserve_custom=False):
            raise OSError(f'Could not restore {path}')
    for path in sorted(prune - dirs, key=lambda p: -len(p.parts)):
        checked_path(path)
        if not path.is_symlink() and path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    if saved is not None:
        # Keep unrelated globals, source revisions and other plugins' slot choices.
        records = dict(after)
        for uid in after.keys() - before.keys():
            records[uid] = {**after[uid], 'state': 'disabled', 'files': {}}
        slots = dict(current.get('forms', {}))
        for uid in before:
            slots.pop(uid, None)
        slots.update({uid: choices for uid, choices in saved.get('forms', {}).items()
                      if uid in before or uid not in slots})
        sources = {uid: origin for uid, origin in saved.get('sources', {}).items()
                   if fresh_state or (uid in before and uid not in current.get('sources', {}))}
        # A purge removes state.json entirely; there is no newer global state to protect.
        global_fields = {key: value for key, value in saved.items() if fresh_state
                         and key not in ('plugins', 'forms', 'sources', 'replace_keys')}
        store.update_state(replace_keys=('plugins', 'forms'), plugins={**records, **before},
                           forms=slots, sources=sources, **global_fields)
    for entry in entries.values():
        dest = env.home / entry['target']
        if dest.is_relative_to(env.config_dir) and any(path.is_relative_to(dest) for path in writes):
            print(msg("log_restore_item", dest.relative_to(env.config_dir)))


def _resolve_backup_arg(target_arg: str, backups: List[Path]) -> Optional[Path]:
    """Resolve a CLI snapshot argument only against discovered snapshot paths."""
    value = target_arg.strip()
    if not value:
        return None
    if value.isdecimal():
        idx = int(value) - 1
        return backups[idx] if 0 <= idx < len(backups) else None
    try:
        candidate = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for backup in backups:
        try:
            if candidate == backup.resolve(strict=True):
                return backup
        except (OSError, RuntimeError):
            continue
    return None


def _read_snapshot_note(backup: Path) -> str:
    """Read a note for display without allowing terminal control characters."""
    note_file = backup / "note.txt"
    if note_file.is_symlink() or not note_file.is_file():
        return ""
    try:
        raw = note_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())
    return truncate_display(text, 50, suffix="...")


def _snapshot_label(index: int, backup: Path) -> str:
    """Build a compact selectable label with an optional user note."""
    note = _read_snapshot_note(backup)
    suffix = f" - {note}" if note else ""
    return f"[{index}] {backup.name}{suffix}"


def list_backups() -> List[Path]:
    """Display a numbered list of all available snapshots."""
    backups = get_all_backups()
    if not backups:
        print(msg("no_backups_found"))
        return []

    print(msg("available_backups"))
    for idx, b in enumerate(backups, start=1):
        note = _read_snapshot_note(b)
        note_str = f" {Colors.DARK_GRAY}— {note}{Colors.RESET}" if note else ""
        print(f"  {Colors.BOLD_CYAN}[{idx}]{Colors.RESET} {Colors.BOLD_WHITE}{b.name}{Colors.RESET}{note_str}")
        print(f"      {Colors.DARK_GRAY}{b}{Colors.RESET}")
    print()
    return backups


def rollback_configs(target_arg: str = "", keep_custom: bool = False) -> bool:
    """Restore configuration from a selected historical snapshot.

    Default restores exact historical bytes (preserve_custom=False, issue #56).
    Passing keep_custom=True explicitly retains current *__custom__* files.
    """
    backups = list_backups()
    if not backups:
        return False

    chosen_backup = _resolve_backup_arg(target_arg, backups)
    if target_arg.strip() and chosen_backup is None:
        print(msg("rollback_invalid_num"))
        return False

    if chosen_backup is None:
        if not sys.stdin.isatty():
            print(msg("rollback_invalid_num"))
            return False
        items = [
            MenuItem(label=_snapshot_label(idx, b))
            for idx, b in enumerate(backups, start=1)
        ]
        items.append(MenuItem(label=msg("tui_choice_cancel"), style="subtle"))
        choice = Menu("rollback_select_title", items, hint_key="rollback_select_hint", compact=True).run()
        if choice == len(items) - 1:
            print(msg("delete_cancelled"))
            return False
        chosen_backup = backups[choice]

    if not chosen_backup.is_dir() or chosen_backup.is_symlink():
        print(msg("rollback_source_missing", chosen_backup.name), file=sys.stderr)
        log_msg("ERROR", f"Selected rollback snapshot disappeared: {chosen_backup}")
        return False

    insurance = None
    try:
        modern = os.path.lexists(chosen_backup / 'snapshot.json')
        if not modern and (chosen_backup / 'state.json').exists():
            raise ValueError('Missing snapshot manifest')
        def load():
            return validate_snapshot(chosen_backup) if modern else (None, _legacy_entries(chosen_backup))
        selected = load()
        print(msg('rolling_back', chosen_backup.name))
        legacy_targets = {key: entry for key, entry in selected[1].items()
                          if not modern or 'legacy_overlay' in entry}
        insurance = backup_configs(note='pre-rollback safety snapshot', interactive=False,
                                   protected_snapshot=chosen_backup, legacy_entries=legacy_targets)
        if not insurance:
            return False
        print(msg('pre_rollback_backup', str(insurance)))
        if not chosen_backup.is_dir() or chosen_backup.is_symlink():
            print(msg('rollback_source_missing', chosen_backup.name), file=sys.stderr)
            return False
        if selected != load():
            raise ValueError('Snapshot changed during rollback preparation')
        validate_snapshot(insurance)
        if keep_custom:
            print(msg('log_rollback_keep_custom'))
        _restore(chosen_backup, *selected, keep_custom)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        log_msg('ERROR', f'Rollback failed: {exc}; safety snapshot: {insurance}')
        print(f'Rollback failed: {exc}', file=sys.stderr)
        return False
    print(msg('rollback_done', chosen_backup.name))
    return True


def delete_backup(target_arg: str = "") -> bool:
    """Delete one or more configuration snapshots after explicit confirmation."""
    backups = get_all_backups()
    if not backups:
        print(msg("no_backups_found"))
        return False

    selected: List[Path] = []
    if target_arg.strip():
        chosen_backup = _resolve_backup_arg(target_arg, backups)
        if chosen_backup is None:
            print(msg("delete_invalid_num"))
            return False
        selected = [chosen_backup]
    elif sys.stdin.isatty():
        entries = [
            CheckboxEntry(key=str(index), label=_snapshot_label(index, backup))
            for index, backup in enumerate(backups, start=1)
        ]
        chosen_keys = CheckboxList(
            "delete_snapshot_title", entries, hint_key="delete_snapshot_hint"
        ).run()
        if chosen_keys is None:
            print(msg("delete_cancelled"))
            return False
        selected = [backups[int(key) - 1] for key in chosen_keys]
    else:
        print(msg("delete_invalid_num"))
        return False

    if not selected:
        print(msg("delete_none_selected"))
        return False

    if len(selected) == 1:
        print(msg("delete_confirm", selected[0].name))
    else:
        print(msg("delete_confirm_many", len(selected)))
        for backup in selected:
            print(f"    {backup.name}")
    if not prompt_confirm("delete_prompt", "n", destructive=True):
        print(msg("delete_cancelled"))
        return False

    deleted: List[Path] = []
    for backup in selected:
        try:
            shutil.rmtree(backup)
            deleted.append(backup)
        except OSError as exc:
            print(msg("delete_failed", backup.name), file=sys.stderr)
            log_msg("ERROR", f"Failed to delete snapshot {backup}: {exc}")

    if not deleted:
        return False
    remaining = len(backups) - len(deleted)
    if len(deleted) == 1:
        print(msg("delete_done", deleted[0].name, remaining))
    else:
        print(msg("delete_done_many", len(deleted), remaining))
    for backup in deleted:
        log_msg("INFO", f"Deleted snapshot {backup}")
    return len(deleted) == len(selected)
