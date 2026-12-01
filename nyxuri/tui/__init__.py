"""Nyxuri TUI: record + activity area, one short inline Textual run per decision.

Textual lives only under nyxuri/tui/; the engine stays standard library.
Contract: llms-wiki/tui-design-system.md.
"""


def runtime_problem() -> str:
    """Probe the APIs the activity area needs, not a distributor's version string."""
    from inspect import signature

    try:
        from textual.content import Content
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
    from nyxuri.tui.flow import run
    return run()
