#!/usr/bin/env bash
# ==============================================================================
# Laxland shell action gateway (shell-action.sh)
# Unified dispatch gateway decoupling desktop shell actions from compositor keybinds.
# ==============================================================================

set -euo pipefail

action="${1:-}"

state_root="${XDG_STATE_HOME:-$HOME/.local/state}"
state_file="$state_root/laxland/state.json"
if [ ! -r "$state_file" ] && [ -r "$state_root/NyxNiri/state.json" ]; then
    state_file="$state_root/NyxNiri/state.json"
fi

# A hard restart delegates to the CLI so it stops any running shell cleanly
# and spawns a fresh instance.
if [ "$action" = "restart" ]; then
    if command -v laxland >/dev/null 2>&1; then
        exec laxland shell restart
    fi
    echo "laxland CLI not found in PATH; cannot restart the shell." >&2
    exit 1
fi

is_plugin_enabled() {
    local pid="$1"
    [ -r "$state_file" ] || return 0
    if command -v jq >/dev/null 2>&1; then
        local st
        st=$(jq -r --arg p "$pid" '.plugins[$p].state // empty' "$state_file" 2>/dev/null)
        [ "$st" != "disabled" ] && return 0
        return 1
    fi
    python3 -c "import json, sys; d=json.load(open('$state_file')).get('plugins', {}).get('$pid', {}); sys.exit(1 if d.get('state') == 'disabled' else 0)" 2>/dev/null
}

find_action_tool() {
    local target_act="$1"
    local data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
    local config_home="$HOME/.config"

    # 1. Search living and data paths for third-party Laxland plugins
    local dir
    for dir in "$config_home/laxland/plugins" "$data_home/laxland/plugins"; do
        [ -d "$dir" ] || continue
        for p in "$dir"/*; do
            [ -d "$p" ] || continue
            is_plugin_enabled "${p##*/}" || continue
            for exe in "$p"/*"$target_act"* "$p"/tools/*"$target_act"*; do
                [ -f "$exe" ] || continue
                case "$exe" in *.toml|*.json|*.txt|*.md|*.bak|*.backup*|*~) continue ;; esac
                if [ -x "$exe" ] || [[ "$exe" == *.py || "$exe" == *.sh ]]; then
                    printf "%s" "$exe"
                    return 0
                fi
            done
        done
    done

    # 2. Legacy Noctalia tools (only if noctalia is enabled)
    if is_plugin_enabled "noctalia" && [ -d "$config_home/noctalia/tools" ]; then
        for exe in "$config_home/noctalia/tools"/*"$target_act"*; do
            [ -f "$exe" ] || continue
            case "$exe" in *.toml|*.json|*.txt|*.md|*.bak|*.backup*|*~) continue ;; esac
            if [ -x "$exe" ] || [[ "$exe" == *.py || "$exe" == *.sh ]]; then
                local base="${exe##*/}"
                local stem="${base%.*}"
                is_plugin_enabled "$stem" || continue
                printf "%s" "$exe"
                return 0
            fi
        done
    fi

    # 3. Command on PATH
    if command -v "$target_act" >/dev/null 2>&1; then
        command -v "$target_act"
        return 0
    fi
    return 1
}

noctalia_available() {
    is_plugin_enabled "noctalia" && command -v noctalia >/dev/null 2>&1
}

detect_compositor() {
    local desktop="${XDG_CURRENT_DESKTOP:-}"
    desktop="${desktop,,}"
    case ":${desktop}:" in
        *:niri:*) printf "niri"; return 0 ;;
        *:umbriel:*) printf "umbriel"; return 0 ;;
        *:mango:*) printf "mango"; return 0 ;;
    esac
    if [ -n "${NIRI_SOCKET:-}" ]; then
        printf "niri"
        return 0
    fi
    if [ -n "${UMBRIEL_SOCKET:-}" ]; then
        printf "umbriel"
        return 0
    fi
    if command -v niri >/dev/null 2>&1 && niri msg version >/dev/null 2>&1; then
        printf "niri"
        return 0
    fi
    if command -v mmsg >/dev/null 2>&1; then
        printf "mango"
        return 0
    fi
    if [ -x "$HOME/.config/umbriel/scripts/screenshot.sh" ]; then
        printf "umbriel"
        return 0
    fi
    printf "generic"
}

run_grim_clipboard() {
    if ! command -v grim >/dev/null 2>&1; then
        echo "screenshot fallback: grim not found in PATH." >&2
        exit 1
    fi
    if ! command -v wl-copy >/dev/null 2>&1; then
        echo "screenshot fallback: wl-copy not found in PATH." >&2
        exit 1
    fi
    grim "$@" - | wl-copy
}

