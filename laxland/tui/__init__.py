"""Laxland TUI: record + activity area, one short inline Textual run per decision.

Textual lives only under laxland/tui/; the engine stays standard library.
Contract: llms-wiki/tui-design-system.md.
"""


def ensure_textual() -> None:
    """Make `import textual` work, raising ImportError when it is missing.

    The launcher runs `python3 -I -S`: -S skips site initialization, so
    pacman's python-textual is invisible on sys.path even when installed.
    Bootstrap the purelib path first (stdlib sysconfig works without the
    site module); the second import raises the real ImportError for callers
    that want to render guidance from it.
    """
    try:
        import textual  # noqa: F401
        return
    except ImportError:
        pass
    import sys
    import sysconfig

    purelib = sysconfig.get_paths().get("purelib")
    if purelib and purelib not in sys.path:
        import os

        if os.path.isdir(purelib):
            sys.path.append(purelib)
    import textual  # noqa: F401


def runtime_problem() -> str:
    """Probe the APIs the activity area needs, not a distributor's version string."""
    from inspect import signature

    try:
        ensure_textual()
        from textual.content import Content  # noqa: F401
        from textual.theme import BUILTIN_THEMES
        from textual.widgets import OptionList
    except ImportError as exc:
        return str(exc)
    if "compact" not in signature(OptionList).parameters:
        return "OptionList does not support compact mode"
    if not (BUILTIN_THEMES.get("ansi-dark") or BUILTIN_THEMES.get("textual-ansi")):
        return "no built-in ANSI theme"
    return ""


def main() -> int:
    from laxland.tui.flow import run
    return run()
