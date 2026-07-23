FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1
ENV HF_HOME=/models/hf_cache

# --- Dependencias del sistema ---
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3.11 python3.11-venv python3-pip git curl \
    build-essential gcc \
    libportaudio2 portaudio19-dev libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN ln -sf /usr/bin/python3.11 /usr/bin/python

WORKDIR /app

# --- Fish-Speech (motor de inferencia nativo, SGLang-based) ---
RUN pip install --no-cache-dir --upgrade pip
RUN git clone --depth 1 https://github.com/fishaudio/fish-speech.git /app/fish-speech
WORKDIR /app/fish-speech
RUN pip install --no-cache-dir -e .

# --- Dependencias propias del worker ---
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# --- Descarga de checkpoints de fishaudio/s2-pro en build time ---
# (si preferís descargarlos en runtime para imagenes mas livianas, mover esto a start.sh)
RUN mkdir -p /app/checkpoints/s2-pro && \
    python -c "from huggingface_hub import snapshot_download; \
    snapshot_download(repo_id='fishaudio/s2-pro', local_dir='/app/checkpoints/s2-pro')"

COPY start.sh /app/start.sh
COPY handler.py /app/handler.py
RUN chmod +x /app/start.sh

ENV FISH_API_HOST=127.0.0.1
ENV FISH_API_PORT=8080
ENV FISH_CHECKPOINT_PATH=/app/checkpoints/s2-pro

CMD ["/app/start.sh"]
