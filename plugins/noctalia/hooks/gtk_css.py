"""Identify only the two GTK files created by a successful local Noctalia render."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def paths():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return {name: config / name / "gtk.css" for name in ("gtk-3.0", "gtk-4.0")}, state / "laxland/noctalia-gtk.owned"


def identity(path):
    if path.resolve() != path:
        return "foreign"
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    if not path.is_file():
        return "foreign"
    return [st.st_dev, st.st_ino, hashlib.sha256(path.read_bytes()).hexdigest()]


def read_receipt(marker):
    try:
        result = json.loads(marker.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(result, dict):
        raise ValueError("Invalid Noctalia GTK receipt")
    return result


def save_receipt(marker, owned):
    if owned:
        marker.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=marker.parent, delete=False) as temp:
            json.dump(owned, temp)
        os.replace(temp.name, marker)
    else:
        marker.unlink(missing_ok=True)
