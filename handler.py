"""
RunPod Serverless handler para fishaudio/s2-pro servido con vLLM-Omni.

Formato de input esperado (job["input"]):
{
    "text": "Hola, [excited] esto es una prueba!",   # requerido
    "voice": "default",                               # opcional
    "response_format": "wav",                         # wav | mp3 | opus, etc.
    "ref_audio_url": "https://.../referencia.wav",     # opcional (voice cloning)
    "ref_text": "Texto que se dice en el audio de referencia",  # requerido si ref_audio_url
    "speed": 1.0,                                      # opcional
    "return_base64": true                              # default true
}
"""

import os
import base64
import requests
import runpod

VLLM_HOST = os.environ.get("VLLM_OMNI_HOST", "127.0.0.1")
VLLM_PORT = os.environ.get("VLLM_OMNI_PORT", "8091")
BASE_URL = f"http://{VLLM_HOST}:{VLLM_PORT}"
SPEECH_ENDPOINT = f"{BASE_URL}/v1/audio/speech"


def _download_ref_audio(url: str) -> bytes:
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    return resp.content


def handler(job):
    job_input = job.get("input", {})

    text = job_input.get("text")
    if not text:
        return {"error": "El campo 'text' es requerido."}

    payload = {
        "input": text,
        "voice": job_input.get("voice", "default"),
        "response_format": job_input.get("response_format", "wav"),
    }

    if job_input.get("speed") is not None:
        payload["speed"] = job_input["speed"]

    # --- Voice cloning opcional ---
    ref_audio_url = job_input.get("ref_audio_url")
    ref_text = job_input.get("ref_text")
    if ref_audio_url:
        if not ref_text:
            return {"error": "Si mandás 'ref_audio_url' también necesitás 'ref_text'."}
        payload["ref_audio"] = ref_audio_url
        payload["ref_text"] = ref_text

    try:
        resp = requests.post(SPEECH_ENDPOINT, json=payload, timeout=120)
    except requests.exceptions.RequestException as e:
        return {"error": f"Fallo de conexion con vLLM-Omni: {e}"}

    if resp.status_code >= 400:
        # El cuerpo del error trae el motivo real (ej. "Input text cannot be
        # empty", problemas de formato, modelo no encontrado, etc.)
        try:
            detalle = resp.json()
        except ValueError:
            detalle = resp.text
        return {
            "error": f"vLLM-Omni devolvio {resp.status_code}",
            "detalle": detalle,
            "payload_enviado": payload,
        }

    audio_bytes = resp.content
    content_type = resp.headers.get("Content-Type", "audio/wav")

    if job_input.get("return_base64", True):
        return {
            "audio_base64": base64.b64encode(audio_bytes).decode("utf-8"),
            "content_type": content_type,
            "format": payload["response_format"],
        }

    # Si no se quiere base64, se podría subir a S3/RunPod storage y devolver URL,
    # pero por defecto devolvemos siempre base64 para simplificar el consumo.
    return {
        "audio_base64": base64.b64encode(audio_bytes).decode("utf-8"),
        "content_type": content_type,
        "format": payload["response_format"],
    }


runpod.serverless.start({"handler": handler})
