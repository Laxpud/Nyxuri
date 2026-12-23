"""Keep Fisher's receipts outside fish's own plugin list and universal variables."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

DIRECTORIES = {"functions", "completions", "conf.d"}


def fish_paths():
    dest = Path(os.environ.get("LAXLAND_UNIT_DEST") or Path.home() / ".config/fish")
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return dest, state / "laxland/fisher.owned"


def allowed(root, relative):
    parts = Path(relative).parts
    return (len(parts) >= 2 and parts[0] in DIRECTORIES and ".." not in parts
            and (root / relative).resolve() == root / relative)


def read_receipt(marker):
    try:
        data = json.loads(marker.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError(f"Invalid Fisher receipt: {marker}")
    return data


def save_receipt(marker, owned):
    if not owned:
        marker.unlink(missing_ok=True)
        return
    marker.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=marker.parent, mode="w", delete=False) as temp:
        json.dump(owned, temp, sort_keys=True)
    os.replace(temp.name, marker)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
