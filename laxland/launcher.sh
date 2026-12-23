#!/usr/bin/env bash
# ==============================================================================
# Laxland CLI launcher — the permanent entry point. `~/.local/bin/laxland` and
# `/usr/bin/laxland` (system package) symlink here; KM5 demoted install.sh to a
# one-time bootstrap. Hardening: -I ignores PYTHON* env injection, -S skips
# sitecustomize. Validate storage roots before loading any CLI surface.
# ==============================================================================
set -euo pipefail

# Repo root = parent of this file's directory (launcher lives at <repo>/laxland/).
self="${BASH_SOURCE[0]}"
resolved="$(readlink -f "$self" 2>/dev/null || echo "$self")"
repo_dir="$(cd -- "$(dirname -- "$resolved")/.." && pwd)"

exec python3 -I -S -c '
import sys
sys.dont_write_bytecode = True
if sys.version_info < (3, 11):
    sys.stderr.write(
        "[✗] 需要 Python 3.11+（当前 %d.%d），请升级后重试。\n"
        "[✗] Python 3.11+ is required (found %d.%d). Please upgrade python3.\n"
        % (sys.version_info[0], sys.version_info[1], sys.version_info[0], sys.version_info[1])
    )
    sys.exit(1)
target = sys.argv.pop(1)
sys.path.insert(0, target)
sys.argv[0] = "laxland"
from laxland.system.env import XDGLayoutError, validate_xdg_layout
try:
    validate_xdg_layout()
except XDGLayoutError as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(1)
from laxland.cli import main
main()
' "$repo_dir" "$@"
