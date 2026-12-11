#!/usr/bin/env bash
# Пробрасывает API бэкенда (контейнер bond-agent-api на сервере, 127.0.0.1:8090) на этот Mac.
# После запуска приложение в симуляторе ходит на http://127.0.0.1:8090 как на локальный сервер.
#   ./tools/backend_tunnel.sh root@your-server
set -euo pipefail
HOST="${1:-${HOST:?Укажите user@host сервера с бэкендом}}"
PORT="${PORT:-8090}"
echo "Туннель 127.0.0.1:${PORT} → ${HOST}:${PORT}. Ctrl+C — закрыть."
exec ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -L "127.0.0.1:${PORT}:127.0.0.1:${PORT}" "$HOST"
