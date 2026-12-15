#!/bin/sh
# Use the same local Docker engine for service management, dumps and restores.
set -eu
cd "$(dirname "$0")/.."
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH

set -- compose -p castor-st -f "$PWD/compose.yaml" "$@"
case "$(uname -s)" in
    Darwin) exec docker --context orbstack "$@" ;;
    Linux)
        runtime=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
        exec docker --host "unix://$runtime/docker.sock" "$@"
        ;;
    *) echo "castor_st 仅支持 macOS 和 Linux。" >&2; exit 1 ;;
esac
