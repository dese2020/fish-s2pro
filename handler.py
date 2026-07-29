"""
RunPod serverless handler for Fish Audio S2 Pro voice cloning via ComfyUI.

Design notes
------------
ComfyUI-FishAudioS2 registers its nodes dynamically at import time, so the
exact `class_type` string of the "Fish S2 Voice Clone TTS" node is not fixed
in the repo's source and can only be known once you export YOUR workflow in
API format from a running ComfyUI instance. Rather than hardcode a guessed
class name (which would silently break if wrong), this handler discovers the
relevant nodes at runtime by pattern-matching:

  - the reference-audio input node -> class_type == "LoadAudio" (core node)
  - the TTS node                    -> class_type containing "fish" (case
                                        insensitive) - only the FishAudioS2
                                        node pack matches this pattern
  - the output node                 -> any node whose executed output
                                        contains an "audio" key (works for
                                        both SaveAudio and PreviewAudio)

This makes the handler resilient to the exact internal class name, as long as
you build the workflow described in the tutorial (LoadAudio -> text prompt ->
Fish S2 Voice Clone TTS -> Save Audio) and export it with
"Save (API Format)" as /workspace/workflow_api.json.
"""

import base64
import copy
import json
import os
import random
import time
import uuid

import requests
import runpod

COMFY_HOST = "127.0.0.1"
COMFY_PORT = int(os.environ.get("COMFY_PORT", "8188"))
COMFY_URL = f"http://{COMFY_HOST}:{COMFY_PORT}"

COMFYUI_PATH = os.environ.get("COMFYUI_PATH", "/workspace/ComfyUI")
INPUT_DIR = os.path.join(COMFYUI_PATH, "input")
WORKFLOW_PATH = os.environ.get("WORKFLOW_PATH", "/workspace/workflow_api.json")

POLL_INTERVAL_S = 1.0
MAX_WAIT_S = 600  # 10 minutes hard ceiling per job


def _load_workflow_template():
    with open(WORKFLOW_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


WORKFLOW_TEMPLATE = _load_workflow_template()


def _find_node_id(workflow, predicate):
    for node_id, node in workflow.items():
        if predicate(node):
            return node_id
    return None


def _find_load_audio_node(workflow):
    return _find_node_id(workflow, lambda n: n.get("class_type") == "LoadAudio")


def _find_fish_node(workflow):
    return _find_node_id(
        workflow, lambda n: "fish" in str(n.get("class_type", "")).lower()
    )


def _save_reference_audio(audio_b64: str, suggested_name: str | None) -> str:
    os.makedirs(INPUT_DIR, exist_ok=True)
    raw = base64.b64decode(audio_b64)
    ext = ".wav"
    if suggested_name and "." in suggested_name:
        ext = "." + suggested_name.rsplit(".", 1)[-1]
    filename = f"ref_{uuid.uuid4().hex}{ext}"
    path = os.path.join(INPUT_DIR, filename)
    with open(path, "wb") as f:
        f.write(raw)
    return filename


def _patch_workflow(job_input: dict) -> dict:
    workflow = copy.deepcopy(WORKFLOW_TEMPLATE)

    # --- reference audio -> LoadAudio node -------------------------------
    audio_b64 = job_input.get("reference_audio_base64")
    if not audio_b64:
        raise ValueError("job input must include 'reference_audio_base64'")

    load_audio_id = _find_load_audio_node(workflow)
    if load_audio_id is None:
        raise RuntimeError(
            "Could not find a 'LoadAudio' node in workflow_api.json. "
            "Make sure your exported workflow includes the reference-audio "
            "loader from the tutorial."
        )
    filename = _save_reference_audio(
        audio_b64, job_input.get("reference_audio_filename")
    )
    workflow[load_audio_id]["inputs"]["audio"] = filename

    # --- text + generation params -> Fish S2 Voice Clone TTS node -------
    fish_id = _find_fish_node(workflow)
    if fish_id is None:
        raise RuntimeError(
            "Could not find the Fish Audio S2 node in workflow_api.json "
            "(no class_type containing 'fish'). Re-export your workflow "
            "after confirming the node is installed and not shown in red."
        )

    fish_inputs = workflow[fish_id]["inputs"]

    text = job_input.get("text")
    if not text:
        raise ValueError("job input must include 'text'")
    fish_inputs["text"] = text

    if "reference_text" in fish_inputs and job_input.get("reference_text"):
        fish_inputs["reference_text"] = job_input["reference_text"]

    optional_passthrough = [
        "temperature",
        "top_p",
        "repetition_penalty",
        "chunk_length",
        "language",
        "max_new_tokens",
        "keep_model_loaded",
        "compile_model",
        "precision",
        "attention",
        "device",
        "model_path",
    ]
    for key in optional_passthrough:
        if key in fish_inputs and key in job_input:
            fish_inputs[key] = job_input[key]

    if "seed" in fish_inputs:
        fish_inputs["seed"] = job_input.get("seed", random.randint(0, 2**31 - 1))

    return workflow


def _queue_prompt(workflow: dict, client_id: str) -> str:
    resp = requests.post(
        f"{COMFY_URL}/prompt",
        json={"prompt": workflow, "client_id": client_id},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if "prompt_id" not in data:
        raise RuntimeError(f"Unexpected /prompt response: {data}")
    return data["prompt_id"]


def _wait_for_result(prompt_id: str) -> dict:
    waited = 0.0
    while waited < MAX_WAIT_S:
        resp = requests.get(f"{COMFY_URL}/history/{prompt_id}", timeout=30)
        resp.raise_for_status()
        history = resp.json()
        if prompt_id in history:
            entry = history[prompt_id]
            status = entry.get("status", {})
            if status.get("completed") is True or status.get("status_str") == "success":
                return entry
            if status.get("status_str") == "error":
                raise RuntimeError(f"ComfyUI execution failed: {status}")
        time.sleep(POLL_INTERVAL_S)
        waited += POLL_INTERVAL_S
    raise TimeoutError(f"Timed out after {MAX_WAIT_S}s waiting for prompt {prompt_id}")


def _extract_audio_output(history_entry: dict):
    outputs = history_entry.get("outputs", {})
    for _node_id, node_output in outputs.items():
        if "audio" in node_output and node_output["audio"]:
            info = node_output["audio"][0]
            return info["filename"], info.get("subfolder", ""), info.get("type", "output")
    raise RuntimeError(
        "No node produced an 'audio' output. Make sure the workflow ends in "
        "a Save Audio (or Preview Audio) node."
    )


def _fetch_output_bytes(filename: str, subfolder: str, file_type: str) -> bytes:
    resp = requests.get(
        f"{COMFY_URL}/view",
        params={"filename": filename, "subfolder": subfolder, "type": file_type},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.content


def handler(job):
    job_input = job.get("input", {})
    client_id = uuid.uuid4().hex

    try:
        workflow = _patch_workflow(job_input)
        prompt_id = _queue_prompt(workflow, client_id)
        history_entry = _wait_for_result(prompt_id)
        filename, subfolder, file_type = _extract_audio_output(history_entry)
        audio_bytes = _fetch_output_bytes(filename, subfolder, file_type)
    except Exception as exc:  # noqa: BLE001 - surface a clean error to the caller
        return {"error": str(exc)}

    return {
        "audio_base64": base64.b64encode(audio_bytes).decode("utf-8"),
        "filename": filename,
    }


runpod.serverless.start({"handler": handler})
