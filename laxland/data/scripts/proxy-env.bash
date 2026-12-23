#!/usr/bin/env bash
# Emit shared proxy environment KEY=VALUE pairs for Bash, Fish, and Zsh.
# Prints data only; callers apply variables to their own shell environment.
# Accepts a port or host:port (IPv6 as [address]:port); rejects credentials or URLs.

if (( $# > 1 )); then
    printf 'Usage: proxy on [port|host:port]\n' >&2
    exit 2
fi

# Validate address and port before printing so callers never apply partial state.
host=${PROXY_HOST:-127.0.0.1}
port=${PROXY_PORT:-7890}
address=${1:-$host:$port}
if [[ "$address" =~ ^[0-9]+$ ]]; then
    host=127.0.0.1
    port=$address
elif [[ "$address" =~ ^(\[[0-9a-fA-F:.%]+\]|[A-Za-z0-9._-]+):([0-9]+)$ ]]; then
    host=${BASH_REMATCH[1]}
    port=${BASH_REMATCH[2]}
else
    printf 'Invalid proxy address. Expected port or host:port.\n' >&2
    exit 2
fi
if (( ${#port} > 5 )) || (( 10#$port < 1 || 10#$port > 65535 )); then
    printf 'Invalid proxy port. Expected 1-65535.\n' >&2
    exit 2
fi
port=$((10#$port))

# Preserve existing bypass entries and ensure loopback targets stay direct.
# Prefer explicit PROXY_NO_PROXY, then lowercase no_proxy, then NO_PROXY.
bypass=${PROXY_NO_PROXY:-${no_proxy:-${NO_PROXY:-}}}
if [[ "$bypass" == *$'\n'* || "$bypass" == *$'\r'* ]]; then
    printf 'Invalid bypass list. Newlines are not allowed.\n' >&2
    exit 2
fi
for local_host in localhost 127.0.0.1 ::1; do
    case ",$bypass," in
        *",$local_host,"*) ;;
        *) bypass=${bypass:+$bypass,}$local_host ;;
    esac
done

# Use identical HTTP and SOCKS settings across shells; socks5h resolves DNS via proxy.
for name in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY; do
    printf '%s=http://%s:%s\n' "$name" "$host" "$port"
done
for name in all_proxy ALL_PROXY; do
    printf '%s=socks5h://%s:%s\n' "$name" "$host" "$port"
done
printf 'no_proxy=%s\nNO_PROXY=%s\n' "$bypass" "$bypass"
