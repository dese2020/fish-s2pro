"""
Telegram bot for Fish Audio S2 Pro voice cloning, backed by a RunPod
serverless endpoint (see ../runpod_worker).

Conversation flow per chat:
  1. User sends a voice note / audio file / audio document  -> stored as the
     "reference voice" for that chat (in memory only).
  2. User sends a plain text message                         -> the bot calls
     the RunPod endpoint with {reference audio + text} and replies with the
     generated voice note.

Commands:
  /start          - instructions
  /reset          - forget the stored reference audio for this chat
  /params         - show current generation parameters for this chat
  /set key=value  - override a generation parameter (e.g. /set temperature=0.6)

Environment variables required (loaded automatically from a .env file next
to this script - see .env.example):
  TELEGRAM_BOT_TOKEN
  RUNPOD_API_KEY
  RUNPOD_ENDPOINT_ID
"""

import asyncio
import base64
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# Load .env from the same directory as this file, regardless of the cwd the
# bot is launched from.
load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("fish-s2-bot")


def _require_env(key: str) -> str:
    value = os.environ.get(key)
    if not value:
        raise RuntimeError(
            f"Falta la variable de entorno '{key}'. Copia .env.example a .env "
            f"y complétala, o expórtala en tu shell."
        )
    return value


TELEGRAM_BOT_TOKEN = _require_env("TELEGRAM_BOT_TOKEN")
RUNPOD_API_KEY = _require_env("RUNPOD_API_KEY")
RUNPOD_ENDPOINT_ID = _require_env("RUNPOD_ENDPOINT_ID")

RUNPOD_BASE_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}"
RUNPOD_HEADERS = {
    "Authorization": f"Bearer {RUNPOD_API_KEY}",
    "Content-Type": "application/json",
}

# How long we're willing to poll a RunPod job before giving up.
JOB_POLL_INTERVAL_S = 3
JOB_MAX_WAIT_S = 600

ALLOWED_PARAM_KEYS = {
    "temperature": float,
    "top_p": float,
    "repetition_penalty": float,
    "language": str,
    "reference_text": str,
    "seed": int,
}


@dataclass
class ChatSession:
    reference_audio_b64: str | None = None
    reference_audio_filename: str | None = None
    params: dict = field(default_factory=dict)


SESSIONS: dict[int, ChatSession] = {}


def _get_session(chat_id: int) -> ChatSession:
    if chat_id not in SESSIONS:
        SESSIONS[chat_id] = ChatSession()
    return SESSIONS[chat_id]


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐟 Fish Audio S2 Pro - clonación de voz\n\n"
        "1) Envíame una nota de voz o un archivo de audio (10-30s, voz limpia) "
        "para usar como referencia.\n"
        "2) Luego envíame el texto que quieres que diga con esa voz. "
        "Puedes usar tags de emoción como [excited], [whisper], [sigh].\n\n"
        "Comandos:\n"
        "/reset - olvidar el audio de referencia\n"
        "/params - ver parámetros actuales\n"
        "/set clave=valor - ajustar un parámetro "
        "(temperature, top_p, repetition_penalty, language, reference_text, seed)"
    )


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    SESSIONS.pop(update.effective_chat.id, None)
    await update.message.reply_text("Listo, olvidé el audio de referencia y los parámetros.")


async def params_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = _get_session(update.effective_chat.id)
    if not session.params:
        await update.message.reply_text("No hay parámetros personalizados (se usan los valores por defecto del workflow).")
    else:
        lines = "\n".join(f"{k} = {v}" for k, v in session.params.items())
        await update.message.reply_text(f"Parámetros actuales:\n{lines}")


