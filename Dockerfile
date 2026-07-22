# =========================================================
# RunPod Serverless - fishaudio/s2-pro (TTS) via vLLM-Omni
# =========================================================
FROM vllm/vllm-omni:v0.22.0

WORKDIR /app

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/runpod-volume/hf-cache \
    HF_HUB_ENABLE_HF_TRANSFER=1 \
    VLLM_OMNI_HOST=127.0.0.1 \
    VLLM_OMNI_PORT=8091

# --- Dependencias de sistema requeridas por fish-speech / pyaudio ---
RUN apt-get update && apt-get install -y --no-install-recommends \
        libportaudio2 \
        portaudio19-dev \
        libsox-dev \
        ffmpeg \
        curl \
    && rm -rf /var/lib/apt/lists/*

# --- Dependencias Python ---
# fish-speech: paquete del modelo (codec DAC, dual-AR, etc.)
# runpod: SDK para el handler serverless
# hf_transfer: descargas más rápidas del modelo
RUN pip install --no-cache-dir \
        fish-speech \
        runpod \
        hf_transfer \
        requests

# --- Pre-descarga del modelo dentro de la imagen (evita cold start lento) ---
# Si preferís no "hornear" el modelo en la imagen (pesa ~12GB), comentá esta
# línea y montá un Network Volume en RunPod con el modelo ya descargado en
# /runpod-volume/hf-cache, seteando HF_HOME a esa ruta (ya seteado arriba).
RUN python3 -c "from huggingface_hub import snapshot_download; \
    snapshot_download(repo_id='fishaudio/s2-pro', local_dir='/app/checkpoints/s2-pro')"

COPY handler.py /app/handler.py
COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh

# El handler levanta el servidor vLLM-Omni internamente y luego
# escucha jobs de RunPod, reenviando cada request al servidor local.
CMD ["/app/start.sh"]
