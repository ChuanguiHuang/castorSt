#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."

compose_local() {
    sh scripts/compose.sh "$@"
}

mkdir -p backups/postgresql
partial=$(mktemp "backups/postgresql/castor_st_$(date -u +%Y%m%dT%H%M%SZ)_XXXXXX")
echo "Writing temporary backup to $partial"
compose_local exec -T postgres sh -ec '
    export PGPASSWORD="$(cat /run/secrets/pg_admin)"
    exec pg_dump -U castor_admin -d castor_st -Fc
' > "$partial"
compose_local exec -T postgres pg_restore --list < "$partial" > /dev/null
compose_local exec -T postgres pg_restore --file=/dev/null < "$partial"
mv "$partial" "$partial.dump"
echo "Verified archive: $partial.dump"
