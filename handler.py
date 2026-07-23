"""
Handler serverless de RunPod para fishaudio/s2-pro.

Input esperado (job["input"]):
{
    "text": "Texto a sintetizar [con tags opcionales como [whisper]]",
    "format": "wav",                       # opcional, default "wav"
    "reference_audio_base64": "....",       # opcional, para voice cloning
    "reference_text": "....",               # opcional, transcripcion del audio de referencia
    "temperature": 0.8,                     # opcional
    "top_p": 0.8,                           # opcional
    "repetition_penalty": 1.1,              # opcional
    "max_new_tokens": 1024,                 # opcional
    "chunk_length": 300,                    # opcional
    "seed": null                            # opcional
}

Output:
{
    "audio_base64": "....",
    "format": "wav",
    "sample_rate": 44100
}
"""

import os
import base64
import time
import requests
import runpod

FISH_API_HOST = os.environ.get("FISH_API_HOST", "127.0.0.1")
FISH_API_PORT = os.environ.get("FISH_API_PORT", "8080")
FISH_API_URL = f"http://{FISH_API_HOST}:{FISH_API_PORT}"

DEFAULTS = {
    "format": "wav",
    "temperature": 0.8,
    "top_p": 0.8,
    "repetition_penalty": 1.1,
    "max_new_tokens": 1024,
    "chunk_length": 300,
    "seed": None,
}


def _wait_for_server(timeout=60):
    start = time.time()
    while time.time() - start < timeout:
        try:
            r = requests.get(f"{FISH_API_URL}/v1/health", timeout=3)
            if r.status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(1)
    return False


def handler(job):
    job_input = job.get("input", {})

    text = job_input.get("text")
    if not text:
        return {"error": "El campo 'text' es obligatorio."}

    if not _wait_for_server(timeout=5):
        return {"error": "El servidor interno de Fish-Speech no responde."}

    payload = {**DEFAULTS, **job_input}
    payload["text"] = text

    # Voice cloning: el audio de referencia viaja como base64 -> lo pasamos
    # tal cual espera el endpoint interno de fish-speech.
    reference_audio_b64 = job_input.get("reference_audio_base64")
    reference_text = job_input.get("reference_text", "")

    request_body = {
        "text": payload["text"],
        "reference_audio": [reference_audio_b64] if reference_audio_b64 else [],
        "reference_text": [reference_text] if reference_text else [],
        "format": payload["format"],
        "temperature": payload["temperature"],
        "top_p": payload["top_p"],
        "repetition_penalty": payload["repetition_penalty"],
        "max_new_tokens": payload["max_new_tokens"],
        "chunk_length": payload["chunk_length"],
        "seed": payload["seed"],
    }

    try:
        resp = requests.post(
            f"{FISH_API_URL}/v1/tts",
            json=request_body,
            timeout=300,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        return {"error": f"Fallo llamando al servidor interno de Fish-Speech: {e}"}

    # El servidor de fish-speech devuelve el audio binario (wav/mp3) en el body.
    audio_bytes = resp.content
    audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")

    return {
        "audio_base64": audio_b64,
        "format": payload["format"],
        "sample_rate": 44100,
    }


runpod.serverless.start({"handler": handler})
