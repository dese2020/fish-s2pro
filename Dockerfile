FROM wlsdml1114/engui_base_128_blackwell_13:1.2 AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    COMFYUI_PATH=/workspace/ComfyUI \
    HF_HOME=/workspace/hf_cache \
    HF_HUB_ENABLE_HF_TRANSFER=1

WORKDIR /workspace

# ---------------------------------------------------------------------------
# Dependencias del sistema
# ---------------------------------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
        git wget curl ffmpeg libsndfile1 build-essential \
    && rm -rf /var/lib/apt/lists/*

# ---------------------------------------------------------------------------
# ComfyUI (la imagen base no lo trae, lo instalamos desde cero)
# ---------------------------------------------------------------------------
RUN git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git ${COMFYUI_PATH}
WORKDIR ${COMFYUI_PATH}
RUN pip install --no-cache-dir -r requirements.txt

# ---------------------------------------------------------------------------
# Custom node: ComfyUI-FishAudioS2
# https://github.com/Saganaki22/ComfyUI-FishAudioS2
# ---------------------------------------------------------------------------
WORKDIR ${COMFYUI_PATH}/custom_nodes
RUN git clone --depth 1 https://github.com/Saganaki22/ComfyUI-FishAudioS2.git
WORKDIR ${COMFYUI_PATH}/custom_nodes/ComfyUI-FishAudioS2
RUN pip install --no-cache-dir -r requirements.txt

# Dependencias que el nodo instala "on first start" con --no-deps.
# Las precacheamos en build time para no pagar ese costo en cada cold start.
RUN pip install --no-cache-dir --no-deps \
        descript-audio-codec \
        "descript-audiotools>=0.7.2" && \
    pip install --no-cache-dir \
        flatten-dict importlib-resources julius randomname ffmpy argbind \
        "huggingface_hub[cli,hf_transfer]" \
        sageattention

# ---------------------------------------------------------------------------
# Modelo Fish Audio S2-Pro — full precision (bf16), 24GB+ VRAM
# https://huggingface.co/fishaudio/s2-pro
# ---------------------------------------------------------------------------
ARG FISH_MODEL_REPO=fishaudio/s2-pro
ARG FISH_MODEL_DIR=s2-pro
RUN mkdir -p ${COMFYUI_PATH}/models/fishaudioS2/${FISH_MODEL_DIR} && \
    huggingface-cli download ${FISH_MODEL_REPO} \
        --local-dir ${COMFYUI_PATH}/models/fishaudioS2/${FISH_MODEL_DIR}

# ---------------------------------------------------------------------------
# Handler de RunPod
# ---------------------------------------------------------------------------
WORKDIR /workspace
RUN pip install --no-cache-dir runpod requests soundfile --ignore-installed

COPY handler.py /workspace/handler.py
COPY comfy_runner.py /workspace/comfy_runner.py

CMD ["python3", "-u", "/workspace/handler.py"]
