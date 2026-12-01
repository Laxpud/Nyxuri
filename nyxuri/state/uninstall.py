"""Disable recorded plugins before removing user-selected Nyxuri data."""

import sys
import tempfile
from pathlib import Path

from nyxuri.state import store
from nyxuri.state.backup import (
    backup_configs, checked_path, get_all_backups, rollback_configs, validate_snapshot,
)
from nyxuri.system import ask
from nyxuri.system.ask import CheckboxEntry, CheckboxList, drain as drain_stdin, prompt_confirm
from nyxuri.system.env import (
    CLI_CMD, PROJECT_NAME, STORAGE_NAME, clear_nyxuri_cli_symlink_marker, copy_path,
    get_env, is_nyxuri_cli_symlink, log_msg, remove_path,
)
from nyxuri.system.i18n import msg
from nyxuri.system.platform import current_platform


def _rm_report(path: Path) -> bool:
    """Remove a path and print a result line ([✓] removed / [!] skipped)."""
    checked_path(path)
    if path.is_symlink() or path.exists():
        remove_path(path)
        if path.exists() or path.is_symlink():
            print(msg("uninstall_failed", str(path)))
            return False
        print(msg("uninstall_removed", str(path)))
    else:
        print(msg("uninstall_skipped", str(path)))
    return True


def _clean(path: Path, survivors: set[Path]) -> bool:
    """A bulk cleanup may remove an ancestor, but never a surviving living area."""
    checked_path(path)
    if any(path.is_relative_to(root) for root in survivors):
        print(msg("uninstall_skip_unmanaged", str(path)))
        return True
    if any(root.is_relative_to(path) for root in survivors) and path.is_dir() and not path.is_symlink():
        for child in path.iterdir():
            if not _clean(child, survivors):
                return False
        if any(path.iterdir()):
            return True
    return _rm_report(path)