async def set_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = _get_session(update.effective_chat.id)
    if not context.args:
        await update.message.reply_text("Uso: /set clave=valor  (ej: /set temperature=0.6)")
        return
    raw = " ".join(context.args)
    if "=" not in raw:
        await update.message.reply_text("Formato inválido. Uso: /set clave=valor")
        return
    key, _, value = raw.partition("=")
    key = key.strip()
    value = value.strip()
    if key not in ALLOWED_PARAM_KEYS:
        await update.message.reply_text(
            f"Clave no reconocida: {key}. Válidas: {', '.join(ALLOWED_PARAM_KEYS)}"
        )
        return
    caster = ALLOWED_PARAM_KEYS[key]
    try:
        session.params[key] = caster(value)
    except ValueError:
        await update.message.reply_text(f"No pude convertir '{value}' a {caster.__name__}.")
        return
    await update.message.reply_text(f"OK, {key} = {session.params[key]}")


async def handle_audio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = _get_session(update.effective_chat.id)

    tg_file = None
    filename = "reference.ogg"
    if update.message.voice:
        tg_file = await update.message.voice.get_file()
        filename = "reference.ogg"
    elif update.message.audio:
        tg_file = await update.message.audio.get_file()
        filename = update.message.audio.file_name or "reference.mp3"
    elif update.message.document and (update.message.document.mime_type or "").startswith("audio"):
        tg_file = await update.message.document.get_file()
        filename = update.message.document.file_name or "reference.wav"

    if tg_file is None:
        return

    audio_bytes = bytes(await tg_file.download_as_bytearray())
    session.reference_audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")
    session.reference_audio_filename = filename

    await update.message.reply_text(
        "🎙️ Audio de referencia guardado. Ahora envíame el texto a sintetizar."
    )


async def _submit_runpod_job(payload: dict) -> dict:
    async with aiohttp.ClientSession(headers=RUNPOD_HEADERS) as http:
        async with http.post(f"{RUNPOD_BASE_URL}/run", json={"input": payload}) as resp:
            resp.raise_for_status()
            data = await resp.json()

        job_id = data["id"]
        waited = 0
        while waited < JOB_MAX_WAIT_S:
            async with http.get(f"{RUNPOD_BASE_URL}/status/{job_id}") as resp:
                resp.raise_for_status()
                status = await resp.json()

            if status.get("status") == "COMPLETED":
                return status.get("output", {})
            if status.get("status") in ("FAILED", "CANCELLED", "TIMED_OUT"):
                raise RuntimeError(f"RunPod job {job_id} ended with status {status.get('status')}: {status}")

            await asyncio.sleep(JOB_POLL_INTERVAL_S)
            waited += JOB_POLL_INTERVAL_S

        raise TimeoutError(f"RunPod job {job_id} did not finish within {JOB_MAX_WAIT_S}s")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = _get_session(update.effective_chat.id)

    if not session.reference_audio_b64:
        await update.message.reply_text(
            "Primero enviame una nota de voz o un audio de referencia 🎙️"
        )
        return

    text = update.message.text
    await update.message.reply_chat_action("record_voice")

    payload = {
        "text": text,
        "reference_audio_base64": session.reference_audio_b64,
        "reference_audio_filename": session.reference_audio_filename,
        **session.params,
    }

    try:
        output = await _submit_runpod_job(payload)
    except Exception as exc:
        logger.exception("RunPod job failed")
        await update.message.reply_text(f"❌ Error generando el audio: {exc}")
        return

    if "error" in output:
        await update.message.reply_text(f"❌ El worker devolvió un error: {output['error']}")
        return

    audio_b64 = output.get("audio_base64")
    if not audio_b64:
        await update.message.reply_text("❌ La respuesta del worker no incluyó audio.")
        return

    audio_bytes = base64.b64decode(audio_b64)
    await update.message.reply_voice(voice=audio_bytes)


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("reset", reset_cmd))
    app.add_handler(CommandHandler("params", params_cmd))
    app.add_handler(CommandHandler("set", set_cmd))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.Document.AUDIO, handle_audio))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot iniciado, escuchando updates...")
    app.run_polling()


if __name__ == "__main__":
    main()
