# fishaudio/s2-pro — Worker RunPod Serverless + Bot de Telegram

Dos componentes independientes:

```
worker/         -> Docker image para el endpoint serverless de RunPod
telegram_bot/   -> Bot que corre en tu VPS (polling) y llama al endpoint
```

## 1. Worker de RunPod

### Build & push

```bash
cd worker
docker build -t <tu-usuario-dockerhub>/s2pro-worker:latest .
docker push <tu-usuario-dockerhub>/s2pro-worker:latest
```

⚠️ Nota importante: los flags exactos de `tools/api_server.py` (nombres de
checkpoints, `--decoder-config-name`, etc.) pueden variar según la versión del
repo `fishaudio/fish-speech` en el momento del build. Antes de buildear, revisá:

- https://github.com/fishaudio/fish-speech/blob/main/tools/api_server.py
- https://github.com/fishaudio/fish-speech/blob/main/docs (guía de inferencia)

y ajustá `start.sh` si cambiaron los argumentos o la estructura de checkpoints
dentro de `fishaudio/s2-pro`.

### Crear el endpoint serverless

1. RunPod → Serverless → New Endpoint → Custom Docker Image.
2. GPU recomendada: 24GB+ VRAM (L4/A10/4090) como piso; S2-Pro con `--compile`
   se beneficia de más VRAM/cómputo si esperás baja latencia.
3. Container Disk: ≥30GB (checkpoints + cache).
4. Env vars: dejar las que ya trae el Dockerfile (`FISH_API_HOST`,
   `FISH_API_PORT`, `FISH_CHECKPOINT_PATH`) salvo que quieras overridearlas.
5. Guardá el `ENDPOINT_ID` que te da RunPod.

### Probar el endpoint manualmente

```bash
curl -X POST https://api.runpod.ai/v2/<ENDPOINT_ID>/run \
  -H "Authorization: Bearer <RUNPOD_API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"input": {"text": "Hola, esto es una prueba [excited]"}}'

# te devuelve {"id": "...", "status": "IN_QUEUE"}

curl https://api.runpod.ai/v2/<ENDPOINT_ID>/status/<id> \
  -H "Authorization: Bearer <RUNPOD_API_KEY>"
```

## 2. Bot de Telegram (VPS, polling)

```bash
sudo useradd -m -s /bin/false s2probot
sudo mkdir -p /opt/s2pro-bot
sudo cp telegram_bot/bot.py /opt/s2pro-bot/
cd /opt/s2pro-bot
sudo python3 -m venv venv
sudo ./venv/bin/pip install -r /ruta/a/telegram_bot/requirements.txt

sudo tee /opt/s2pro-bot/.env > /dev/null <<EOF
TELEGRAM_BOT_TOKEN=xxxxx
RUNPOD_API_KEY=xxxxx
RUNPOD_ENDPOINT_ID=xxxxx
EOF

sudo cp telegram_bot/s2pro-bot.service /etc/systemd/system/
sudo chown -R s2probot:s2probot /opt/s2pro-bot
sudo systemctl daemon-reload
sudo systemctl enable --now s2pro-bot
sudo journalctl -u s2pro-bot -f
```

## Flujo de uso en Telegram

1. `/start` — instrucciones.
2. (Opcional) Mandar una nota de voz o archivo de audio → se guarda como
   referencia para voice cloning.
3. (Opcional) `/voice_text <transcripción exacta del audio>` → mejora mucho
   la calidad del clon.
4. Mandar cualquier texto → el bot dispara el job async en RunPod, hace
   polling, y responde con el audio generado (usando la voz clonada si hay
   referencia guardada, o la voz por defecto si no).
5. `/reset_voice` → vuelve a la voz por defecto.

## Notas / próximos pasos posibles

- El estado de voz por usuario vive en memoria del proceso del bot (`USER_STATE`).
  Si reiniciás el bot, se pierde. Si lo necesitás persistente, pasarlo a Redis/SQLite.
- Podés agregar tags de expresividad de S2-Pro directamente en el texto que
  manda el usuario (`[whisper]`, `[laughing]`, `[pause]`, etc.).
- Si el volumen de uso crece, considerar mover el polling del bot a Redis/cola
  en vez de bloquear un hilo por usuario mientras espera RunPod.
