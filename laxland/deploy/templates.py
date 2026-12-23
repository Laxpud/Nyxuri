"""Render portable paths in newly deployed desktop configuration files."""

import re
from pathlib import Path
from typing import Collection, Optional

from laxland.deploy.atomic import has_link_parent
from laxland.system.compositors import COMPOSITORS
from laxland.system.env import THEME_ENGINE, get_env, get_pics_dir


_SCREENSHOT = 'screenshot-path "~/Pictures/Screenshots/Screenshot from %Y-%m-%d %H-%M-%S.png"'


def _phase_render_templates(only_app: Optional[str] = None, *, exclude: Collection[str] = (),
                            deployed: bool = False) -> None:
    """Leave carried leaves untouched. Only a successful deploy prepares Screenshots."""
    env = get_env()
    pictures = get_pics_dir()

    def writable(app: str, path: Path) -> bool:
        rel = path.relative_to(env.config_dir / app).as_posix()
        return (rel not in exclude and not path.is_symlink() and not has_link_parent(path)
                and path.is_file())

    if only_app in (None, THEME_ENGINE):
        theme_dir = env.config_dir / THEME_ENGINE
        path = theme_dir / f"{THEME_ENGINE}-config.toml"
        if writable(THEME_ENGINE, path):
            text = path.read_text(encoding="utf-8")
            wallpapers = pictures / "Wallpapers"
            text = re.sub(r'^directory = ".*"', lambda _: f'directory = "{wallpapers}"', text, flags=re.M)
            text = re.sub(r'^video_directory = ".*"', lambda _: f'video_directory = "{wallpapers / "video"}"', text, flags=re.M)
            path.write_text(text.replace("/home/user", str(env.home)), encoding="utf-8")
        if theme_dir.is_dir() and not theme_dir.is_symlink() and not has_link_parent(theme_dir):
            for dropin in sorted(theme_dir.glob("*.toml")):
                if dropin == path or not writable(THEME_ENGINE, dropin):
                    continue
                text = dropin.read_text(encoding="utf-8")
                if "/home/user" in text:
                    dropin.write_text(text.replace("/home/user", str(env.home)), encoding="utf-8")

    for comp in COMPOSITORS.values():
        if not comp.config_relpath or only_app not in (None, comp.id):
            continue
        path = env.config_dir / comp.config_relpath
        if not writable(comp.id, path):
            continue
        text = path.read_text(encoding="utf-8").replace("/home/user", str(env.home))
        screenshots = pictures / "Screenshots"
        has_default = comp.id == "niri" and _SCREENSHOT in {line.strip() for line in text.splitlines()}
        if comp.id == "niri":
            prefix = f"~/{pictures.relative_to(env.home)}" if pictures.is_relative_to(env.home) else str(pictures)
            target = f'screenshot-path "{prefix}/Screenshots/Screenshot from %Y-%m-%d %H-%M-%S.png"'
            updated = re.sub(
                r'^\s*(//)?\s*screenshot-path\s+.*',
                lambda _m: target,
                text,
                flags=re.MULTILINE,
            )
            rewrote = updated != text
            text = updated
        else:
            rewrote = False
        path.write_text(text, encoding="utf-8")
        if (has_default or rewrote) and deployed and not screenshots.is_symlink() and not has_link_parent(screenshots):
            screenshots.mkdir(parents=True, exist_ok=True)

    if only_app in (None, "fish"):
        path = env.config_dir / "fish" / "fish_variables"
        if writable("fish", path):
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("/home/user", str(env.home)), encoding="utf-8")
