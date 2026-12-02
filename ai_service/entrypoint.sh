#!/bin/bash
set -e

echo "[ai_service] Running migrations..."
python manage.py migrate --noinput

echo "[ai_service] Ensuring Quran lexical index is synced..."
python manage.py sync_quran_index --skip-embeddings-if-unconfigured || true

echo "[ai_service] Starting Gunicorn..."
exec gunicorn ai_engine.wsgi:application --bind 0.0.0.0:8010 --workers "${GUNICORN_WORKERS:-2}" --timeout 120
