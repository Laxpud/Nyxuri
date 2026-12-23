#!/usr/bin/env bash
# Display inherited proxy environment variables and optionally probe connectivity via curl.
# Shared by Bash, Fish, and Zsh so URLs, timeouts, and output stay consistent.

check_network=1
show_ip=0
for option in "$@"; do
    case "$option" in
        --no-check) check_network=0 ;;
        --ip) show_ip=1 ;;
        -h|--help)
            printf 'Usage: proxy status [--no-check] [--ip]\n'
            printf 'Check Google and GitHub by default; --ip also queries the public IP.\n'
            exit 0
            ;;
        *) printf 'Unknown option: %s\n' "$option" >&2; exit 2 ;;
    esac
done

# Show both lowercase and uppercase variables to surface casing mismatches.
# Redact userinfo in URLs so credentials are never echoed in status output.
printf '%s\n' 'Proxy environment:'
for name in http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY; do
    # Avoid [[ -v var ]] for Bash 3.2 compatibility; $name is from the fixed allowlist above.
    if eval "test -n \"\${$name+x}\""; then
        value=${!name}
        if [[ "$value" == *://*@* ]]; then
            value="${value%%://*}://***@${value##*@}"
        fi
        printf '  %s=%s\n' "$name" "${value:-[empty]}"
    else
        printf '  %s=[unset]\n' "$name"
    fi
done
if (( !check_network && !show_ip )); then
    exit 0
fi
if ! command -v curl >/dev/null 2>&1; then
    printf 'curl is required for network checks.\n' >&2
    exit 127
fi

# Probe endpoints using the inherited environment; HEAD avoids response bodies.
result=0
if (( check_network )); then
    printf '\n%s\n' 'Connectivity (current environment):'
    for url in https://www.google.com https://github.com; do
        metrics=$(curl --silent --output /dev/null --head \
            --connect-timeout 3 --max-time 6 \
            --write-out '%{http_code} %{time_total}' "$url")
        curl_status=$?
        read -r http_code seconds <<< "$metrics"
        if (( curl_status != 0 )); then
            case "$curl_status" in
                5|6) reason='DNS resolution failed' ;;
                7) reason='connection failed' ;;
                28) reason='request timed out' ;;
                35|51|58|60|77|83|90|91) reason='TLS or certificate error' ;;
                *) reason='transfer failed' ;;
            esac
            printf '  %s: %s (curl %s, %ss)\n' "$url" "$reason" "$curl_status" "${seconds:-0}"
            result=1
        elif [[ "$http_code" == [23][0-9][0-9] ]]; then
            printf '  %s: OK (HTTP %s, %ss)\n' "$url" "$http_code" "$seconds"
        else
            printf '  %s: server responded (HTTP %s, %ss)\n' "$url" "$http_code" "$seconds"
            result=1
        fi
    done
fi

# Public IP lookup is opt-in so default status checks do not hit external IP services.
if (( show_ip )); then
    public_ip=$(curl --silent --fail --connect-timeout 3 --max-time 6 https://api.ipify.org)
    curl_status=$?
    if (( curl_status == 0 )) && [[ -n "$public_ip" ]]; then
        printf '\nPublic IP (current environment): %s\n' "$public_ip"
    else
        printf '\nPublic IP lookup failed (curl %s).\n' "$curl_status"
        result=1
    fi
fi
exit "$result"
