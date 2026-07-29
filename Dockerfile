FROM wlsdml1114/engui_base_128_blackwell_13:1.2 AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_ENABLE_HF_TRANSFER=1 \
    COMFYUI_PATH=/workspace/ComfyUI

# ---------------------------------------------------------------------------
# 0. Sanity check: confirm what the base image already ships (python/torch/cuda)
#    This just prints to the build log so you can verify assumptions before
#    the heavier layers run. It does not fail the build.
# ---------------------------------------------------------------------------
RUN python3 --version && \
    (python3 -c "import torch; print('torch:', torch.__version__, '| cuda:', torch.version.cuda, '| is_available:', torch.cuda.is_available())" || \
     echo "WARNING: torch not importable in base image yet - will rely on ComfyUI/node requirements to provide it")

# ---------------------------------------------------------------------------
# 1. System dependencies
# ---------------------------------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        wget \
        ffmpeg \
        libsndfile1 \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# ---------------------------------------------------------------------------
# 2. ComfyUI
# ---------------------------------------------------------------------------
RUN git clone --depth=1 https://github.com/comfyanonymous/ComfyUI.git ${COMFYUI_PATH}

WORKDIR ${COMFYUI_PATH}

# IMPORTANT: the base image already ships a torch build matched to its CUDA
# stack (Blackwell/cu13). We strip torch/torchvision/torchaudio out of
# ComfyUI's requirements so pip doesn't try to "resolve" and downgrade/replace
# the preinstalled GPU-matched build.
RUN grep -viE "^torch(vision|audio)?(=|>|<|$)" requirements.txt > requirements.notorch.txt \
    && pip install --no-cache-dir -r requirements.notorch.txt

# ---------------------------------------------------------------------------
# 3. ComfyUI-FishAudioS2 custom node
# ---------------------------------------------------------------------------
WORKDIR ${COMFYUI_PATH}/custom_nodes
RUN git clone --depth=1 https://github.com/Saganaki22/ComfyUI-FishAudioS2.git

WORKDIR ${COMFYUI_PATH}/custom_nodes/ComfyUI-FishAudioS2
RUN grep -viE "^torch(vision|audio)?(=|>|<|$)" requirements.txt > requirements.notorch.txt \
    && pip install --no-cache-dir -r requirements.notorch.txt

# The node normally auto-installs these two at ComfyUI startup with --no-deps
# (see project README). We do it at build time instead so the final image is
# ready to run immediately with no first-run installation delay.
RUN pip install --no-cache-dir --no-deps \
        descript-audio-codec \
        "descript-audiotools>=0.7.2" \
    && pip install --no-cache-dir \
        flatten-dict \
        importlib-resources \
        julius \
        randomname \
        ffmpy \
        argbind

# Optional but recommended on Ada/Blackwell for speed (node supports sage_attention)
RUN pip install --no-cache-dir sageattention || \
    echo "sageattention build failed - the node will fall back to sdpa/auto attention"

# ---------------------------------------------------------------------------
# 4. Pre-download the Fish Audio S2 model weights with `hf download`
#    (fp8 variant: fits 20GB+ Ada/Blackwell GPUs, matches this base image)
# ---------------------------------------------------------------------------
RUN pip install --no-cache-dir -U "huggingface_hub[cli,hf_transfer]"

ARG FISH_MODEL_VARIANT=fp8
RUN mkdir -p ${COMFYUI_PATH}/models/fishaudioS2 && \
    if [ "$FISH_MODEL_VARIANT" = "fp8" ]; then \
        hf download drbaph/s2-pro-fp8 --local-dir ${COMFYUI_PATH}/models/fishaudioS2/s2-pro-fp8 ; \
    else \
        hf download fishaudio/s2-pro --local-dir ${COMFYUI_PATH}/models/fishaudioS2/s2-pro ; \
    fi

# ---------------------------------------------------------------------------
# 5. RunPod serverless SDK + worker files
# ---------------------------------------------------------------------------
RUN pip install --no-cache-dir runpod requests websocket-client

WORKDIR /workspace
COPY handler.py /workspace/handler.py
COPY start.sh /workspace/start.sh
COPY workflow_api.json /workspace/workflow_api.json
RUN chmod +x /workspace/start.sh

# Where the handler will drop uploaded reference-audio files before running
# the workflow, and where ComfyUI writes generated output.
RUN mkdir -p ${COMFYUI_PATH}/input ${COMFYUI_PATH}/output

CMD ["/workspace/start.sh"]
