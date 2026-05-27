#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# backup.sh — Daily PostgreSQL backup with S3 upload & local retention
# Add to crontab:  0 2 * * * /opt/app/scripts/backup.sh >> /var/log/backup.log 2>&1
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

BACKUP_DIR="/opt/backups/postgres"
RETENTION_DAYS=7
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="${BACKUP_DIR}/db_${TIMESTAMP}.sql.gz"

# Load env
source /opt/app/.env

echo "[$TIMESTAMP] Starting backup..."

mkdir -p "$BACKUP_DIR"

# Dump via running container
docker exec prod_db pg_dump \
  -U "${POSTGRES_USER}" \
  "${POSTGRES_DB}" \
  | gzip > "$BACKUP_FILE"

echo "[$TIMESTAMP] Backup written: $BACKUP_FILE ($(du -sh "$BACKUP_FILE" | cut -f1))"

# ── Optional: upload to S3 ────────────────────────────────────────────────────
if [ -n "${S3_BUCKET:-}" ]; then
    aws s3 cp "$BACKUP_FILE" "s3://${S3_BUCKET}/postgres/$(basename "$BACKUP_FILE")" \
        && echo "[$TIMESTAMP] Uploaded to S3"
fi

# ── Prune old local backups ───────────────────────────────────────────────────
find "$BACKUP_DIR" -name "*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "[$TIMESTAMP] Pruned backups older than ${RETENTION_DAYS} days"

echo "[$TIMESTAMP] Backup complete ✅"
