#!/usr/bin/env bash
# Dump the database and encrypt it, without the plain dump ever touching a disk.
#   BACKUP_DATABASE_URL=... BACKUP_AGE_RECIPIENT=age1... scripts/backup_dump.sh out.dump.age
# pg_dump must be at least the server's major version. Used by .github/workflows/backup.yml and CI.
set -euo pipefail
: "${BACKUP_DATABASE_URL:?is not set}" "${BACKUP_AGE_RECIPIENT:?is not set}"
out=${1:?usage: backup_dump.sh OUTPUT_FILE}
errors=$(mktemp)
staged="$out.partial"  # an existing OUTPUT_FILE is replaced only by a complete dump
trap 'rm -f "$errors" "$staged"' EXIT

if ! pg_dump --format=custom --schema=public --no-owner --no-privileges "$BACKUP_DATABASE_URL" 2>"$errors" \
    | age --recipient "$BACKUP_AGE_RECIPIENT" --output "$staged"; then
    # The logs of a public repository are public: keep the reason, drop hosts, users and addresses.
    echo "backup failed:" >&2
    sed -E 's/"[^"]*"/"..."/g; s/\([0-9a-fA-F.:]+\)/(...)/g; s#postgres(ql)?://[^[:space:]]+#postgres://...#g' "$errors" >&2
    exit 1
fi
test -s "$staged"
mv "$staged" "$out"
