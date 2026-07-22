"""
Bot de Telegram para fishaudio/s2-pro corriendo en RunPod Serverless.

Comandos:
  /start                - ayuda
  /voz <texto>          - genera audio con la voz default
  /clonar               - inicia flujo de voice cloning (pide audio + texto ref)
  /tags                 - lista los tags de emoción/prosodia disponibles

Requisitos:
  pip install python-telegram-bot==21.* requests python-dotenv

Variables de entorno (.env o exportadas):
  TELEGRAM_BOT_TOKEN=...
  RUNPOD_API_KEY=...
  RUNPOD_ENDPOINT_ID=...
"""

import os
import io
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
    ConversationHandler,
    filters,
)

load_dotenv()

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
RUNPOD_API_KEY = os.environ["RUNPOD_API_KEY"]
RUNPOD_ENDPOINT_ID = os.environ["RUNPOD_ENDPOINT_ID"]

RUNPOD_RUN_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}/runsync"

HEADERS = {
    "Authorization": f"Bearer {RUNPOD_API_KEY}",
    "Content-Type": "application/json",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Silenciar el ruido de las librerías HTTP internas (httpx hace log de cada
# request a la API de Telegram en nivel INFO). Solo queremos ver warnings/errores.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("telegram.ext").setLevel(logging.WARNING)

# Estados para el flujo de clonación de voz
ESPERANDO_AUDIO_REF, ESPERANDO_TEXTO_REF, ESPERANDO_TEXTO_FINAL = range(3)

TAGS_DISPONIBLES = (
    "[whisper] [excited] [angry] [sigh] [laughing] [chuckle] [singing] "
    "[pause] [short pause] [emphasis] [inhale] [exhale] [screaming] "
    "[shouting] [surprised] [delight] [panting] [with strong accent] "
    "[volume up] [volume down] [low voice] [clearing throat]\n\n"
    "También podés usar frases libres: [professional broadcast tone], "
    "[whisper in small voice], [pitch up], etc."
)


def _llamar_runpod(payload: dict, timeout: int = 120) -> dict:
    body = {"input": payload}
    resp = requests.post(RUNPOD_RUN_URL, json=body, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()

    # runsync devuelve directamente el output cuando termina a tiempo
    output = data.get("output", data)
    if isinstance(output, dict) and "error" in output:
        detalle = output.get("detalle", "")
        raise RuntimeError(f"{output['error']} | detalle: {detalle}")
    return output


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐟 Bot de Fish Audio S2 Pro (TTS)\n\n"
        "/voz <texto> — genera audio con la voz por defecto\n"
        "   Ej: /voz Hola [excited] qué alegría verte!\n\n"
        "/clonar — clonar una voz a partir de un audio de referencia\n"
        "/tags — ver los tags de emoción/prosodia soportados"
    )


async def tags(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(TAGS_DISPONIBLES)


async def voz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = " ".join(context.args)
    if not texto:
        await update.message.reply_text("Usá: /voz <texto a generar>")
        return

    msg = await update.message.reply_text("🎙️ Generando audio...")
    try:
        output = _llamar_runpod({"text": texto, "response_format": "wav"})
        audio_bytes = base64.b64decode(output["audio_base64"])
        await update.message.reply_voice(voice=io.BytesIO(audio_bytes))
    except Exception as e:
        logger.exception("Error generando audio")
        await update.message.reply_text(f"❌ Error: {e}")
    finally:
        await msg.delete()


# ---------- Flujo de voice cloning ----------

async def clonar_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎧 Mandame un audio (voice note o archivo) de la voz que querés clonar."
    )
    return ESPERANDO_AUDIO_REF


async def recibir_audio_ref(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.voice:
        file_id = update.message.voice.file_id
    elif update.message.audio:
        file_id = update.message.audio.file_id
    elif update.message.document and update.message.document.mime_type.startswith("audio"):
        file_id = update.message.document.file_id
    else:
        await update.message.reply_text("Eso no parece un audio. Probá de nuevo.")
        return ESPERANDO_AUDIO_REF

    tg_file = await context.bot.get_file(file_id)
    # Telegram nos da una URL pública temporal (usa el token del bot) que
    # el worker de RunPod puede descargar directamente.
    context.user_data["ref_audio_url"] = tg_file.file_path

    await update.message.reply_text(
        "✅ Audio recibido. Ahora escribime EXACTAMENTE lo que se dice en ese audio "
        "(la transcripción de referencia)."
    )
    return ESPERANDO_TEXTO_REF


async def recibir_texto_ref(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["ref_text"] = update.message.text
    await update.message.reply_text(
        "📝 Perfecto. Ahora mandame el texto que querés que diga con esa voz clonada "
        "(podés usar tags como [excited], [whisper], etc.)."
    )
    return ESPERANDO_TEXTO_FINAL


async def recibir_texto_final(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto_final = update.message.text
    ref_audio_url = context.user_data.get("ref_audio_url")
    ref_text = context.user_data.get("ref_text")

    msg = await update.message.reply_text("🎙️ Clonando voz y generando audio...")
    try:
        output = _llamar_runpod(
            {
                "text": texto_final,
                "ref_audio_url": ref_audio_url,
                "ref_text": ref_text,
                "response_format": "wav",
            },
            timeout=180,
        )
        audio_bytes = base64.b64decode(output["audio_base64"])
        await update.message.reply_voice(voice=io.BytesIO(audio_bytes))
    except Exception as e:
        logger.exception("Error en clonación de voz")
        await update.message.reply_text(f"❌ Error: {e}")
    finally:
        await msg.delete()

    return ConversationHandler.END


async def cancelar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Cancelado.")
    return ConversationHandler.END


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("tags", tags))
    app.add_handler(CommandHandler("voz", voz))

    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("clonar", clonar_start)],
        states={
            ESPERANDO_AUDIO_REF: [
                MessageHandler(filters.VOICE | filters.AUDIO | filters.Document.AUDIO, recibir_audio_ref)
            ],
            ESPERANDO_TEXTO_REF: [MessageHandler(filters.TEXT & ~filters.COMMAND, recibir_texto_ref)],
            ESPERANDO_TEXTO_FINAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, recibir_texto_final)],
        },
        fallbacks=[CommandHandler("cancelar", cancelar)],
    )
    app.add_handler(conv_handler)

    logger.info("Bot iniciado. Esperando mensajes...")
    app.run_polling()


if __name__ == "__main__":
    main()
