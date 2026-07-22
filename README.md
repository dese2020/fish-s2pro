# fishaudio/s2-pro en RunPod Serverless + Bot de Telegram

## 1. Build & push de la imagen

```bash
docker build -t tu-usuario/fish-s2pro-runpod:latest .
docker push tu-usuario/fish-s2pro-runpod:latest
```

Notas:
- La imagen base `vllm/vllm-omni:v0.22.0` ya trae vLLM-Omni compilado con soporte
  para el codec DAC que usa Fish Speech.
- El Dockerfile descarga el modelo (~12 GB) DENTRO de la imagen para evitar cold
  starts largos. Si preferís una imagen liviana, comentá esa línea `RUN python3 -c
  "from huggingface_hub import snapshot_download..."` y usá en su lugar un
  **Network Volume** de RunPod montado en `/runpod-volume`, con `HF_HOME` apuntando
  ahí (ya está seteado en el Dockerfile).

## 2. Crear el endpoint Serverless en RunPod

1. Andá a RunPod → Serverless → New Endpoint.
2. Seleccioná tu imagen de Docker Hub (o registry privado).
3. GPU recomendada: al menos 24GB VRAM (ej. RTX 4090 / A5000) para S2 Pro con
   buena latencia. Podés probar con menos VRAM pero puede ser más lento.
4. Container Disk: ≥25GB si horneaste el modelo en la imagen.
5. Copiá el **Endpoint ID** y tu **API Key** — los vas a necesitar en el bot.

## 3. Probar el endpoint manualmente

```bash
curl -X POST https://api.runpod.ai/v2/<ENDPOINT_ID>/runsync \
  -H "Authorization: Bearer <RUNPOD_API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{
    "input": {
      "text": "Hola [excited] esto es una prueba de fish audio!",
      "response_format": "wav"
    }
  }'
```

La respuesta trae `output.audio_base64` con el audio codificado.

## 4. Levantar el bot de Telegram

```bash
cd telegram_bot
pip install -r requirements.txt
cp .env.example .env   # completar con tus datos
python bot.py
```

## Features del bot

- `/voz <texto>` — TTS simple, soporta tags inline: `[whisper]`, `[excited]`,
  `[angry]`, `[singing]`, etc.
- `/clonar` — flujo guiado: mandás un audio de referencia, la transcripción de
  ese audio, y el texto final. El bot llama al endpoint con `ref_audio_url` +
  `ref_text` para clonar la voz.
- `/tags` — lista de tags soportados.

## Limitaciones conocidas (upstream, vLLM-Omni / Fish Speech)

- Hay reportes de audio truncado en generaciones largas y de tags de emoción
  que a veces no se aplican (ver issues #2248 y #2552 del repo vllm-omni).
- Sin voice cloning, cada request puede generar una voz "default" distinta
  (no hay consistencia garantizada de timbre entre llamadas).
- Prefix caching desactivado recomendado en algunos setups por bugs de audio
  vacío en ciertas versiones.

Recomendación: testeá bien con tus propios textos/idiomas antes de escalar a
producción real, y fijate la versión de `vllm-omni` / `fish-speech` que uses
(las APIs se están estabilizando todavía).
