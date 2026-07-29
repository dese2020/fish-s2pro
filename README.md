# Fish Audio S2 Pro — RunPod Serverless + Bot de Telegram

Clonación de voz zero-shot (Fish Audio S2 Pro) corriendo en un worker
serverless de RunPod, controlado desde un bot de Telegram.

Basado en el nodo [ComfyUI-FishAudioS2](https://github.com/Saganaki22/ComfyUI-FishAudioS2)
de Saganaki22 y en el workflow descrito en el
[tutorial de Next Diffusion](https://www.nextdiffusion.ai/tutorials/how-to-use-fish-audio-s2-voice-clone-tts-in-comfyui).

```
fish-s2-runpod-telegram/
├── runpod_worker/
│   ├── Dockerfile          # imagen del worker serverless
│   ├── start.sh            # levanta ComfyUI y luego el handler
│   ├── handler.py          # handler RunPod (recibe audio+texto, corre el workflow)
│   └── workflow_api.json   # PLACEHOLDER - hay que reemplazarlo (ver paso 2)
└── telegram_bot/
    ├── bot.py
    ├── requirements.txt
    └── .env.example
```

## ⚠️ Sobre la licencia del modelo

Fish Audio S2 es *source-available*, no open-source puro: uso personal/investigación
libre, uso comercial requiere licencia de Fish Audio (business@fish.audio). Revisa la
licencia antes de poner esto en producción con fines comerciales.

---

## Paso 1 — Confirmar qué trae la imagen base

No tengo visibilidad interna de `wlsdml1114/engui_base_128_blackwell_13:1.2` (no hay
documentación pública detallada de esa imagen), así que el Dockerfile está escrito para
no asumir nada roto: no reinstala `torch`/`torchvision`/`torchaudio` (los filtra de los
`requirements.txt`) para no chocar con el build de CUDA/Blackwell que ya trae la imagen.

Antes de construir en serio, corre esto para confirmar lo que hay:

```bash
docker run --rm --gpus all wlsdml1114/engui_base_128_blackwell_13:1.2 \
  bash -c "python3 --version && python3 -c 'import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())'"
```

Si `torch` no está preinstalado, el `pip install -r requirements.txt` normal de ComfyUI
lo instalará (quita el filtro `grep -v torch` del Dockerfile en ese caso).

## Paso 2 — Generar el `workflow_api.json` real (obligatorio)

El nodo registra sus clases dinámicamente, así que no puedo garantizarte el
`class_type` exacto sin que lo generes tú mismo. Es rápido:

1. Levanta ComfyUI localmente o en un pod normal de RunPod (no serverless) con la
   misma imagen base, o simplemente instala el nodo en cualquier ComfyUI que tengas:
   ```bash
   cd ComfyUI/custom_nodes
   git clone https://github.com/Saganaki22/ComfyUI-FishAudioS2.git
   cd ComfyUI-FishAudioS2 && pip install -r requirements.txt
   ```
   Reinicia ComfyUI completo (no solo "Restart" del Manager).

2. Descarga el workflow del tutorial:
   [Fish-S2-Voice-Clone-TTS.json](https://cdn.nextdiffusion.ai/comfyui-workflows/Fish-S2-Voice-Clone-TTS.json)
   y arrástralo al canvas.

3. **Reemplaza el nodo "Preview Audio" por un nodo "Save Audio"** (nodo nativo de
   ComfyUI). Preview Audio no siempre deja el archivo en `output/` de forma estable
   para uso vía API; Save Audio sí.

4. Configura `model_path` = `s2-pro-fp8` (o `s2-pro` si usaste el modelo completo),
   deja el resto de parámetros como quieras usarlos por defecto.

5. Exporta en **formato API**: menú *Workflow → Export (API)* (o el botón
   "Save (API Format)" según tu versión de ComfyUI). Esto descarga un `.json` con
   claves numéricas y `class_type` por nodo — es distinto del JSON normal del workflow.

6. Copia ese archivo reemplazando `runpod_worker/workflow_api.json`.

El `handler.py` valida esto automáticamente: si el archivo no tiene un nodo
`LoadAudio` o un nodo cuyo `class_type` contenga "fish", el job falla con un error
explícito indicando qué falta, en vez de fallar en silencio.

## Paso 3 — Build y push de la imagen

```bash
cd runpod_worker
docker build -t <tu_usuario_dockerhub>/fish-s2-worker:1.0 .
docker push <tu_usuario_dockerhub>/fish-s2-worker:1.0
```

Si quieres el modelo full en vez del fp8:
```bash
docker build --build-arg FISH_MODEL_VARIANT=full -t <tu_usuario>/fish-s2-worker:1.0 .
```

> La imagen final pesará varios GB extra por los pesos del modelo (fp8 ronda los
> ~4-8GB, el full ronda ~16GB+). Si prefieres no hornear el modelo dentro de la
> imagen, muévelo a un Network Volume de RunPod y cambia el `hf download` del
> Dockerfile por un paso que corra en el primer arranque (`start.sh`) apuntando al
> volumen montado — te lo puedo armar si prefieres esa variante.

## Paso 4 — Crear el Endpoint Serverless en RunPod

1. RunPod → Serverless → New Endpoint.
2. Imagen: la que subiste en el paso 3.
3. GPU: **20GB+ VRAM, Ada o Blackwell** (RTX 4090/5090, L40S, etc.) si usas `s2-pro-fp8`;
   24GB+ si usas el modelo full.
4. Container Disk: al menos 30-40GB (ComfyUI + node + modelo + margen).
5. Guarda el **Endpoint ID** y tu **API Key** de RunPod.

## Paso 5 — Bot de Telegram

```bash
cd telegram_bot
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # completa TELEGRAM_BOT_TOKEN, RUNPOD_API_KEY, RUNPOD_ENDPOINT_ID
python3 bot.py
```

El bot carga `.env` automáticamente (vía `python-dotenv`) desde la misma carpeta
donde está `bot.py`, sin importar desde qué directorio lo ejecutes. Si falta
alguna variable, el bot te lo dice explícitamente al arrancar en vez de fallar
con un `KeyError` críptico.

Uso en Telegram:
1. Envía una nota de voz o un audio (10-30s, voz limpia) → el bot la guarda como
   referencia para ese chat.
2. Envía el texto a sintetizar (puedes usar tags como `[excited]`, `[whisper]`,
   `[sigh]`) → el bot te responde con la nota de voz generada.
3. `/set temperature=0.6`, `/set reference_text=...`, `/params`, `/reset` según
   necesites.

## Notas / límites conocidos

- La sesión del bot (audio de referencia + parámetros por chat) vive en memoria del
  proceso — si reinicias el bot, cada chat debe reenviar su audio de referencia.
  Si necesitas persistencia entre reinicios, lo siguiente es mover `SESSIONS` a
  Redis o SQLite; puedo armarlo si lo necesitas.
- El bot usa `/run` (asíncrono) + polling a `/status`, no `/runsync`, porque la
  síntesis puede tardar más que el timeout típico de `runsync`.
- `MAX_WAIT_S` en `handler.py` y `JOB_MAX_WAIT_S` en `bot.py` están en 600s;
  ajústalos si tus textos son muy largos o el cold start del worker es lento.
