"""Keep Kitty font-fallback receipts outside Kitty's living directory."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def kitty_paths():
    """Return ``(dest_dir, vault_dir, receipt_path)`` for the Kitty font hook."""
    dest = Path(os.environ.get("LAXLAND_UNIT_DEST") or Path.home() / ".config/kitty")
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "laxland"
    return dest, state / "vault/kitty", state / "kitty-font.owned"


def has_symlink_parent(path: Path) -> bool:
    """True if any existing component along ``path`` (excluding leaf) is a symlink."""
    cur = path.parent
    while cur != cur.parent:
        if cur.is_symlink():
            return True
        cur = cur.parent
    return False


def is_safe_regular_target(directory: Path, filename: str) -> bool:
    """Reject symlinks and path traversal before touching ``directory / filename``."""
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        return False
    if directory.is_symlink() or has_symlink_parent(directory):
        return False
    target = directory / filename
    if target.is_symlink():
        return False
    return True


def read_receipt(marker: Path) -> dict:
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError(f"Invalid Kitty font receipt: {marker}")
    return data


def save_receipt(marker: Path, owned: dict) -> None:
    if not owned:
        marker.unlink(missing_ok=True)
        return
    marker.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=marker.parent, mode="w", encoding="utf-8", delete=False) as temp:
        json.dump(owned, temp, sort_keys=True)
    os.replace(temp.name, marker)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write ``content`` to ``path`` without following symlinks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as temp:
        temp.write(content)
        os.fchmod(temp.fileno(), 0o644)
    os.replace(temp.name, path)
