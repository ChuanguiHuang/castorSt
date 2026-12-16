#!/bin/sh
# Use the same local Docker engine for service management, dumps and restores.
set -eu
cd "$(dirname "$0")/.."
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH

case "$(uname -s)" in
    Darwin) flag=--context; endpoint=orbstack ;;
    Linux)
        runtime=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
        flag=--host
        endpoint="unix://$runtime/docker.sock"
        ;;
    *) echo "castor_st 仅支持 macOS 和 Linux。" >&2; exit 1 ;;
esac

# A fresh news-only installation can start before the optional market stack.
if [ -f "$PWD/.secrets/ths_reader" ] &&
    docker "$flag" "$endpoint" network inspect castor-st-market_default >/dev/null 2>&1; then
    set -- -f "$PWD/compose.market-web.yaml" "$@"
fi
exec docker "$flag" "$endpoint" compose -p castor-st -f "$PWD/compose.yaml" "$@"
