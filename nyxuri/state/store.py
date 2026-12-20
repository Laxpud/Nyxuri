"""StateStore — single entry point for persistent runtime state (state.json).

Reads and updates ~/.local/state/nyxuri/state.json with atomic flock protection.
Manages enabled plugin records, form slots, active shell choice, and third-party origins.
"""

import fcntl
import hashlib
import json
import os
import tempfile
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nyxuri.system.env import get_env, is_safe_leaf_name

PLUGIN_STATES = ("enabled", "disabled")

PLUGINS_KEY = "plugins"
FORMS_KEY = "forms"
SOURCES_KEY = "sources"
REPOS_KEY = "repos"
OFFICIAL_REPO_REMOVED_KEY = "official_repo_removed"
_FORM_FIELD = "form"


def store_path() -> Path:
    path = get_env().state_dir / "state.json"
    if any(parent.is_symlink() for parent in path.parents):
        raise StateError(f"Refusing symlinked state path: {path}")
    return path


class StateError(RuntimeError):
    """State could not be read or validated; deployment must stop."""


def validate_state(data: dict) -> None:
    """Reject malformed ownership data before any living files are touched."""
    if not isinstance(data, dict):
        raise ValueError("state root must be an object")
    for key in (PLUGINS_KEY, FORMS_KEY, SOURCES_KEY):
        if not isinstance(data.get(key, {}), dict):
            raise ValueError(f"{key} must be an object")
    for uid, record in data.get(PLUGINS_KEY, {}).items():
        if not is_safe_leaf_name(uid) or not isinstance(record, dict) or record.get("state") not in PLUGIN_STATES:
            raise ValueError(f"invalid plugin record: {uid}")
        if not is_safe_leaf_name(record.get("form", "default")):
            raise ValueError(f"invalid recorded form: {uid}")
        files = record.get("files", {})
        if not isinstance(files, dict) or not all(
            Path(rel).parts and all(is_safe_leaf_name(part) for part in Path(rel).parts)
            and isinstance(digest, str) for rel, digest in files.items()
        ):
            raise ValueError(f"invalid recorded paths: {uid}")
    for uid, slots in data.get(FORMS_KEY, {}).items():
        if not is_safe_leaf_name(uid) or not isinstance(slots, dict) or not all(
            is_safe_leaf_name(slot) and is_safe_leaf_name(value) for slot, value in slots.items()
        ):
            raise ValueError(f"invalid form slots: {uid}")


