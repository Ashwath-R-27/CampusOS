#!/usr/bin/env bash
# Verifies checksums, decrypts an encrypted CampusOS backup, and restores PostgreSQL + posters.
# Usage:
#   restore.sh <backup_file.tar.gz.enc> [--target-db-url <postgresql://...>] [--posters-dir <dir>] [--yes]
set -euo pipefail
umask 077

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <backup_file.tar.gz.enc> [--target-db-url <url>] [--posters-dir <dir>] [--yes]" >&2
  exit 1
fi

BACKUP_FILE="$1"
shift

TARGET_DB_URL="${DATABASE_URL:-}"
TARGET_POSTERS_DIR="${POSTERS_DIR:-}"
AUTO_YES="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target-db-url)
      TARGET_DB_URL="${2:-}"
      shift 2
      ;;
    --posters-dir)
      TARGET_POSTERS_DIR="${2:-}"
      shift 2
      ;;
    --yes)
      AUTO_YES="true"
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ ! -f "$BACKUP_FILE" ]]; then
  echo "ERROR: Backup file not found: $BACKUP_FILE" >&2
  exit 1
fi

if [[ -z "${BACKUP_ENCRYPTION_KEY:-}" || ${#BACKUP_ENCRYPTION_KEY} -lt 32 ]]; then
  echo "ERROR: BACKUP_ENCRYPTION_KEY must be set and at least 32 characters long." >&2
  exit 1
fi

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

verify_sha256_file() {
  local file="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c "$file" >/dev/null
  else
    shasum -a 256 -c "$file" >/dev/null
  fi
}

if [[ "$AUTO_YES" != "true" ]]; then
  echo "WARNING: This will replace database contents using ${BACKUP_FILE}."
  read -r -p "Type RESTORE to continue: " confirm
  if [[ "$confirm" != "RESTORE" ]]; then
    echo "Aborted."
    exit 1
  fi
fi

# Verify outer SHA-256 file if present
if [[ -f "${BACKUP_FILE}.sha256" ]]; then
  echo "[restore] Verifying outer SHA-256 checksum..."
  (
    cd "$(dirname "$BACKUP_FILE")"
    verify_sha256_file "$(basename "${BACKUP_FILE}.sha256")"
  )
fi

TMPDIR_WORK="$(mktemp -d "${TMPDIR:-/tmp}/campusos-restore.XXXXXX")"
cleanup() {
  rm -rf "$TMPDIR_WORK"
}
trap cleanup EXIT

echo "[restore] Decrypting backup archive..."
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 \
  -in "$BACKUP_FILE" \
  -out "${TMPDIR_WORK}/bundle.tar.gz" \
  -pass env:BACKUP_ENCRYPTION_KEY

mkdir -p "${TMPDIR_WORK}/extracted"
tar -xzf "${TMPDIR_WORK}/bundle.tar.gz" -C "${TMPDIR_WORK}/extracted"

echo "[restore] Verifying inner integrity manifest..."
(
  cd "${TMPDIR_WORK}/extracted"
  verify_sha256_file manifest.sha256
)

PG_URI=""
if [[ -n "$TARGET_DB_URL" ]]; then
  PG_URI="$(normalize_pg_uri "$TARGET_DB_URL")"
fi

echo "[restore] Restoring PostgreSQL database..."
if [[ -n "$PG_URI" ]]; then
  pg_restore \
    --clean \
    --if-exists \
    --no-owner \
    --no-privileges \
    --single-transaction \
    --dbname="$PG_URI" \
    "${TMPDIR_WORK}/extracted/database.dump"
else
  pg_restore \
    --clean \
    --if-exists \
    --no-owner \
    --no-privileges \
    --single-transaction \
    --dbname="${PGDATABASE:-campusos}" \
    "${TMPDIR_WORK}/extracted/database.dump"
fi

if [[ -n "$TARGET_POSTERS_DIR" ]]; then
  echo "[restore] Restoring posters into ${TARGET_POSTERS_DIR}..."
  mkdir -p "$TARGET_POSTERS_DIR"
  tar -xzf "${TMPDIR_WORK}/extracted/posters.tar.gz" -C "$TARGET_POSTERS_DIR"
fi

echo "[restore] Restore completed successfully."
cat "${TMPDIR_WORK}/extracted/metadata.txt"
