# Fish Audio S2 Pro Voice Clone — RunPod Serverless + Telegram Bot

## Estructura

```
fish-runpod-bot/
├── Dockerfile              # imagen del worker RunPod (GPU)
├── handler.py              # entrypoint serverless
├── comfy_runner.py         # ejecuta el nodo de ComfyUI embebido (sin server HTTP)
└── telegram_bot/
    ├── bot.py              # bot de Telegram (corre aparte, en CPU/VPS)
    └── requirements.txt
```

## 1. Build & push de la imagen del worker

```bash
cd fish-runpod-bot
docker build -t tu-usuario/fish-s2-runpod:latest .
docker push tu-usuario/fish-s2-runpod:latest
```

⚠️ El build descarga el modelo `fishaudio/s2-pro` completo (varios GB) con
`huggingface-cli download` dentro del Dockerfile — el build va a tardar y
la imagen va a pesar bastante. Si preferís no hornear el modelo en la imagen
(para iterar más rápido en el Dockerfile), movelo a un volumen persistente
de RunPod y descargalo en runtime la primera vez en vez de en build time.

## 2. Verificar el nombre del nodo ANTES de confiar en el handler

`comfy_runner.py` busca la clase del nodo por coincidencia de nombre
(`FishS2VoiceCloneTTS` / `VoiceCloneTTS` / `VoiceClone`). Esto es un punto
frágil: si una nueva versión de `ComfyUI-FishAudioS2` cambia el nombre
registrado, la búsqueda falla. Para confirmarlo, entrá al pod (o corré
localmente con GPU) y ejecutá:

```python
import comfy_runner
comfy_runner._init_comfy()
print(list(comfy_runner._node_class_mappings.keys()))
```

Confirmá también el nombre exacto del método `FUNCTION` de la clase
(`voice_clone_node.py` en el repo del custom node) y los nombres exactos de
kwargs que espera — el código asume los mismos nombres que documenta el
README del proyecto (`text`, `reference_audio`, `reference_text`,
`language`, `model_path`, `device`, `precision`, `attention`,
`max_new_tokens`, `chunk_length`, `temperature`, `top_p`,
`repetition_penalty`, `seed`, `keep_model_loaded`, `compile_model`), pero
puede variar entre versiones del nodo.

## 3. Crear el endpoint serverless en RunPod

- RunPod → Serverless → New Endpoint
- Imagen: la que pusheaste
- GPU: 24GB+ VRAM (RTX 4090, A5000, L40S, etc. — acorde a `s2-pro` bf16 full)
- Container Disk: suficiente para el modelo + ComfyUI (30-40GB recomendado)
- Copiá el **Endpoint ID** y generá un **API Key** en tu cuenta de RunPod

## 4. Configurar y correr el bot de Telegram

El bot **no** corre en el pod GPU — corre aparte (VPS chico, Railway,
Fly.io, tu propia PC, etc.), ya que solo hace polling a Telegram y llamadas
HTTP a RunPod.

```bash
cd telegram_bot
pip install -r requirements.txt

export TELEGRAM_BOT_TOKEN="123456:ABC..."
export RUNPOD_ENDPOINT_ID="tu-endpoint-id"
export RUNPOD_API_KEY="tu-api-key"

python bot.py
```

## 5. Uso desde Telegram

1. `/start` — instrucciones
2. Enviá un audio (voice note o archivo, 10-30s) y respondé a ese mensaje
   con `/setvoice` (o adjuntalo junto con el comando)
3. Escribí cualquier texto — opcionalmente con tags `[excited]`, `[whisper]`,
   `[laughing]`, etc. — y el bot te devuelve un audio con esa voz clonada

## Notas / limitaciones conocidas

- **Cold start:** al ser serverless, el primer request tras un tiempo idle
  va a tardar bastante (carga del modelo bf16 completo a VRAM). Considerá
  configurar al menos 1 worker "activo" (min workers > 0) en RunPod si la
  latencia es un problema, a costa de pagar GPU idle.
- **Ejecución embebida sin servidor HTTP:** más rápida por invocación pero
  más frágil ante cambios internos de ComfyUI o del custom node — ver
  advertencia arriba de `comfy_runner.py`. Si empieza a fallar de forma
  rara (nodos que esperan websockets, progress bars, etc.), la alternativa
  más robusta es levantar `ComfyUI` real (`python main.py --listen`) en un
  proceso de fondo dentro del container y que el handler le hable por HTTP
  a `/prompt`, en vez de invocar el nodo directamente.
- **Licencia:** Fish Audio S2 es "source-available", no full open-source.
  Uso comercial requiere licencia separada de Fish Audio.
