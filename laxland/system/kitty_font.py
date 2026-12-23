"""Kitty font availability probe and fallback resolution."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional, Set

PREFERRED_FONT = "Maple Mono NF CN"
FALLBACK_FONT = "JetBrains Mono"
FONT_CONFIG_FILENAME = "font.conf"


@dataclass(frozen=True)
class KittyFontProbe:
    """Result of probing whether Kitty's preferred font family is installed."""

    selected: str
    preferred: str = PREFERRED_FONT
    fallback: str = FALLBACK_FONT
    preferred_installed: bool = False
    fc_list_available: bool = True
    error: str = ""

    @property
    def is_fallback(self) -> bool:
        return not self.preferred_installed


def parse_fc_list_families(output: str) -> Set[str]:
    """Parse ``fc-list : family`` stdout into normalized font family names.

    Each line may carry comma-separated family aliases or localized names
    (for example ``Maple Mono NF CN,Maple Mono NF CN Medium``).
    """
    families: Set[str] = set()
    for line in output.splitlines():
        for part in line.split(","):
            name = part.strip()
            if name:
                families.add(name)
    return families


def list_font_families(
    *,
    which: Callable[[str], Optional[str]] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    timeout: float = 5.0,
) -> tuple[Optional[Set[str]], str]:
    """Return ``(families, error)`` via ``fc-list : family``; None on probe failure."""
    fc_list = which("fc-list")
    if not fc_list:
        return None, "fc-list not found in PATH"
    try:
        proc = run(
            [fc_list, ":", "family"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
        return None, f"fc-list failed: {detail}"
    return parse_fc_list_families(proc.stdout or ""), ""


def probe_kitty_font(
    *,
    preferred: str = PREFERRED_FONT,
    fallback: str = FALLBACK_FONT,
    which: Callable[[str], Optional[str]] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> KittyFontProbe:
    """Probe local fonts and pick ``preferred`` when present, else ``fallback``."""
    families, error = list_font_families(which=which, run=run)
    if families is None:
        return KittyFontProbe(
            selected=fallback,
            preferred=preferred,
            fallback=fallback,
            preferred_installed=False,
            fc_list_available=(error != "fc-list not found in PATH"),
            error=error,
        )
    installed = any(name.casefold() == preferred.casefold() for name in families)
    return KittyFontProbe(
        selected=preferred if installed else fallback,
        preferred=preferred,
        fallback=fallback,
        preferred_installed=installed,
        fc_list_available=True,
    )


def render_font_conf(probe: KittyFontProbe) -> str:
    """Render the managed ``~/.config/kitty/font.conf`` fragment."""
    if probe.preferred_installed:
        header = "# Managed by Laxland kitty font-fallback hook."
    else:
        header = (
            f"# Managed by Laxland kitty font-fallback hook "
            f"({probe.preferred} not found; falling back to {probe.fallback})."
        )
    return (
        f"{header}\n"
        "# Override in __custom__.conf if you want a custom font family.\n"
        f"font_family {probe.selected}\n"
    )


def format_fallback_tip(probe: KittyFontProbe) -> str:
    """Format a concise user-facing tip when Kitty falls back from the preferred font."""
    if probe.preferred_installed:
        return ""
    reason = f" ({probe.error})" if probe.error else ""
    return (
        f"[i] Kitty font '{probe.preferred}' is not installed{reason}; "
        f"falling back to '{probe.fallback}' in ~/.config/kitty/{FONT_CONFIG_FILENAME}. "
        f"Install '{probe.preferred}' and re-run 'laxland on kitty' to switch automatically."
    )