def _read_raw() -> dict[str, Any]:
    path = store_path()
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise OSError("expected a regular state file")
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise StateError(f"Cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw)
        validate_state(data)
    except (ValueError, TypeError) as exc:
        copy = path.with_name(f"{path.name}.corrupt-{hashlib.sha256(raw).hexdigest()}")
        try:
            fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        except FileExistsError:
            pass
        except OSError as error:
            raise StateError(f"Cannot preserve unreadable {path}: {error}") from exc
        raise StateError(f"state.json unreadable ({exc}); preserved at {copy}") from exc
    for key in ("modules", "shell_package", "units"):
        data.pop(key, None)
    data.get(PLUGINS_KEY, {}).pop("shell.keystone", None)
    return data


_held = ContextVar("state_write_lock", default=None)


@contextmanager
def _store_lock(path: Path):
    """Serialize only state reads/modifications, never external hooks or IPC."""
    owner = (os.getpid(), path)
    if _held.get() == owner:
        yield
        return
    fd = os.open(path.with_name(f".{path.name}.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        token = _held.set(owner)
        try:
            yield
        finally:
            _held.reset(token)


def _write_locked(path: Path, data: dict[str, Any]) -> None:
    validate_state(data)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        dir_fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def read_state() -> dict[str, Any]:
    """Read state.json (single truth for runtime state)."""
    return _read_raw()


def update_state(*, replace_keys: tuple[str, ...] = (), **changes: Any) -> dict[str, Any]:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _store_lock(path):
        data = _read_raw()
        for key, value in changes.items():
            if key not in replace_keys and isinstance(value, dict) and isinstance(data.get(key), dict):
                data[key] = {**data[key], **value}
            else:
                data[key] = value
        _write_locked(path, data)
    return data


def saved_lang() -> str:
    """Return persisted UI language ('zh' / 'en'), or '' if unset."""
    val = read_state().get("lang", "")
    return val if val in ("zh", "en") else ""


def set_saved_lang(lang: str) -> None:
    """Persist UI language preference into state.json."""
    update_state(lang="zh" if str(lang).startswith("zh") else "en")


def is_onboarded() -> bool:
    """True if the user completed or skipped OOTB setup, or has any enabled plugin."""
    data = read_state()
    if data.get("onboarded"):
        return True
    plugins = data.get(PLUGINS_KEY)
    if isinstance(plugins, dict):
        return any(
            isinstance(rec, dict) and rec.get("state") == "enabled"
            for rec in plugins.values()
        )
    return False


def mark_onboarded() -> None:
    """Record that OOTB onboarding was completed or skipped."""
    update_state(onboarded=True)


# --- Shell Selection ---


def active_shell(default: str = "noctalia") -> str:
    value = read_state().get("active_shell", default)
    if not isinstance(value, str):
        return default
    if value in {"nyxuri-shell", "nyxuri", "custom"}:
        return "nyxuri-shell"
    if value == "noctalia":
        return "noctalia"
    return default


def custom_shell_bin() -> str:
    state = read_state()
    val = state.get("custom_shell_bin") or state.get("nyxuri_shell_bin", "")
    return str(val) if isinstance(val, str) else ""


def nyxuri_shell_bin() -> str:
    return custom_shell_bin()


def set_shell(shell_name: str, bin_path: str | None = None) -> dict[str, Any]:
    s = str(shell_name).strip().lower()
    if s in {"nyxuri-shell", "nyxuri", "custom"}:
        canonical = "nyxuri-shell"
    elif s == "noctalia":
        canonical = "noctalia"
    else:
        raise ValueError(f"Invalid shell: {shell_name} (must be 'noctalia' or 'nyxuri-shell')")
    changes: dict[str, Any] = {"active_shell": canonical}
    if bin_path is not None:
        changes["custom_shell_bin"] = bin_path
    return update_state(**changes)


# --- Plugin Records ---


def all_plugins() -> dict[str, dict[str, Any]]:
    """Every plugin record in the store, keyed by plugin id."""
    plugins = read_state().get(PLUGINS_KEY)
    if not isinstance(plugins, dict):
        return {}
    return {uid: dict(rec) for uid, rec in plugins.items() if isinstance(rec, dict)}


def get_plugin(plugin_id: str) -> dict[str, Any] | None:
    return all_plugins().get(plugin_id)


def set_plugin(
    plugin_id: str,
    *,
    state: str,
    form: str = "default",
    files: dict[str, str] | None = None,
    vault: str | None = None,
    updated: str | None = None,
) -> dict[str, Any]:
    if state not in PLUGIN_STATES:
        raise ValueError(f"invalid plugin state '{state}' (must be 'enabled' or 'disabled')")
    if not isinstance(form, str) or not form:
        raise ValueError("form must be a non-empty string")
    if files is None:
        files = {}
    if not isinstance(files, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in files.items()
    ):
        raise ValueError("files must map relative paths to hash strings")
    if vault is not None and not isinstance(vault, str):
        raise ValueError("vault must be an archive path string or None")
    if updated is None:
        updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record: dict[str, Any] = {
        "state": state,
        "form": form,
        "files": dict(files),
        "vault": vault,
        "updated": updated,
    }
    data = update_state(**{PLUGINS_KEY: {plugin_id: record}})
    return dict(data[PLUGINS_KEY][plugin_id])


# --- Form Slots ---


def get_form_slots(plugin_id: str) -> dict[str, str]:
    forms = read_state().get(FORMS_KEY)
    if not isinstance(forms, dict):
        return {}
    slot_map = forms.get(plugin_id)
    if not isinstance(slot_map, dict):
        return {}
    return {k: v for k, v in slot_map.items() if isinstance(k, str) and isinstance(v, str)}


def set_form_slot(plugin_id: str, slot: str, value: str) -> None:
    if not slot or not isinstance(slot, str):
        raise ValueError("slot must be a non-empty string")
    if not value or not isinstance(value, str):
        raise ValueError("value must be a non-empty string")
    slot_map = get_form_slots(plugin_id)
    slot_map[slot] = value
    update_state(**{FORMS_KEY: {plugin_id: slot_map}})


# --- Third-Party Plugin Sources ---


def get_source(plugin_id: str) -> dict[str, Any] | None:
    sources = read_state().get(SOURCES_KEY)
    if not isinstance(sources, dict):
        return None
    rec = sources.get(plugin_id)
    return dict(rec) if isinstance(rec, dict) else None


def set_source(
    plugin_id: str, *, url: str, ref: str, commit: str, subpath: str = ""
) -> dict[str, Any]:
    if not plugin_id or not isinstance(plugin_id, str):
        raise ValueError("plugin id must be a non-empty string")
    for field, val in (("url", url), ("ref", ref), ("commit", commit), ("subpath", subpath)):
        if not isinstance(val, str):
            raise ValueError(f"source {field} must be a string")
    existing = get_source(plugin_id) or {}
    rec: dict[str, Any] = {
        "url": url,
        "ref": ref,
        "commit": commit,
        "added": existing.get("added")
        or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if subpath:
        rec["subpath"] = subpath
    data = update_state(**{SOURCES_KEY: {plugin_id: rec}})
    return dict(data[SOURCES_KEY][plugin_id])


def all_sources() -> dict[str, dict[str, Any]]:
    """Return every third-party plugin origin record keyed by plugin id."""
    sources = read_state().get(SOURCES_KEY)
    if not isinstance(sources, dict):
        return {}
    return {pid: dict(rec) for pid, rec in sources.items() if isinstance(rec, dict)}


def forget_plugin(plugin_id: str) -> None:
    """Erase every trace of a third-party plugin from state."""
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _store_lock(path):
        data = _read_raw()
        changed = False
        for key in (PLUGINS_KEY, SOURCES_KEY, FORMS_KEY):
            section = data.get(key)
            if isinstance(section, dict) and plugin_id in section:
                section.pop(plugin_id)
                changed = True
        if changed:
            _write_locked(path, data)


# --- Plugin Repositories ---


def all_repos() -> dict[str, dict[str, Any]]:
    """Return every persisted plugin repository record keyed by slug."""
    repos = read_state().get(REPOS_KEY)
    if not isinstance(repos, dict):
        return {}
    return {slug: dict(rec) for slug, rec in repos.items() if isinstance(rec, dict)}


def get_repo(slug: str) -> dict[str, Any] | None:
    return all_repos().get(slug)


def set_repo(
    slug: str,
    *,
    url: str,
    name: str = "",
    kind: str = "git",
    ref: str = "",
    enabled: bool = True,
    updated: str | None = None,
    added: str | None = None,
) -> dict[str, Any]:
    if not slug or not isinstance(slug, str):
        raise ValueError("repo slug must be a non-empty string")
    for field, val in (("url", url), ("name", name), ("kind", kind), ("ref", ref)):
        if not isinstance(val, str):
            raise ValueError(f"repo {field} must be a string")
    if not isinstance(enabled, bool):
        raise ValueError("repo enabled must be a boolean")
    existing = get_repo(slug) or {}
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rec: dict[str, Any] = {
        "url": url,
        "name": name or slug,
        "kind": kind,
        "ref": ref,
        "enabled": enabled,
        "added": added or existing.get("added") or stamp,
    }
    if updated is not None:
        rec["updated"] = updated
    elif existing.get("updated"):
        rec["updated"] = existing["updated"]
    data = update_state(**{REPOS_KEY: {slug: rec}})
    return dict(data[REPOS_KEY][slug])


def remove_repo(slug: str) -> bool:
    """Remove a persisted repository entry from state.json; True if removed."""
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _store_lock(path):
        data = _read_raw()
        section = data.get(REPOS_KEY)
        if not isinstance(section, dict) or slug not in section:
            return False
        section.pop(slug)
        _write_locked(path, data)
        return True


def is_official_repo_removed() -> bool:
    return bool(read_state().get(OFFICIAL_REPO_REMOVED_KEY, False))


def set_official_repo_removed(removed: bool) -> None:
    update_state(**{OFFICIAL_REPO_REMOVED_KEY: bool(removed)})
