"""Only the bundled skin and the initial schema choice belong to this hook."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

THEME = Path("themes/nyxmellow")
SKIN = ("theme.conf", "panel.svg", "highlight.svg")
PATCH = Path("rime/default.custom.yaml")
OWNED_MARKER = "fcitx5-rime.owned"
ASSETS = (PATCH, *(THEME / "templates" / name for name in SKIN))


def paths():
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "fcitx5"
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "laxland"
    return data, state / OWNED_MARKER


def receipt(marker):
    try:
        result = json.loads(marker.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(result, dict):
        raise ValueError("Invalid Fcitx skin receipt")
    return result


def save(marker, owned):
    if owned:
        marker.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=marker.parent, mode="w", delete=False) as tmp:
            json.dump(owned, tmp, sort_keys=True)
        os.replace(tmp.name, marker)
    else:
        marker.unlink(missing_ok=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seed(data, rel, content, marker, owned):
    """Never insert text into a personal Rime patch or adopt an existing skin."""
    path = data / rel
    if path != path.resolve():
        raise ValueError(f"Refusing symlinked Fcitx path: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    new = hashlib.sha256(content).hexdigest()
    try:
        with path.open("xb") as out:
            out.write(content)
    except FileExistsError:
        old = owned.get(str(rel))
        if not old or old == new or not path.is_file() or digest(path) != old:
            return False
        # Refresh an unchanged bundled template without writing through a hardlink.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(content)
        os.replace(tmp.name, path)
    owned[str(rel)] = new
    save(marker, owned)
    return True
