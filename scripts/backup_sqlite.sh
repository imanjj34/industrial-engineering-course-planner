#!/usr/bin/env bash
set -Eeuo pipefail

database_file=${DATABASE_FILE:-/var/lib/selection-app/app.db}
backup_dir=${BACKUP_DIR:-/var/backups/selection-app}
temporary_file=

if [[ ! -f "$database_file" ]]; then
    printf 'SQLite database not found: %s\n' "$database_file" >&2
    exit 1
fi

if ! command -v sqlite3 >/dev/null 2>&1; then
    printf 'sqlite3 is required to create backups.\n' >&2
    exit 1
fi

install -d -m 0700 -- "$backup_dir"
temporary_file=$(mktemp "$backup_dir/.selection-app-backup.XXXXXXXX")
trap '[[ -z "$temporary_file" ]] || rm -f -- "$temporary_file"' EXIT

sqlite3 "$database_file" ".backup '$temporary_file'"
integrity=$(sqlite3 "$temporary_file" 'PRAGMA integrity_check;')
if [[ "$integrity" != "ok" ]]; then
    printf 'SQLite backup integrity check failed: %s\n' "$integrity" >&2
    exit 1
fi

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
backup_file="$backup_dir/selection-app-$timestamp.sqlite3"
mv -- "$temporary_file" "$backup_file"
temporary_file=

while IFS= read -r old_backup; do
    [[ -z "$old_backup" ]] || rm -f -- "$backup_dir/$old_backup"
done < <(
    find "$backup_dir" -maxdepth 1 -type f -name 'selection-app-*.sqlite3' \
        -printf '%f\n' | sort -r | tail -n +15
)

printf 'SQLite backup created and verified: %s\n' "$backup_file"
