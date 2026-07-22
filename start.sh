#!/usr/bin/env bash
set -e

echo "[start.sh] Levantando servidor vLLM-Omni (fishaudio/s2-pro)..."

# Levanta el server OpenAI-compatible en background
vllm serve /app/checkpoints/s2-pro \
    --served-model-name fishaudio/s2-pro \
    --omni \
    --host "${VLLM_OMNI_HOST}" \
    --port "${VLLM_OMNI_PORT}" \
    > /app/vllm_omni.log 2>&1 &

VLLM_PID=$!

# Espera a que el servidor esté listo antes de aceptar jobs de RunPod
echo "[start.sh] Esperando a que el servidor responda en :${VLLM_OMNI_PORT}..."
for i in $(seq 1 120); do
    if curl -s -o /dev/null "http://${VLLM_OMNI_HOST}:${VLLM_OMNI_PORT}/health"; then
        echo "[start.sh] Servidor vLLM-Omni listo."
        break
    fi
    if ! kill -0 "$VLLM_PID" 2>/dev/null; then
        echo "[start.sh] ERROR: el proceso vLLM-Omni murió. Ver log:"
        cat /app/vllm_omni.log
        exit 1
    fi
    sleep 2
done

echo "[start.sh] Iniciando handler de RunPod..."
exec python3 -u /app/handler.py
