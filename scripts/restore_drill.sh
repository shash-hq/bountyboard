#!/usr/bin/env bash
# Prove a backup can be restored: decrypt, restore into a throwaway local database, check it.
#   scripts/restore_drill.sh backup.dump.age age-key.txt
# See docs/ops/backups.md for the tools needed. Arguments are passed to restore_drill.py.
set -euo pipefail
exec "${PYTHON:-python}" "$(dirname "$0")/restore_drill.py" "$@"
