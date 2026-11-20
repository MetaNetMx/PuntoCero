#!/bin/sh
set -eu

: "${PUBLIC_BASE_URL:?Configura la dirección HTTPS del mostrador}"
: "${SUPABASE_URL:?Configura el URL del proyecto Supabase}"
: "${SUPABASE_PUBLISHABLE_KEY:?Configura la llave publicable de Supabase}"
: "${DATABASE_URL:?Configura la conexión PostgreSQL de PuntoCero}"

exec python -m uvicorn app:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log
