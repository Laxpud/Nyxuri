"""Nautilus Python extension: top-level 'Open in Terminal' menu item.

Deployed to ~/.local/share/nautilus-python/extensions/ by the Laxland nautilus plugin.
Supports both Nautilus 4.0 and 3.0 MenuProvider signatures and resolves the
terminal via $TERMINAL -> kitty -> ghostty -> xdg-terminal-exec.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from urllib.parse import unquote, urlparse


TERMINAL_DISPLAY_NAMES: dict[str, str] = {
    "kitty": "Kitty",
    "ghostty": "Ghostty",
    "alacritty": "Alacritty",
    "wezterm": "WezTerm",
    "wezterm-gui": "WezTerm",
    "foot": "Foot",
    "footclient": "Foot",
    "konsole": "Konsole",
    "gnome-terminal": "GNOME Terminal",
    "xfce4-terminal": "XFCE Terminal",
    "tilix": "Tilix",
    "terminator": "Terminator",
    "rio": "Rio",
    "warp-terminal": "Warp",
    "ptyxis": "Ptyxis",
    "kgx": "Console",
}


def resolve_terminal_name(
    *,
    env: dict[str, str] | None = None,
    which=shutil.which,
) -> str | None:
    """Return a human-friendly terminal display name, or None for generic fallback."""
    argv = resolve_terminal_command(".", env=env, which=which)
    if not argv:
        return None
    base = os.path.basename(argv[0])
    key = base.lower()
    if key == "xdg-terminal-exec":
        return None
    if key in TERMINAL_DISPLAY_NAMES:
        return TERMINAL_DISPLAY_NAMES[key]
    cleaned = " ".join(part.capitalize() for part in base.replace("_", "-").split("-") if part)
    return cleaned or None


def menu_label(
    env: dict[str, str] | None = None,
    *,
    which=shutil.which,
) -> tuple[str, str]:
    """Return localized (label, tooltip) for the menu item."""
    source = os.environ if env is None else env
    lang = (
        source.get("LC_ALL")
        or source.get("LC_MESSAGES")
        or source.get("LANG")
        or ""
    ).lower()
    terminal_name = resolve_terminal_name(env=source, which=which)
    if lang.startswith("zh"):
        if terminal_name:
            return (f"在 {terminal_name} 中打开", f"在此目录中打开 {terminal_name}")
        return ("在终端中打开", "在此目录中打开终端")
    if terminal_name:
        return (f"Open in {terminal_name}", f"Open {terminal_name} in this directory")
    return ("Open in Terminal", "Open a terminal in this directory")


def resolve_terminal_command(
    directory: str,
    *,
    env: dict[str, str] | None = None,
    which=shutil.which,
) -> list[str] | None:
    """Resolve terminal argv for launching in ``directory``."""
    source = os.environ if env is None else env
    raw_terminal = (source.get("TERMINAL") or "").strip()
    if raw_terminal:
        try:
            parts = shlex.split(raw_terminal)
        except ValueError:
            parts = []
        if parts:
            resolved = which(parts[0])
            if resolved:
                base = os.path.basename(resolved)
                if len(parts) == 1 and base == "kitty":
                    return [resolved, "--directory", directory]
                if len(parts) == 1 and base == "ghostty":
                    return [resolved, f"--working-directory={directory}"]
                return [resolved, *parts[1:]]

    for candidate, extra in (
        ("kitty", ["--directory", directory]),
        ("ghostty", [f"--working-directory={directory}"]),
        ("xdg-terminal-exec", []),
    ):
        resolved = which(candidate)
        if resolved:
            return [resolved, *extra]
    return None


def launch_terminal(
    directory: str,
    *,
    env: dict[str, str] | None = None,
    which=shutil.which,
    popen=subprocess.Popen,
) -> bool:
    """Launch a detached terminal session in ``directory``."""
    if not directory or not os.path.isdir(directory):
        return False
    argv = resolve_terminal_command(directory, env=env, which=which)
    if not argv:
        return False
    popen(
        argv,
        cwd=directory,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


def directory_from_file_info(file_info) -> str | None:
    """Extract a local directory path from a Nautilus FileInfo object."""
    if file_info is None:
        return None
    if file_info.get_uri_scheme() != "file" or not file_info.is_directory():
        return None
    location = file_info.get_location()
    path = location.get_path() if location is not None else None
    if not path:
        uri = file_info.get_uri() or ""
        parsed = urlparse(uri)
        if parsed.scheme == "file" and parsed.path:
            path = unquote(parsed.path)
    return path if path and os.path.isdir(path) else None


try:
    import gi

    for _version in ("4.0", "3.0"):
        try:
            gi.require_version("Nautilus", _version)
            break
        except ValueError:
            continue

    from gi.repository import GObject, Nautilus
except (ImportError, ValueError):
    # Allows pure-Python helper imports in minimal/headless test environments.
    GObject = None
    Nautilus = None


if GObject is not None and Nautilus is not None:

    class LaxlandOpenTerminalExtension(GObject.GObject, Nautilus.MenuProvider):
        """Expose a top-level 'Open in Terminal' menu item for folders and backgrounds."""

        def _make_item(self, name: str, directory: str):
            label, tip = menu_label()
            item = Nautilus.MenuItem(
                name=name,
                label=label,
                tip=tip,
                icon="utilities-terminal",
            )
            item.connect("activate", self._on_activate, directory)
            return item

        def _on_activate(self, _menu_item, directory: str) -> None:
            launch_terminal(directory)

        def get_file_items(self, *args):
            """Handle both Nautilus 4 ``(files,)`` and Nautilus 3 ``(window, files)``."""
            if not args:
                return []
            files = args[0] if len(args) == 1 else args[1]
            if not files or len(files) != 1:
                return []
            directory = directory_from_file_info(files[0])
            if not directory:
                return []
            return [self._make_item("LaxlandOpenTerminal::open_folder", directory)]

        def get_background_items(self, *args):
            """Handle both Nautilus 4 ``(folder,)`` and Nautilus 3 ``(window, folder)``."""
            if not args:
                return []
            folder = args[0] if len(args) == 1 else args[1]
            directory = directory_from_file_info(folder)
            if not directory:
                return []
            return [self._make_item("LaxlandOpenTerminal::open_background", directory)]
