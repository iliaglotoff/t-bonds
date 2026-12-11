#!/usr/bin/env bash
# Пробрасывает vLLM с GPU-сервера на этот Mac: приложение в симуляторе ходит на http://localhost:8011/v1.
# Порт 8011, потому что 8000–8006 на этом Mac заняты другими сервисами в Docker.
#   ./tunnel.sh user@gpu-host            # vLLM на порту 8000 сервера
#   REMOTE_PORT=8080 ./tunnel.sh user@gpu-host
#   BIND=0.0.0.0 ./tunnel.sh user@gpu-host   # для реального iPhone
set -euo pipefail
HOST="${1:?Укажите user@host GPU-сервера}"
LOCAL_PORT="${LOCAL_PORT:-8011}"
REMOTE_PORT="${REMOTE_PORT:-8000}"
BIND="${BIND:-localhost}"   # BIND=0.0.0.0 — чтобы до туннеля достучался iPhone в той же Wi-Fi сети
echo "localhost:${LOCAL_PORT} → ${HOST}:${REMOTE_PORT}. Ctrl+C — остановить."
exec ssh -N -o ServerAliveInterval=30 -L "${BIND}:${LOCAL_PORT}:localhost:${REMOTE_PORT}" "$HOST"
