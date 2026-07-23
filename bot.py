"""
Bot de Telegram (polling) para fishaudio/s2-pro sobre RunPod Serverless.

Flujo:
- El usuario puede mandar un audio (voz o archivo) como referencia -> se guarda
  en memoria para ese usuario (voice cloning).
- El usuario manda texto -> se dispara un job async en RunPod (/run), se hace
  polling de /status/{id} hasta que termine, y se le responde con el audio.
- /reset_voice borra la referencia guardada y vuelve a la voz por defecto.
- /voice_text <transcripcion> guarda la transcripción del audio de referencia
  (mejora bastante la calidad del cloning).

Variables de entorno necesarias:
    TELEGRAM_BOT_TOKEN
    RUNPOD_API_KEY
    RUNPOD_ENDPOINT_ID
"""

import os
import base64
import asyncio
import logging

from dotenv import load_dotenv
import requests
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

load_dotenv()  # busca un archivo .env en el directorio de trabajo (override=False por defecto)

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
RUNPOD_API_KEY = os.environ["RUNPOD_API_KEY"]
RUNPOD_ENDPOINT_ID = os.environ["RUNPOD_ENDPOINT_ID"]

RUNPOD_BASE_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}"
HEADERS = {
    "Authorization": f"Bearer {RUNPOD_API_KEY}",
    "Content-Type": "application/json",
}

POLL_INTERVAL_SECONDS = 3
POLL_TIMEOUT_SECONDS = 300

# Estado en memoria por usuario: {user_id: {"reference_audio_b64": str, "reference_text": str}}
USER_STATE: dict[int, dict] = {}


def _get_state(user_id: int) -> dict:
    return USER_STATE.setdefault(user_id, {})


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Hola. Mandame texto y te devuelvo audio generado con Fish Audio S2-Pro.\n\n"
        "Si primero me mandás un audio (voz o archivo), lo uso como referencia "
        "para clonar esa voz en los siguientes textos.\n\n"
        "Comandos:\n"
        "/voice_text <transcripcion> - transcripción del audio de referencia "
        "(mejora mucho la calidad del clon)\n"
        "/reset_voice - vuelve a la voz por defecto"
    )


async def reset_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    USER_STATE.pop(update.effective_user.id, None)
    await update.message.reply_text("Referencia de voz eliminada. Usando voz por defecto.")


async def voice_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = _get_state(update.effective_user.id)
    transcript = " ".join(context.args) if context.args else ""
    if not transcript:
        await update.message.reply_text("Uso: /voice_text <transcripción del audio de referencia>")
        return
    state["reference_text"] = transcript
    await update.message.reply_text("Transcripción de referencia guardada.")


async def handle_audio_reference(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """El usuario manda un audio/voice message -> se guarda como referencia para cloning."""
    tg_file = update.message.voice or update.message.audio
    if tg_file is None:
        return

    file = await context.bot.get_file(tg_file.file_id)
    audio_bytes = await file.download_as_bytearray()
    audio_b64 = base64.b64encode(bytes(audio_bytes)).decode("utf-8")

    state = _get_state(update.effective_user.id)
    state["reference_audio_b64"] = audio_b64

    await update.message.reply_text(
        "Listo, guardé ese audio como referencia de voz. "
        "Opcional: mandá /voice_text con la transcripción exacta para mejor calidad. "
        "Ahora mandame el texto que querés sintetizar."
    )


def _submit_job(text: str, reference_audio_b64: str | None, reference_text: str | None) -> str:
    payload = {
        "input": {
            "text": text,
            "format": "wav",
        }
    }
    if reference_audio_b64:
        payload["input"]["reference_audio_base64"] = reference_audio_b64
        payload["input"]["reference_text"] = reference_text or ""

    resp = requests.post(f"{RUNPOD_BASE_URL}/run", json=payload, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()["id"]


def _poll_job(job_id: str) -> dict:
    elapsed = 0
    while elapsed < POLL_TIMEOUT_SECONDS:
        resp = requests.get(f"{RUNPOD_BASE_URL}/status/{job_id}", headers=HEADERS, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        status = data.get("status")

        if status == "COMPLETED":
            return data
        if status in ("FAILED", "CANCELLED", "TIMED_OUT"):
            raise RuntimeError(f"Job {job_id} terminó con estado {status}: {data}")

        import time
        time.sleep(POLL_INTERVAL_SECONDS)
        elapsed += POLL_INTERVAL_SECONDS

    raise TimeoutError(f"Job {job_id} no terminó dentro de {POLL_TIMEOUT_SECONDS}s")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if not text:
        return

    state = _get_state(update.effective_user.id)
    reference_audio_b64 = state.get("reference_audio_b64")
    reference_text = state.get("reference_text")

    status_msg = await update.message.reply_text("Generando audio, un momento...")

    loop = asyncio.get_event_loop()
    try:
        job_id = await loop.run_in_executor(
            None, _submit_job, text, reference_audio_b64, reference_text
        )
        result = await loop.run_in_executor(None, _poll_job, job_id)
    except Exception as e:
        logger.exception("Error generando audio")
        await status_msg.edit_text(f"Ocurrió un error generando el audio: {e}")
        return

    output = result.get("output", {})
    audio_b64 = output.get("audio_base64")
    error = output.get("error")

    if error:
        await status_msg.edit_text(f"Error del worker: {error}")
        return

    if not audio_b64:
        await status_msg.edit_text("El worker no devolvió audio.")
        return

    audio_bytes = base64.b64decode(audio_b64)
    tmp_path = f"/tmp/s2pro_{update.effective_user.id}.wav"
    with open(tmp_path, "wb") as f:
        f.write(audio_bytes)

    await status_msg.delete()
    with open(tmp_path, "rb") as f:
        await update.message.reply_voice(voice=f)

    os.remove(tmp_path)


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset_voice", reset_voice))
    app.add_handler(CommandHandler("voice_text", voice_text))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_audio_reference))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot iniciado (polling)...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
