#!/bin/sh
set -eu

: "${PUBLIC_BASE_URL:?Configura la dirección HTTPS del mostrador}"
: "${POS_ACCESS_PASSWORD:?Configura la contraseña del mostrador}"

if [ -n "${RAILWAY_ENVIRONMENT_ID:-}" ]; then
    if [ "${RAILWAY_VOLUME_MOUNT_PATH:-}" != /data ] || [ "$PUNTOCERO_DB_PATH" != /data/puntocero.sqlite3 ]; then
        echo 'Monta el volumen de Railway en /data para conservar las ventas.' >&2
        exit 1
    fi
fi

exec python -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"
