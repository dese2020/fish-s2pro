#!/usr/bin/env bash
set -e

COMFYUI_PATH="${COMFYUI_PATH:-/workspace/ComfyUI}"
COMFY_PORT="${COMFY_PORT:-8188}"

echo "[start.sh] Launching ComfyUI on port ${COMFY_PORT} ..."
cd "${COMFYUI_PATH}"
python3 main.py --listen 127.0.0.1 --port "${COMFY_PORT}" --disable-auto-launch > /workspace/comfyui.log 2>&1 &
COMFY_PID=$!

echo "[start.sh] Waiting for ComfyUI to become ready (pid ${COMFY_PID}) ..."
ATTEMPTS=0
MAX_ATTEMPTS=180   # ~15 min max, model load + node import can take a while on first boot
until curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${COMFY_PORT}/system_stats" | grep -q "200"; do
    ATTEMPTS=$((ATTEMPTS+1))
    if [ "$ATTEMPTS" -ge "$MAX_ATTEMPTS" ]; then
        echo "[start.sh] ComfyUI did not become ready in time. Last log lines:"
        tail -n 100 /workspace/comfyui.log
        exit 1
    fi
    if ! kill -0 "$COMFY_PID" 2>/dev/null; then
        echo "[start.sh] ComfyUI process died. Log:"
        tail -n 200 /workspace/comfyui.log
        exit 1
    fi
    sleep 5
done

echo "[start.sh] ComfyUI is ready. Starting RunPod handler ..."
cd /workspace
exec python3 -u handler.py