def _uninstall_nyxuri(mode: str = "") -> bool:
    """Complete both recovery copies before the first hook can change anything."""
    from nyxuri.deploy import catalog, engine

    env = get_env()
    # --- Legacy mode aliases ---
    if mode in ("1", "safe", "--safe", "standard"):
        mode = ""  # interactive checkbox (or all+archive when non-TTY)
    elif mode in ("2", "--restore", "restore"):
        # Restore folded into `nyxuri rollback`; kept as a legacy alias.
        backups = get_all_backups()
        if not backups:
            print(msg("no_backups_found"))
            return False
        print(msg("log_restoring_origin_config", backups[0].name))
        restored = rollback_configs(str(backups[0]))
        if restored:
            print(msg("restore_origin_done"))
        return restored
    elif mode in ("3", "--purge", "purge", "--all", "all"):
        mode = "all"

    checked_path(env.state_dir, directory=True)
    records = store.all_plugins()
    managed = {uid for uid, record in records.items()
               if record.get("state") == "enabled" or record.get("files")}

    # --- Build checkbox entries (defaults = standard scope) ---
    entries = [
        CheckboxEntry(key="__sep_user__", label=msg("uninstall_group_user"), is_separator=True),
        CheckboxEntry(key="nyx_dir", label=msg("uninstall_item_nyx_dir"), checked=False),
        CheckboxEntry(key="archives", label=msg("uninstall_item_archives"), checked=False),
        CheckboxEntry(key="__sep_self__", label=msg("uninstall_group_self"), is_separator=True),
        CheckboxEntry(key="cli", label=msg("uninstall_item_cli"), checked=True),
        CheckboxEntry(key="state", label=msg("uninstall_item_state"), checked=False),
        CheckboxEntry(key="cache", label=msg("uninstall_item_cache"), checked=False),
    ]
    plugin_entries = [
        CheckboxEntry(key=f"plugin:{uid}", label=msg("uninstall_item_plugin", uid), checked=True)
        for uid in sorted(managed)
    ]
    if plugin_entries:
        entries.append(CheckboxEntry(key="__sep_mod__", label=msg("uninstall_group_plugins"), is_separator=True))
        entries.extend(plugin_entries)

    all_keys = [e.key for e in entries if not e.is_separator]
    default_keys = [e.key for e in entries if not e.is_separator and e.checked]

    # A pipe uses standard defaults, not the destructive purge scope.
    if mode == "all":
        selected = set(all_keys)
        if sys.stdin.isatty():
            print(msg("purge_warning"))
            if not prompt_confirm("purge_prompt", "n", destructive=True):
                print(msg("purge_cancelled"))
                return False
            print(msg("purge_start"))
    elif not sys.stdin.isatty():
        # Non-interactive (pipe) → the same standard defaults as the checklist.
        selected = set(default_keys)
    else:
        # Interactive checkbox.
        chk = CheckboxList("uninstall_title", entries, hint_key="uninstall_hint")
        chosen = chk.run()
        if chosen is None:
            print(msg("log_uninstall_cancelled"))
            return False
        selected = set(chosen)

    # Purge only historical archives, never the recovery copy made by this run.
    existing_archives = sorted(
        set(env.config_dir.glob(f"{PROJECT_NAME}_archive_*"))
        | set(env.config_dir.glob(f"{STORAGE_NAME}_archive_*"))
        | set(env.config_dir.glob("NyxNiri_archive_*"))
        | set(env.config_dir.glob("nyxniri_archive_*"))
    )

    # Drain the confirming Enter's residue + any held-repeat burst before any
    # module uninstaller runs — greeter's sudo reads /dev/tty directly (bypassing
    # read_key), so stale \r would feed its password prompt as bad input.
    drain_stdin()

    if not selected:
        return False
    selected_plugins = {uid for uid in managed if f"plugin:{uid}" in selected}
    if selected & {"state", "nyx_dir"} and selected_plugins != managed:
        print(msg("uninstall_failed", "cannot remove state while keeping enabled plugins"))
        return False
    safety = backup_configs(note="pre-uninstall safety snapshot", interactive=False)
    if safety is None:
        print(msg("uninstall_failed", "safety snapshot"))
        return False
    original = validate_snapshot(safety)
    recovery_base = checked_path(env.state_dir / "uninstall-backups", directory=True)
    recovery_base.mkdir(mode=0o700, parents=True, exist_ok=True)
    recovery = recovery_base / safety.name
    with tempfile.TemporaryDirectory(prefix=".uninstall.", dir=recovery_base) as tmp:
        staged = Path(tmp) / "copy"
        copy_path(safety, staged)
        if validate_snapshot(staged) != original or recovery.exists() or recovery.is_symlink():
            raise ValueError(f"Could not verify protected backup: {recovery}")
        staged.rename(recovery)
    print(msg("uninstall_archived", str(recovery)))
    manifests = [catalog.load_plugin(uid) for uid in sorted(selected_plugins)]
    if any(m.requires_root or m.system_paths for m in manifests) and not ask.ensure_sudo():
        print(msg("err_sudo_aborted"))
        return False
    completed = set()
    for uid in sorted(selected_plugins):
        if uid in completed:
            continue
        try:
            steps = engine.plugin_off(uid, cascade=selected_plugins == managed)
        except Exception as exc:
            log_msg("ERROR", f"Cannot disable {uid}: {exc}")
            print(msg("uninstall_failed", uid))
            return False
        if not steps or not any(step.plugin == uid for step in steps) or not all(step.ok and "hook-failed:" not in step.detail for step in steps):
            print(msg("uninstall_failed", uid))
            return False
        completed.update(step.plugin for step in steps)
        print(msg("uninstall_module_done", uid))

    # A shared living area can sit *inside* nyx_dir. The plugin off step has
    # already withdrawn its own leaves; removing its parent would eat survivors.
    living = {env.home / entry["target"] for key, entry in original[1].items()
              if key.startswith("living/")}
    survivors = {p for p in living if p.exists() or p.is_symlink()} | {recovery_base}
    if "nyx_dir" in selected:
        for backup in get_all_backups():
            if not backup.is_relative_to(recovery_base) and not _rm_report(backup):
                return False
        if not _clean(env.nyx_dir, survivors):
            return False
        # Clean historical namespaces as well (zero residue)
        for legacy_name in ("NyxNiri", "nyxniri"):
            legacy_config = env.config_dir / legacy_name
            if legacy_config.exists() and legacy_config != env.nyx_dir:
                if not _clean(legacy_config, survivors):
                    return False

    # Historical config archives are separate from protected recovery copies.
    if "archives" in selected:
        for p in existing_archives:
            if not _clean(p, survivors):
                return False

    # The launcher may share its name with an unrelated executable.
    if "cli" in selected:
        target_bin = checked_path(env.home / ".local/bin" / CLI_CMD)
        if is_nyxuri_cli_symlink(target_bin):
            target_bin.unlink(missing_ok=True)
            clear_nyxuri_cli_symlink_marker()
            print(msg("uninstall_removed", str(target_bin)))
        else:
            print(msg("uninstall_skipped", str(target_bin)))
        # Also clean legacy nyxniri symlink if present
        legacy_bin = env.home / ".local/bin" / "nyxniri"
        if legacy_bin.is_symlink() and (is_nyxuri_cli_symlink(legacy_bin)):
            legacy_bin.unlink(missing_ok=True)
        shell_bin = env.home / ".local/bin" / "nyxuri-shell"
        if shell_bin.is_symlink():
            try:
                resolved = str(shell_bin.resolve(strict=False))
            except (OSError, ValueError):
                resolved = ""
            if resolved.endswith("/shell/nyxuri-shell") or resolved.endswith("/shell/bin/nyxuri-shell"):
                shell_bin.unlink(missing_ok=True)
                print(msg("uninstall_removed", str(shell_bin)))

    # Hooks have finished reading their state; all protected copies survive.
    if "state" in selected:
        for child in env.state_dir.iterdir():
            if child.name != "uninstall-backups":
                if not _rm_report(child):
                    return False
        for legacy_name in ("NyxNiri", "nyxniri"):
            legacy_state = env.home / ".local" / "state" / legacy_name
            if legacy_state.exists() and legacy_state != env.state_dir:
                if not _clean(legacy_state, survivors):
                    return False

    # Cache and previous storage names are deleted only on explicit selection.
    if "cache" in selected:
        if not _clean(env.cache_dir, survivors):
            return False
        for legacy_name in ("NyxNiri", "nyxniri"):
            legacy_cache = env.home / ".cache" / legacy_name
            if legacy_cache.exists() and legacy_cache != env.cache_dir:
                if not _clean(legacy_cache, survivors):
                    return False

    if env.run_mode == "system":
        print(msg("uninstall_system_hint" if current_platform() == "arch" else "uninstall_system_package_generic"))

    print(msg("uninstall_done"))
    log_msg("INFO", f"Uninstall completed (selected: {sorted(selected)})")
    return True


def uninstall_nyxuri(mode: str = "") -> bool:
    """Leave recovery material intact and report incomplete removal to callers."""
    try:
        return _uninstall_nyxuri(mode)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        log_msg("ERROR", f"Uninstall incomplete: {exc}")
        print(msg("uninstall_failed", str(exc)), file=sys.stderr)
        return False
