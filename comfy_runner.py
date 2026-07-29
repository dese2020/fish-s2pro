"""
comfy_runner.py
----------------
Ejecuta ComfyUI "embebido": sin levantar el servidor HTTP (aiohttp) real,
llamando directamente al motor de ejecución (execution.py) de ComfyUI.

⚠️ IMPORTANTE / PUNTO FRÁGIL:
Muchos custom nodes (incluido ComfyUI-FishAudioS2) asumen que existe una
instancia global `PromptServer.instance` (para progress bars, interrupción,
etc). Por eso instanciamos un PromptServer real pero sin arrancar su loop
HTTP — es el patrón que usan la mayoría de workers "headless" de ComfyUI.

Si una nueva versión del custom node depende de más cosas del servidor real
(websockets, etc.) esto puede romperse. Si ves errores raros al ejecutar,
la alternativa más robusta es levantar `python main.py --listen 127.0.0.1`
en un hilo aparte y hablarle por HTTP a /prompt en vez de este enfoque.
"""

import os
import sys
import uuid
import glob
import shutil
import asyncio
import logging

COMFYUI_PATH = os.environ.get("COMFYUI_PATH", "/workspace/ComfyUI")
sys.path.insert(0, COMFYUI_PATH)

logger = logging.getLogger("comfy_runner")
logging.basicConfig(level=logging.INFO)

_initialized = False
_node_class_mappings = None


def _init_comfy():
    global _initialized, _node_class_mappings
    if _initialized:
        return

    import server
    import nodes

    # Crear o recuperar event loop
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    prompt_server = server.PromptServer(loop)
    server.PromptServer.instance = prompt_server

# init_extra_nodes en ComfyUI moderno devuelve un coroutine
    coro = nodes.init_extra_nodes()
    if asyncio.iscoroutine(coro):
        try:
            # Si el loop de RunPod ya está corriendo en este hilo/entorno:
            running_loop = asyncio.get_running_loop()
            future = asyncio.run_coroutine_threadsafe(coro, running_loop)
            future.result()  # Bloquea hasta que la corrutina de carga finalice
        except RuntimeError:
            # Si el loop no está corriendo en ejecución directa:
            loop.run_until_complete(coro)

    _node_class_mappings = nodes.NODE_CLASS_MAPPINGS
    _initialized = True
    logger.info("ComfyUI inicializado. Nodos cargados: %d", len(_node_class_mappings))


def _find_node_class(*name_hints):
    """
    Busca en NODE_CLASS_MAPPINGS la clase cuyo nombre contiene alguno de los
    hints (case-insensitive). Usamos esto porque el nombre EXACTO registrado
    por ComfyUI-FishAudioS2 puede variar entre versiones — verifícalo
    imprimiendo `nodes.NODE_CLASS_MAPPINGS.keys()` una vez en el pod si esto
    no encuentra nada.
    """
    for key in _node_class_mappings.keys():
        lowered = key.lower().replace(" ", "").replace("_", "")
        for hint in name_hints:
            if hint.lower().replace(" ", "").replace("_", "") in lowered:
                return key
    raise RuntimeError(
        f"No se encontró un nodo que matchee {name_hints}. "
        f"Nodos disponibles: {list(_node_class_mappings.keys())}"
    )


def run_voice_clone_tts(
    text: str,
    reference_audio_path: str,
    reference_text: str = "",
    language: str = "auto",
    model_path: str = "s2-pro",
    output_dir: str = "/workspace/ComfyUI/output",
) -> str:
    """
    Ejecuta el nodo "Fish S2 Voice Clone TTS" directamente (sin grafo JSON
    completo) y devuelve la ruta al wav generado.

    En vez de armar un prompt-dict tipo API-format y correr todo el
    execution.py de ComfyUI (más código, más frágil), instanciamos el nodo
    Python directamente y llamamos a su método principal. Es más simple y
    más rápido para un caso de uso puntual como este (un solo nodo).
    """
    _init_comfy()

    import torchaudio  # ComfyUI ya trae torch/torchaudio instalados

    class_key = _find_node_class("FishS2VoiceCloneTTS", "VoiceCloneTTS", "VoiceClone")
    node_cls = _node_class_mappings[class_key]
    node = node_cls()

    # Cargamos el audio de referencia como lo esperaría un LoadAudio de ComfyUI:
    # dict con {"waveform": tensor [1, C, T], "sample_rate": int}
    waveform, sample_rate = torchaudio.load(reference_audio_path)
    if waveform.dim() == 2:
        waveform = waveform.unsqueeze(0)  # -> [1, C, T]
    reference_audio = {"waveform": waveform, "sample_rate": sample_rate}

    # Nombre exacto del método de ejecución del nodo: ComfyUI usa lo que
    # esté declarado en `FUNCTION` dentro de la clase. Por convención en
    # este repo suele ser algo como "generate" / "synthesize".
    func_name = getattr(node_cls, "FUNCTION", None)
    if func_name is None:
        raise RuntimeError(f"La clase {class_key} no define FUNCTION; revisar nodes/voice_clone_node.py")
    func = getattr(node, func_name)

    kwargs = dict(
        text=text,
        reference_audio=reference_audio,
        language=language,
        model_path=model_path,
        device="auto",
        precision="bfloat16",
        attention="auto",
        max_new_tokens=0,
        chunk_length=200,
        temperature=0.7,
        top_p=0.7,
        repetition_penalty=1.2,
        seed=int.from_bytes(os.urandom(4), "little"),
        keep_model_loaded=True,
        compile_model=False,
    )
    if reference_text:
        kwargs["reference_text"] = reference_text

    result = func(**kwargs)

    # ComfyUI nodes devuelven una tupla (audio_dict,) en el output AUDIO
    audio_out = result[0] if isinstance(result, tuple) else result

    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, f"tts_{uuid.uuid4().hex}.wav")
    torchaudio.save(
        out_path,
        audio_out["waveform"].squeeze(0),
        audio_out["sample_rate"],
    )
    return out_path
