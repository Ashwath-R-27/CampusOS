#!/usr/bin/env bash
# Creates a timestamped, AES-256-CBC (PBKDF2-HMAC-SHA256, 600k iterations) encrypted
# backup of Neon / PostgreSQL (including event posters & photos stored in PostgreSQL)
# with inner & outer SHA-256 integrity manifests.
set -euo pipefail
umask 077

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
POSTERS_DIR="${POSTERS_DIR:-}"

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

compute_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$@"
  else
    shasum -a 256 "$@"
  fi
}

PG_URI=""
if [[ -n "${DATABASE_URL:-}" ]]; then
  PG_URI="$(normalize_pg_uri "$DATABASE_URL")"
fi

mkdir -p "$BACKUP_DIR"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE_NAME="campusos-backup-${TIMESTAMP}.tar.gz.enc"
OUT_FILE="${BACKUP_DIR}/${ARCHIVE_NAME}"

TMPDIR_WORK="$(mktemp -d "${TMPDIR:-/tmp}/campusos-backup.XXXXXX")"
cleanup() {
  rm -rf "$TMPDIR_WORK"
}
trap cleanup EXIT

echo "[backup] Starting encrypted PostgreSQL + posters backup (${TIMESTAMP})..."

if [[ -n "$PG_URI" ]]; then
  pg_dump \
    --format=custom \
    --compress=6 \
    --no-owner \
    --no-privileges \
    --file="${TMPDIR_WORK}/database.dump" \
    "$PG_URI"
else
  pg_dump \
    --format=custom \
    --compress=6 \
    --no-owner \
    --no-privileges \
    --file="${TMPDIR_WORK}/database.dump"
fi

if [[ -n "$POSTERS_DIR" && -d "$POSTERS_DIR" ]]; then
  tar -czf "${TMPDIR_WORK}/posters.tar.gz" -C "$POSTERS_DIR" .
else
  mkdir -p "${TMPDIR_WORK}/empty_posters"
  tar -czf "${TMPDIR_WORK}/posters.tar.gz" -C "${TMPDIR_WORK}/empty_posters" .
fi

cat > "${TMPDIR_WORK}/metadata.txt" <<EOF
format_version=1
created_at_utc=${TIMESTAMP}
pg_dump_version=$(pg_dump --version)
posters_included=$([[ -n "$POSTERS_DIR" && -d "$POSTERS_DIR" ]] && echo "yes" || echo "no")
EOF

(
  cd "$TMPDIR_WORK"
  compute_sha256 database.dump posters.tar.gz metadata.txt > manifest.sha256
  tar -czf bundle.tar.gz database.dump posters.tar.gz metadata.txt manifest.sha256
)

openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt \
  -in "${TMPDIR_WORK}/bundle.tar.gz" \
  -out "${OUT_FILE}.tmp" \
  -pass env:BACKUP_ENCRYPTION_KEY

chmod 600 "${OUT_FILE}.tmp"
mv "${OUT_FILE}.tmp" "${OUT_FILE}"

(
  cd "$BACKUP_DIR"
  compute_sha256 "${ARCHIVE_NAME}" > "${ARCHIVE_NAME}.sha256"
  chmod 600 "${ARCHIVE_NAME}.sha256"
)

if [[ "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ && "$BACKUP_RETENTION_DAYS" -gt 0 ]]; then
  find "$BACKUP_DIR" -maxdepth 1 -type f \
    \( -name 'campusos-backup-*.tar.gz.enc' -o -name 'campusos-backup-*.tar.gz.enc.sha256' \) \
    -mtime "+${BACKUP_RETENTION_DAYS}" -delete
fi

SIZE_BYTES="$(wc -c < "$OUT_FILE" | tr -d ' ')"
echo "[backup] Completed: ${OUT_FILE} (${SIZE_BYTES} bytes, retention=${BACKUP_RETENTION_DAYS}d)"
