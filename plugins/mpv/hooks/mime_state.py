"""Self-contained reconciliation for mpv-owned entries in niri-mimeapps.list."""
from contextlib import suppress
import fcntl
import json
import os
from pathlib import Path
import tempfile

PLUGIN_ID = "mpv"
HEADER = "[Default Applications]"
VIDEO_MIMES = (
    "video/mp4",
    "video/x-matroska",
    "video/webm",
    "video/x-msvideo",
    "video/quicktime",
    "video/mpeg",
    "video/x-flv",
    "video/ogg",
    "video/mp2t",
    "video/x-m4v",
    "video/3gpp",
)
DESIRED = {mime: "mpv.desktop;" for mime in VIDEO_MIMES}


def paths() -> tuple[Path, Path, Path]:
    """Return (mimeapps_path, receipt_path, lock_path) respecting XDG overrides."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "laxland" / "mime"
    return config / "niri-mimeapps.list", state / f"{PLUGIN_ID}.json", state / "lock"


def _check_safe_path(path: Path) -> None:
    if path.is_symlink() or (path.parent.exists() and path.parent.resolve() != path.parent):
        raise OSError(f"Refusing symlinked path: {path}")


def _atomic_write(path: Path, text: str, mode: int = 0o644) -> None:
    _check_safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        tmp.write(text)
        os.fchmod(tmp.fileno(), mode)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _load_receipt(receipt_path: Path) -> dict:
    if receipt_path.is_symlink() or not receipt_path.is_file():
        return {}
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _is_section_header(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 2 and stripped.startswith("[") and stripped.endswith("]")


def _parse_kv(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", ";")) or "=" not in line:
        return None
    key, value = line.split("=", 1)
    key = key.strip()
    return (key, value.strip()) if key else None


def _default_app_entries(lines: list[str]) -> dict[str, str]:
    entries: dict[str, str] = {}
    in_section = False
    for line in lines:
        if _is_section_header(line):
            in_section = line.strip() == HEADER
            continue
        if in_section:
            parsed = _parse_kv(line)
            if parsed is not None:
                entries[parsed[0]] = parsed[1]
    return entries


def _apply_updates(lines: list[str], updates: dict[str, str | None]) -> list[str]:
    """Update or remove keys inside [Default Applications] while preserving everything else."""
    out: list[str] = []
    seen: set[str] = set()
    section_found = False
    in_section = False
    section_buffer: list[str] = []

    def flush_section() -> None:
        missing = [f"{k}={v}" for k, v in updates.items() if v is not None and k not in seen]
        if missing:
            # Insert new keys before trailing blank lines separating the next section.
            insert_at = len(section_buffer)
            while insert_at > 0 and not section_buffer[insert_at - 1].strip():
                insert_at -= 1
            section_buffer[insert_at:insert_at] = missing
        out.extend(section_buffer)
        section_buffer.clear()

    for line in lines:
        if _is_section_header(line):
            if in_section:
                flush_section()
                in_section = False
            if line.strip() == HEADER and not section_found:
                section_found = True
                in_section = True
                section_buffer.append(line)
                continue
            out.append(line)
            continue

        if in_section:
            parsed = _parse_kv(line)
            if parsed is not None and parsed[0] in updates:
                key = parsed[0]
                if key not in seen:
                    seen.add(key)
                    new_val = updates[key]
                    if new_val is not None:
                        section_buffer.append(f"{key}={new_val}")
                continue
            section_buffer.append(line)
        else:
            out.append(line)

    if in_section:
        flush_section()

    if not section_found:
        missing = [f"{k}={v}" for k, v in updates.items() if v is not None]
        if missing:
            if out and out[-1].strip():
                out.append("")
            out.append(HEADER)
            out.extend(missing)

    return out


def _strip_empty_default_section(lines: list[str]) -> list[str]:
    """Drop [Default Applications] header if it has neither entries nor comments."""
    result: list[str] = []
    i = 0
    while i < len(lines):
        if _is_section_header(lines[i]) and lines[i].strip() == HEADER:
            j = i + 1
            while j < len(lines) and not _is_section_header(lines[j]):
                j += 1
            body = lines[i + 1 : j]
            if not any(line.strip() for line in body):
                i = j
                continue
        result.append(lines[i])
        i += 1
    return result


def activate() -> None:
    """Ensure mpv video/* entries exist in niri-mimeapps.list and record ownership."""
    mimeapps, receipt_path, lock_path = paths()
    _check_safe_path(mimeapps)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        receipt = _load_receipt(receipt_path)
        prev_entries = receipt.get("entries") if isinstance(receipt.get("entries"), dict) else {}
        lines = mimeapps.read_text(encoding="utf-8").splitlines() if mimeapps.is_file() else []
        current = _default_app_entries(lines)

        updates: dict[str, str | None] = {}
        new_entries: dict[str, dict[str, str | None]] = {}
        for key, desired_val in DESIRED.items():
            cur_val = current.get(key)
            rec = prev_entries.get(key) if isinstance(prev_entries.get(key), dict) else None
            if rec is not None:
                original_prev = rec.get("previous")
                managed_val = rec.get("value")
                # Respect a manual user edit away from our managed value on replay.
                if cur_val is not None and cur_val != managed_val and cur_val != desired_val:
                    new_entries[key] = {"value": managed_val, "previous": original_prev}
                    continue
                updates[key] = desired_val
                new_entries[key] = {"value": desired_val, "previous": original_prev}
            else:
                updates[key] = desired_val
                new_entries[key] = {"value": desired_val, "previous": cur_val}

        if updates:
            updated_lines = _apply_updates(lines, updates)
            _atomic_write(mimeapps, "\n".join(updated_lines).rstrip("\n") + "\n", 0o644)

        _atomic_write(
            receipt_path,
            json.dumps({"plugin": PLUGIN_ID, "entries": new_entries}, indent=2, sort_keys=True) + "\n",
            0o600,
        )


def deactivate() -> None:
    """Remove only mpv-owned entries (or restore prior values) from niri-mimeapps.list."""
    mimeapps, receipt_path, lock_path = paths()
    if not lock_path.parent.is_dir():
        return
    with lock_path.open("a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        receipt = _load_receipt(receipt_path)
        owned_entries = receipt.get("entries") if isinstance(receipt.get("entries"), dict) else {}
        if owned_entries and mimeapps.is_file() and not mimeapps.is_symlink():
            _check_safe_path(mimeapps)
            lines = mimeapps.read_text(encoding="utf-8").splitlines()
            current = _default_app_entries(lines)

            updates: dict[str, str | None] = {}
            for key, rec in owned_entries.items():
                if not isinstance(rec, dict):
                    continue
                managed_val = rec.get("value")
                previous_val = rec.get("previous")
                # Only revert entries that still hold our managed value.
                if current.get(key) == managed_val:
                    updates[key] = previous_val

            if updates:
                updated_lines = _apply_updates(lines, updates)
                cleaned_lines = _strip_empty_default_section(updated_lines)
                if not any(line.strip() for line in cleaned_lines):
                    mimeapps.unlink(missing_ok=True)
                else:
                    _atomic_write(mimeapps, "\n".join(cleaned_lines).rstrip("\n") + "\n", 0o644)

        receipt_path.unlink(missing_ok=True)
        other_receipts = [p for p in lock_path.parent.glob("*.json") if p != receipt_path]
        if not other_receipts:
            lock_path.unlink(missing_ok=True)
    with suppress(OSError):
        lock_path.parent.rmdir()
