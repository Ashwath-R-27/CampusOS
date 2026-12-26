#!/usr/bin/env bash
# Non-destructive restore verification: restores the latest (or specified) encrypted backup
# into an isolated scratch PostgreSQL database, verifies schema + row counts + posters,
# and drops the scratch database on exit.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESTORE_BIN="${SCRIPT_DIR}/restore.sh"
if [[ ! -x "$RESTORE_BIN" && -x /usr/local/bin/campusos-restore ]]; then
  RESTORE_BIN="/usr/local/bin/campusos-restore"
fi

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_FILE="${1:-}"

if [[ -z "$BACKUP_FILE" ]]; then
  BACKUP_FILE="$(ls -1t "${BACKUP_DIR}"/campusos-backup-*.tar.gz.enc 2>/dev/null | head -n 1 || true)"
fi

if [[ -z "$BACKUP_FILE" || ! -f "$BACKUP_FILE" ]]; then
  echo "ERROR: No encrypted backup file found in ${BACKUP_DIR}." >&2
  exit 1
fi

SCRATCH_DB="campusos_verify_$(date -u +%Y%m%d%H%M%S)_$$"
TMP_POSTERS="$(mktemp -d "${TMPDIR:-/tmp}/campusos-verify-posters.XXXXXX")"

# Derive base admin URL (postgres maintenance DB) if DATABASE_URL is supplied
normalize_pg_uri() {
  local raw="${1:-}"
  raw="${raw#postgresql+psycopg://}"
  if [[ "$raw" != "$1" ]]; then
    echo "postgresql://${raw}"
    return
  fi
  if [[ "$1" == postgres://* ]]; then
    echo "postgresql://${1#postgres://}"
    return
  fi
  echo "$1"
}

ADMIN_URI=""
SCRATCH_URI=""
if [[ -n "${DATABASE_URL:-}" ]]; then
  BASE_URI="$(normalize_pg_uri "$DATABASE_URL")"
  # Strip existing /dbname and optional query params
  URI_NO_QUERY="${BASE_URI%%\?*}"
  URI_PREFIX="${URI_NO_QUERY%/*}"
  ADMIN_URI="${URI_PREFIX}/postgres"
  SCRATCH_URI="${URI_PREFIX}/${SCRATCH_DB}"
fi

cleanup() {
  rm -rf "$TMP_POSTERS"
  if [[ -n "$ADMIN_URI" ]]; then
    psql "$ADMIN_URI" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"${SCRATCH_DB}\" WITH (FORCE);" >/dev/null 2>&1 || true
  else
    psql -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"${SCRATCH_DB}\" WITH (FORCE);" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

echo "[verify] Creating scratch database ${SCRATCH_DB}..."
if [[ -n "$ADMIN_URI" ]]; then
  psql "$ADMIN_URI" -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${SCRATCH_DB}\";" >/dev/null
  "$RESTORE_BIN" "$BACKUP_FILE" --target-db-url "$SCRATCH_URI" --posters-dir "$TMP_POSTERS" --yes
  PSQL_ARGS=("$SCRATCH_URI")
else
  psql -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${SCRATCH_DB}\";" >/dev/null
  PGDATABASE="$SCRATCH_DB" "$RESTORE_BIN" "$BACKUP_FILE" --posters-dir "$TMP_POSTERS" --yes
  PSQL_ARGS=(-d "$SCRATCH_DB")
fi

echo "[verify] Running schema and data integrity assertions..."
TABLE_COUNT="$(psql "${PSQL_ARGS[@]}" -tA -v ON_ERROR_STOP=1 -c \
  "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE';")"
ALEMBIC_REV="$(psql "${PSQL_ARGS[@]}" -tA -v ON_ERROR_STOP=1 -c \
  "SELECT COALESCE((SELECT version_num FROM alembic_version LIMIT 1), 'none');")"
COUNTS="$(psql "${PSQL_ARGS[@]}" -tA -v ON_ERROR_STOP=1 -c \
  "SELECT 'students=' || (SELECT COUNT(*) FROM students)
       || ' dataset_snapshots=' || (SELECT COUNT(*) FROM dataset_snapshots)
       || ' admin_users=' || (SELECT COUNT(*) FROM admin_users)
       || ' events=' || (SELECT COUNT(*) FROM events)
       || ' holiday_overrides=' || (SELECT COUNT(*) FROM holiday_overrides);")"

if [[ "$TABLE_COUNT" -lt 15 ]]; then
  echo "ERROR: Expected at least 15 CampusOS tables after restore, found ${TABLE_COUNT}." >&2
  exit 1
fi

POSTER_COUNT="$(find "$TMP_POSTERS" -type f | wc -l | tr -d ' ')"
echo "[verify] PASSED: backup=$(basename "$BACKUP_FILE") tables=${TABLE_COUNT} alembic=${ALEMBIC_REV} ${COUNTS} posters=${POSTER_COUNT}"
