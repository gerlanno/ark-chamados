#!/bin/sh
set -e

DATA_DIR="${ARK_DATA_DIR:-/app/data}"
PORT="${PORT:-8472}"
mkdir -p "$DATA_DIR" "$DATA_DIR/media" "$DATA_DIR/backups"

python manage.py migrate --noinput
python manage.py ensure_admin

exec gunicorn config.wsgi:application \
    --bind "0.0.0.0:${PORT}" \
    --workers "${GUNICORN_WORKERS:-2}" \
    --threads "${GUNICORN_THREADS:-4}" \
    --timeout 60 \
    --access-logfile - \
    --error-logfile -
