#!/usr/bin/env bash
# Запуск T-Pro 2.0 в vLLM с OpenAI-совместимым API. Запускать на машине с GPU NVIDIA.
#
#   ./serve_tpro.sh                          # FP8, один GPU (H100 / L40S / RTX 6000 Ada)
#   MODEL=t-tech/T-pro-it-2.0-AWQ ./serve_tpro.sh   # A100, A10, RTX 4090 / 3090
#   MODEL=t-tech/T-pro-it-2.0 TP=2 ./serve_tpro.sh  # полные веса bf16 на двух GPU
#   API_KEY=секрет ./serve_tpro.sh           # закрыть сервер ключом
set -euo pipefail

MODEL="${MODEL:-t-tech/T-pro-it-2.0-FP8}"
PORT="${PORT:-8000}"
TP="${TP:-1}"
MAX_LEN="${MAX_LEN:-8192}"
API_KEY="${API_KEY:-}"

args=(serve "$MODEL"
  --served-model-name t-tech/T-pro-it-2.0   # приложение всегда шлёт это имя, вариант весов не важен
  --host 0.0.0.0 --port "$PORT"
  --tensor-parallel-size "$TP"
  --max-model-len "$MAX_LEN"
  --gpu-memory-utilization 0.92
  --reasoning-parser qwen3)                  # рассуждения отделяются от ответа; приложение их выключает
[ -n "$API_KEY" ] && args+=(--api-key "$API_KEY")

exec vllm "${args[@]}"
