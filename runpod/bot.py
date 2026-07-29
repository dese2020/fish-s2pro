"""
Bot de Telegram para usar el worker RunPod Serverless de Fish Speech (TTS).
Repo del worker: https://github.com/mguinhos/runpod-worker-fish-speech

Variables de entorno necesarias (ver .env.example):
    TELEGRAM_BOT_TOKEN  -> token de tu bot (BotFather)
    RUNPOD_API_KEY      -> API key de RunPod
    RUNPOD_ENDPOINT_ID  -> ID del endpoint serverless que desplegaste

Uso:
    /start              -> mensaje de bienvenida
    /voz                -> instrucciones para fijar una voz de referencia
    (enviar texto)       -> genera audio con la voz por defecto o la de referencia fijada
    (enviar nota de voz) -> guarda esa nota como audio de referencia para clonar
"""

import asyncio
import base64
import logging
import os
import time
from io import BytesIO
from dotenv import load_dotenv
import httpx
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.ERROR,
)
logger = logging.getLogger(__name__)
load_dotenv()
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
RUNPOD_API_KEY = os.environ["RUNPOD_API_KEY"]
RUNPOD_ENDPOINT_ID = os.environ["RUNPOD_ENDPOINT_ID"]

RUNPOD_BASE_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}"
HEADERS = {
    "authorization": f"Bearer {RUNPOD_API_KEY}",
    "content-type": "application/json",
}

# Cuanto tiempo esperamos la respuesta síncrona antes de caer al modo asíncrono (run + poll)
RUNSYNC_TIMEOUT = httpx.Timeout(90.0, connect=10.0)
POLL_INTERVAL = 3          # segundos entre cada chequeo de estado
POLL_MAX_ATTEMPTS = 100    # ~5 minutos de espera máxima

# Guarda en memoria la referencia de voz elegida por cada usuario (chat_id -> dict)
# Para producción real conviene persistir esto en disco/DB en vez de memoria.
user_reference: dict[int, dict] = {}


# ---------------------------------------------------------------------------
# Llamadas a RunPod
# ---------------------------------------------------------------------------

async def call_runpod_tts(payload: dict) -> dict:
    """
    Llama al endpoint del worker. Intenta primero /runsync (respuesta inmediata).
    Si el job no termina en el timeout, cae a /run + polling de /status/{id}.
    Devuelve el dict de output final (con audio_base64 y format) o lanza excepción.
    """
    async with httpx.AsyncClient(timeout=RUNSYNC_TIMEOUT) as client:
        resp = await client.post(
            f"{RUNPOD_BASE_URL}/run", headers=HEADERS, json={"input": payload}
        )
        resp.raise_for_status()
        data = resp.json()

        status = data.get("status")
        if status == "COMPLETED":
            return data["output"]

        if status in ("IN_QUEUE", "IN_PROGRESS"):
            job_id = data["id"]
            logger.info("Job %s no terminó en runsync, cayendo a polling...", job_id)
            return await _poll_job(client, job_id)

        raise RuntimeError(f"RunPod devolvió estado inesperado: {data}")


async def _poll_job(client: httpx.AsyncClient, job_id: str) -> dict:
    for _ in range(POLL_MAX_ATTEMPTS):
        await asyncio.sleep(POLL_INTERVAL)
        resp = await client.get(f"{RUNPOD_BASE_URL}/status/{job_id}", headers=HEADERS)
        resp.raise_for_status()
        data = resp.json()
        status = data.get("status")

        if status == "COMPLETED":
            return data["output"]
        if status in ("FAILED", "CANCELLED"):
            raise RuntimeError(f"El job de RunPod falló: {data}")
        # sigue en cola/progreso, seguimos esperando

    raise TimeoutError("El job de RunPod tardó demasiado en completarse.")


# ---------------------------------------------------------------------------
# Handlers de Telegram
# ---------------------------------------------------------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "¡Hola! Soy un bot de Text-to-Speech con Fish Speech (RunPod).\n\n"
        "• Escribime un texto y te devuelvo el audio.\n"
        "• Si querés clonar una voz, mandá /voz para ver cómo.\n"
        "• /reset borra la voz de referencia que hayas fijado."
    )


async def voz_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Para clonar una voz:\n"
        "1) Envía una nota de voz (audio) con la persona hablando claro, "
        "poniendo en el *texto del mensaje siguiente* (o en el caption si tu "
        "cliente lo permite) la transcripción exacta de lo que dice ese audio.\n"
        "2) A partir de ahí, todo el texto que me escribas se generará "
        "clonando esa voz.\n\n"
        "Usá /reset para volver a la voz por defecto.",
        parse_mode="Markdown",
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_reference.pop(update.effective_chat.id, None)
    await update.message.reply_text("Listo, borré tu voz de referencia. Vuelvo a la voz por defecto.")


async def handle_voice_reference(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """El usuario mandó una nota de voz/audio: la guardamos como referencia pendiente."""
    chat_id = update.effective_chat.id
    voice = update.message.voice or update.message.audio
    tg_file = await context.bot.get_file(voice.file_id)

    buf = BytesIO()
    await tg_file.download_to_memory(out=buf)
    audio_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    caption = update.message.caption
    user_reference[chat_id] = {"audio_b64": audio_b64, "text": caption, "awaiting_text": caption is None}

    if caption:
        await update.message.reply_text(
            "Referencia de voz guardada con su transcripción. "
            "Ya podés escribirme el texto que quieras generar con esa voz."
        )
    else:
        await update.message.reply_text(
            "Recibí el audio de referencia. Ahora respondeme con la transcripción "
            "exacta de lo que dice ese audio (para poder clonar la voz)."
        )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    text = update.message.text.strip()

    ref = user_reference.get(chat_id)

    # Si estamos esperando la transcripción de un audio de referencia recién subido
    if ref and ref.get("awaiting_text"):
        ref["text"] = text
        ref["awaiting_text"] = False
        await update.message.reply_text(
            "Transcripción guardada. Ya podés pedirme que genere audio con esa voz."
        )
        return

    if not text:
        return

    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.RECORD_VOICE)

    payload = {
        "text": text,
        "format": "wav",
        "reference_audio": [],
        "reference_text": [],
    }
    if ref and ref.get("text"):
        payload["reference_audio"] = [ref["audio_b64"]]
        payload["reference_text"] = [ref["text"]]

    try:
        output = await call_runpod_tts(payload)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error llamando a RunPod")
        await update.message.reply_text(f"Ups, falló la generación de audio: {exc}")
        return

    audio_bytes = base64.b64decode(output["audio_base64"])
    fmt = output.get("format", "wav")

    audio_file = BytesIO(audio_bytes)
    audio_file.name = f"tts.{fmt}"

    if fmt == "wav":
        await update.message.reply_voice(voice=audio_file)
    else:
        await update.message.reply_audio(audio=audio_file, title="TTS")


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------

def main() -> None:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("voz", voz_help))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice_reference))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot iniciado. Escuchando mensajes...")
    app.run_polling()


if __name__ == "__main__":
    main()
