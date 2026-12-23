#!/usr/bin/env bash
# ==============================================================================
# Laxland session shell gateway (session-shell.sh)
# Launches desktop shell and cleans up leftover compositor session scopes.
# ==============================================================================

set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

systemctl --user stop 'app-*-noctalia-*.scope' >/dev/null 2>&1 || true

# Wait briefly for Wayland socket on cold login before spawning the shell.
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -n "${WAYLAND_DISPLAY:-}" ]; then
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] && break
        sleep 0.2
    done
fi

exec noctalia
