"""
Bot de Telegram para Fish Audio S2 Voice Clone TTS vía RunPod Serverless.

Flujo:
  /setvoice  (respondiendo a un audio, o enviando audio con ese caption)
       -> guarda ese audio como "voz" del chat (en disco, por chat_id)
  Cualquier texto normal
       -> si el chat ya tiene voz seteada, genera TTS con esa voz
       -> si no, pide que primero use /setvoice

Requiere:
  pip install python-telegram-bot==21.* requests

Variables de entorno:
  TELEGRAM_BOT_TOKEN
  RUNPOD_ENDPOINT_ID
  RUNPOD_API_KEY
"""

import os
import base64
import logging
import requests
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
load_dotenv()
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger("fish_tts_bot")

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
RUNPOD_ENDPOINT_ID = os.environ["RUNPOD_ENDPOINT_ID"]
RUNPOD_API_KEY = os.environ["RUNPOD_API_KEY"]

RUNPOD_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}/runsync"

VOICES_DIR = os.path.join(os.path.dirname(__file__), "voices")
os.makedirs(VOICES_DIR, exist_ok=True)


def _voice_path(chat_id: int) -> str:
    return os.path.join(VOICES_DIR, f"{chat_id}.wav")


# ---------------------------------------------------------------------------
# /setvoice
# ---------------------------------------------------------------------------
async def setvoice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id

    audio_file = None
    # Caso 1: /setvoice respondiendo a un mensaje con audio/voice
    if update.message.reply_to_message:
        replied = update.message.reply_to_message
        audio_file = replied.voice or replied.audio
    # Caso 2: /setvoice enviado junto con un audio adjunto
    if not audio_file:
        audio_file = update.message.voice or update.message.audio

    if not audio_file:
        await update.message.reply_text(
            "Mandame un audio de 10-30 segundos (como voice note o archivo de audio) "
            "y respondé a ese mensaje con /setvoice, o adjuntalo junto con el comando."
        )
        return

    tg_file = await context.bot.get_file(audio_file.file_id)
    dest_path = _voice_path(chat_id)
    await tg_file.download_to_drive(dest_path)

    await update.message.reply_text(
        "✅ Voz guardada para este chat. Ahora mandame cualquier texto y te lo devuelvo "
        "con esa voz clonada. Podés usar tags como [excited], [whisper], etc."
    )


# ---------------------------------------------------------------------------
# Texto normal -> TTS
# ---------------------------------------------------------------------------
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text
    
    voice_path = _voice_path(chat_id)
    if not os.path.exists(voice_path):
        await update.message.reply_text(
            "Todavía no configuraste una voz. Usá /setvoice respondiendo a un audio de referencia."
        )
        return

    await update.message.chat.send_action("record_voice")

    with open(voice_path, "rb") as f:
        ref_audio_b64 = base64.b64encode(f.read()).decode("utf-8")

    payload = {
        "input": {
            "text": text,
            "reference_audio_b64": ref_audio_b64,
            "language": "auto",
        }
    }
    headers = {
        "Authorization": f"Bearer {RUNPOD_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(RUNPOD_URL, json=payload, headers=headers, timeout=300)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        logger.exception("Error llamando a RunPod")
        await update.message.reply_text(f"❌ Error contactando el servidor de generación: {e}")
        return

    output = data.get("output", {})
    if "error" in output:
        logger.error("Error del handler: %s", output.get("traceback"))
        await update.message.reply_text(f"❌ Error generando audio: {output['error']}")
        return

    audio_b64 = output.get("audio_b64")
    if not audio_b64:
        await update.message.reply_text(f"❌ Respuesta inesperada de RunPod: {data}")
        print(data)
        return

    audio_bytes = base64.b64decode(audio_b64)
    tmp_path = os.path.join(VOICES_DIR, f"out_{chat_id}.wav")
    with open(tmp_path, "wb") as f:
        f.write(audio_bytes)

    with open(tmp_path, "rb") as f:
        await update.message.reply_voice(voice=f)

    os.remove(tmp_path)


# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Soy un bot de clonación de voz con Fish Audio S2 Pro.\n\n"
        "1. Mandame un audio de referencia (10-30s) y respondé con /setvoice\n"
        "2. Después escribime cualquier texto y te lo devuelvo hablado con esa voz\n\n"
        "Tip: podés usar tags de emoción como [excited], [whisper], [laughing]."
    )


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("setvoice", setvoice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot iniciado (polling)...")
    app.run_polling()


if __name__ == "__main__":
    main()
