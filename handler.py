"""
handler.py — RunPod Serverless handler
Input esperado (job["input"]):
{
    "text": "Hola, esto es una prueba [excited]",
    "reference_audio_b64": "<wav en base64>",
    "reference_text": "opcional, transcript del audio de referencia",
    "language": "auto"   # opcional
}

Output:
{
    "audio_b64": "<wav resultante en base64>"
}
"""

import os
import base64
import tempfile
import traceback

import runpod

from comfy_runner import run_voice_clone_tts


def _save_b64_to_tmp(b64_data: str, suffix=".wav") -> str:
    raw = base64.b64decode(b64_data)
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return path


def handler(job):
    job_input = job.get("input", {})

    text = job_input.get("text")
    reference_audio_b64 = job_input.get("reference_audio_b64")
    reference_text = job_input.get("reference_text", "")
    language = job_input.get("language", "auto")

    if not text:
        return {"error": "Falta 'text' en el input"}
    if not reference_audio_b64:
        return {"error": "Falta 'reference_audio_b64' en el input"}

    ref_audio_path = None
    try:
        ref_audio_path = _save_b64_to_tmp(reference_audio_b64)

        out_path = run_voice_clone_tts(
            text=text,
            reference_audio_path=ref_audio_path,
            reference_text=reference_text,
            language=language,
        )

        with open(out_path, "rb") as f:
            audio_b64 = base64.b64encode(f.read()).decode("utf-8")

        return {"audio_b64": audio_b64}

    except Exception as e:
        return {
            "error": str(e),
            "traceback": traceback.format_exc(),
        }
    finally:
        if ref_audio_path and os.path.exists(ref_audio_path):
            os.remove(ref_audio_path)


runpod.serverless.start({"handler": handler})
