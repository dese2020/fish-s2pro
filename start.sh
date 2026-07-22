#!/usr/bin/env bash
set -e

log() {
    echo "[start.sh $(date '+%Y-%m-%d %H:%M:%S')] $*"
}

log "=== Iniciando contenedor fishaudio/s2-pro ==="

# ---------------------------------------------------------------------
# 1. Diagnóstico de GPU / CUDA / driver ANTES de levantar nada
# ---------------------------------------------------------------------
log "--- Diagnóstico de GPU ---"
if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi || log "WARNING: nvidia-smi devolvió error (ver arriba)."
    log "Driver / CUDA runtime detectados por nvidia-smi:"
    nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv,noheader || true
else
    log "WARNING: nvidia-smi no está disponible en el contenedor."
fi

log "--- Verificación de PyTorch + CUDA ---"
python3 -c "
import sys
try:
    import torch
    print(f'[torch] version: {torch.__version__}')
    print(f'[torch] CUDA disponible: {torch.cuda.is_available()}')
    if torch.cuda.is_available():
        print(f'[torch] CUDA version (compilado): {torch.version.cuda}')
        print(f'[torch] Dispositivos: {torch.cuda.device_count()}')
        print(f'[torch] GPU 0: {torch.cuda.get_device_name(0)}')
    else:
        print('[torch] ERROR: CUDA no disponible. Revisar driver del host / imagen.')
        sys.exit(1)
except Exception as e:
    print(f'[torch] ERROR al inicializar CUDA: {e}')
    sys.exit(1)
" || {
    log "ERROR CRÍTICO: PyTorch no puede inicializar CUDA. Verificá:"
    log "  1) Que la GPU asignada por RunPod tenga driver compatible con la imagen."
    log "  2) Que el 'Error 804' (forward compatibility) no esté presente (ver logs previos)."
    log "  3) Probá otro tipo de GPU/datacenter en el template de RunPod."
    exit 1
}

log "--- Variables de entorno relevantes ---"
log "VLLM_OMNI_HOST=${VLLM_OMNI_HOST}  VLLM_OMNI_PORT=${VLLM_OMNI_PORT}"
log "HF_HOME=${HF_HOME}"

# ---------------------------------------------------------------------
# 2. Levantar vLLM-Omni con logging detallado
# ---------------------------------------------------------------------
log "Levantando servidor vLLM-Omni (fishaudio/s2-pro)..."
log "Comando: vllm serve /app/checkpoints/s2-pro --served-model-name fishaudio/s2-pro --omni --host ${VLLM_OMNI_HOST} --port ${VLLM_OMNI_PORT}"

VLLM_LOGGING_LEVEL=DEBUG \
vllm serve /app/checkpoints/s2-pro \
    --served-model-name fishaudio/s2-pro \
    --omni \
    --host "${VLLM_OMNI_HOST}" \
    --port "${VLLM_OMNI_PORT}" \
    > /app/vllm_omni.log 2>&1 &

VLLM_PID=$!
log "Proceso vLLM-Omni arrancado con PID ${VLLM_PID}. Log completo en /app/vllm_omni.log"

# ---------------------------------------------------------------------
# 3. Espera activa con trazas periódicas del progreso real
# ---------------------------------------------------------------------
log "Esperando a que el servidor responda en :${VLLM_OMNI_PORT}/health ..."

MAX_INTENTOS=120
for i in $(seq 1 $MAX_INTENTOS); do
    if curl -s -o /dev/null -w "%{http_code}" "http://${VLLM_OMNI_HOST}:${VLLM_OMNI_PORT}/health" | grep -q "200"; then
        log "✅ Servidor vLLM-Omni respondió OK en el intento ${i}."
        break
    fi

    if ! kill -0 "$VLLM_PID" 2>/dev/null; then
        log "❌ ERROR: el proceso vLLM-Omni murió durante el arranque (intento ${i}/${MAX_INTENTOS})."
        log "--- Diagnóstico de GPU al momento del fallo ---"
        nvidia-smi || true
        log "--- Últimas 100 líneas de /app/vllm_omni.log ---"
        tail -n 100 /app/vllm_omni.log
        log "--- Buscando errores conocidos en el log ---"
        grep -iE "error|traceback|cuda|oom|out of memory|forward compatibility" /app/vllm_omni.log | tail -n 30 || log "(sin coincidencias)"
        exit 1
    fi

    # Traza de progreso cada 5 intentos (~10s) mostrando qué está haciendo vLLM
    if [ $((i % 5)) -eq 0 ]; then
        log "... intento ${i}/${MAX_INTENTOS}, todavía esperando. Últimas líneas del log de vLLM-Omni:"
        tail -n 5 /app/vllm_omni.log | sed 's/^/    /'
    fi

    sleep 2
done

# Si se agotaron los intentos sin éxito ni muerte del proceso
if ! curl -s -o /dev/null "http://${VLLM_OMNI_HOST}:${VLLM_OMNI_PORT}/health"; then
    log "❌ ERROR: se agotaron los ${MAX_INTENTOS} intentos y el servidor nunca respondió OK."
    log "--- Últimas 150 líneas de /app/vllm_omni.log ---"
    tail -n 150 /app/vllm_omni.log
    kill "$VLLM_PID" 2>/dev/null || true
    exit 1
fi

log "Iniciando handler de RunPod..."
exec python3 -u /app/handler.py
