# Bot de Telegram para Fish Speech en RunPod Serverless

Este bot conecta Telegram con el worker [runpod-worker-fish-speech](https://github.com/mguinhos/runpod-worker-fish-speech),
que expone el modelo TTS **Fish Speech S2 Pro** como endpoint serverless en RunPod.

## 1. Desplegar el worker en RunPod

1. Cloná y buildeá la imagen del worker:
   ```bash
   git clone https://github.com/mguinhos/runpod-worker-fish-speech
   cd runpod-worker-fish-speech
   docker build -t tu-usuario/fish-worker .
   docker push tu-usuario/fish-worker
   ```
   (También podés usar el template ya publicado en RunPod Hub, hay un botón "Deploy" en el README del repo.)
2. En [runpod.io](https://runpod.io) → **Serverless** → **New Endpoint**.
3. Poné la imagen que subiste (`tu-usuario/fish-worker`), elegí una GPU CUDA
   (recomendado A4000 o superior).
4. Guardá el **Endpoint ID** que te asigna RunPod (lo vas a necesitar en `.env`).
5. En **Settings → API Keys** de tu cuenta RunPod, generá una API key.

## 2. Crear el bot de Telegram

1. Hablá con [@BotFather](https://t.me/BotFather) en Telegram.
2. `/newbot` → seguí los pasos → te da un **token** tipo `123456:ABC-DEF...`.

## 3. Configurar el bot

```bash
cd fishbot
cp .env.example .env
# Editá .env con tu TELEGRAM_BOT_TOKEN, RUNPOD_API_KEY y RUNPOD_ENDPOINT_ID
```

## 4. Instalar dependencias y correr

```bash
python -m venv venv
source venv/bin/activate        # en Windows: venv\Scripts\activate
pip install -r requirements.txt

export $(cat .env | xargs)      # carga las variables de entorno (Linux/Mac)
python bot.py
```

En Windows PowerShell, en vez de `export $(cat .env | xargs)` cargá las
variables manualmente o usá una librería como `python-dotenv` (podés agregar
`from dotenv import load_dotenv; load_dotenv()` al inicio de `bot.py` si preferís
ese enfoque, agregando `python-dotenv` a `requirements.txt`).

## 5. Uso

- **Texto plano** → el bot lo manda al endpoint y responde con una nota de voz.
- **Clonar una voz**: enviá una nota de voz o audio, y luego el texto exacto de
  lo que dice ese audio (o ponelo como caption del audio). A partir de ahí, todo
  el texto que envíes se generará con esa voz clonada.
- `/reset` → vuelve a la voz por defecto del modelo.

## Notas

- El bot primero intenta `/runsync` (respuesta inmediata, hasta 90s). Si el
  job tarda más (por ejemplo la GPU estaba "fría" / cold start), cae
  automáticamente a `/run` + polling de `/status/{id}` hasta 5 minutos.
- La referencia de voz se guarda **en memoria** (se pierde si reiniciás el
  bot). Si necesitás que persista, guardá `user_reference` en un archivo o
  base de datos.
- Para correr el bot 24/7 sin dejar tu compu prendida, podés desplegarlo en
  cualquier servidor pequeño (una VPS barata, Railway, Fly.io, un contenedor
  en el propio RunPod con GPU no es necesario para el bot ya que solo hace
  llamadas HTTP).
