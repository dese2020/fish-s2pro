#!/bin/bash
set -e

echo "[start.sh] Lanzando servidor interno de Fish-Speech (S2-Pro)..."

cd /app/fish-speech

python tools/api_server.py \
    --listen "${FISH_API_HOST}:${FISH_API_PORT}" \
    --llama-checkpoint-path "${FISH_CHECKPOINT_PATH}" \
    --decoder-checkpoint-path "${FISH_CHECKPOINT_PATH}/firefly-gan-vq-fsq-8x1024-21hz-generator.pth" \
    --decoder-config-name firefly_gan_vq \
    --compile \
    > /app/fish_api.log 2>&1 &

FISH_PID=$!
echo "[start.sh] PID del servidor Fish-Speech: ${FISH_PID}"

echo "[start.sh] Esperando healthcheck en http://${FISH_API_HOST}:${FISH_API_PORT} ..."
for i in $(seq 1 120); do
    if curl -s -o /dev/null "http://${FISH_API_HOST}:${FISH_API_PORT}/v1/health"; then
        echo "[start.sh] Servidor Fish-Speech listo."
        break
    fi
    if ! kill -0 "$FISH_PID" 2>/dev/null; then
        echo "[start.sh] ERROR: el servidor Fish-Speech murió. Log:"
        cat /app/fish_api.log
        exit 1
    fi
    sleep 2
done

echo "[start.sh] Iniciando handler de RunPod..."
cd /app
exec python handler.py
