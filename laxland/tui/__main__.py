"""Direct TUI entry: `python3 -m laxland.tui`; bare `laxland` hands off in-process."""

import os
import sys


def _main() -> int:
    from laxland.system.env import acquire_lock, ensure_laxland_symlink, get_env, init_logger
    from laxland.system.i18n import msg

    if os.geteuid() == 0:
        print(msg("err_root_denied"), file=sys.stderr)
        return 1
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(msg("tui_needs_tty"), file=sys.stderr)
        return 2
    from laxland.system.env import XDGLayoutError, validate_xdg_layout
    from laxland.tui import runtime_problem

    try:
        validate_xdg_layout()
    except XDGLayoutError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    problem = runtime_problem()
    if problem:
        print(msg("tui_textual_missing", problem), file=sys.stderr)
        from laxland import cli
        cli.main()
        return 0
    acquire_lock()
    init_logger()
    get_env()
    try:
        from laxland.deploy.atomic import recover_interrupted_swaps

        recover_interrupted_swaps()
    except Exception:
        pass
    from laxland.system import shell as bridge
    bridge.wire()
    ensure_laxland_symlink()
    from laxland.tui import ensure_textual, main

    try:
        ensure_textual()
    except ImportError as exc:
        print(msg("tui_textual_missing", exc), file=sys.stderr)
        return 1
    return main()


if __name__ == "__main__":
    sys.exit(_main())