screenshot_fallback() {
    local mode="$1"
    local wm
    wm="$(detect_compositor)"

    case "$wm" in
        niri)
            if command -v niri >/dev/null 2>&1; then
                case "$mode" in
                    region)     exec niri msg action screenshot ;;
                    fullscreen) exec niri msg action screenshot-screen ;;
                    window)     exec niri msg action screenshot-window ;;
                esac
            fi
            ;;
        umbriel)
            local helper="$HOME/.config/umbriel/scripts/screenshot.sh"
            if [ -x "$helper" ]; then
                case "$mode" in
                    region)     exec "$helper" region ;;
                    fullscreen) exec "$helper" screen ;;
                    window)     exec "$helper" window ;;
                esac
            fi
            ;;
    esac

    # Mango and generic wlroots fallback (grim / slurp / mmsg / wl-copy)
    case "$mode" in
        region)
            if ! command -v slurp >/dev/null 2>&1; then
                echo "screenshot fallback: slurp not found in PATH." >&2
                exit 1
            fi
            local geom
            geom="$(slurp 2>/dev/null || true)"
            [ -n "$geom" ] || exit 0
            run_grim_clipboard -g "$geom"
            ;;
        fullscreen)
            local mon=""
            if command -v mmsg >/dev/null 2>&1 && command -v jq >/dev/null 2>&1; then
                mon="$(mmsg get cursorpos 2>/dev/null | jq -r '.monitor // empty' 2>/dev/null || true)"
            fi
            if [ -n "$mon" ]; then
                run_grim_clipboard -o "$mon"
            else
                run_grim_clipboard
            fi
            ;;
        window)
            local geom=""
            if command -v mmsg >/dev/null 2>&1 && command -v jq >/dev/null 2>&1; then
                geom="$(mmsg get focusing-client 2>/dev/null | jq -r 'if .x != null and .y != null and .width != null and .height != null then "\(.x),\(.y) \(.width)x\(.height)" else empty end' 2>/dev/null || true)"
            fi
            if [ -n "$geom" ]; then
                run_grim_clipboard -g "$geom"
            elif command -v slurp >/dev/null 2>&1; then
                geom="$(slurp 2>/dev/null || true)"
                [ -n "$geom" ] || exit 0
                run_grim_clipboard -g "$geom"
            else
                run_grim_clipboard
            fi
            ;;
    esac
}

case "$action" in
    launcher)
        exec noctalia msg panel-toggle launcher
        ;;
    session)
        exec noctalia msg panel-toggle session
        ;;
    settings)
        exec noctalia msg settings-toggle
        ;;
    clipboard)
        exec noctalia msg panel-toggle clipboard
        ;;
    lock)
        exec noctalia msg session lock
        ;;
    wallpaper-random)
        exec noctalia msg wallpaper-random
        ;;
    wallpaper-picker)
        tool="$(find_action_tool "wallpaper-picker")" || {
            echo "Wallpaper picker tool not found or disabled." >&2
            exit 1
        }
        if [ -x "$tool" ]; then
            exec "$tool"
        fi
        exec python3 "$tool"
        ;;
    radial-launcher)
        tool="$(find_action_tool "launcher")" || {
            echo "Launcher tool not found or disabled." >&2
            exit 1
        }
        if [ -x "$tool" ]; then
            exec "$tool"
        fi
        exec python3 "$tool"
        ;;
    translate)
        tool="$(find_action_tool "translate")" || {
            echo "Translate tool not found or disabled." >&2
            exit 1
        }
        if [ -x "$tool" ]; then
            exec "$tool"
        fi
        exec python3 "$tool"
        ;;
    screenshot-region)
        if noctalia_available && noctalia msg screenshot-region --freeze-screen --annotate; then
            exit 0
        fi
        screenshot_fallback region
        ;;
    screenshot-fullscreen)
        if noctalia_available && noctalia msg screenshot-fullscreen --no-annotate --no-save-to-file --copy-to-clipboard --no-pipe-to-command all; then
            exit 0
        fi
        screenshot_fallback fullscreen
        ;;
    screenshot-window)
        if noctalia_available && noctalia msg screenshot-window; then
            exit 0
        fi
        screenshot_fallback window
        ;;
    *)
        echo "Unknown shell action: $action" >&2
        echo "Usage: $0 {launcher|session|settings|clipboard|lock|wallpaper-random|wallpaper-picker|radial-launcher|translate|screenshot-region|screenshot-fullscreen|screenshot-window|restart}" >&2
        exit 1
        ;;
esac
