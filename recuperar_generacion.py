
import requests

from generar_videos import COMFYUI_URL


def check_generation(prompt_id):
    """Consulta el estado de un trabajo existente en ComfyUI."""

    response = requests.get(
        f"{COMFYUI_URL}/history/{prompt_id}",
        timeout=30
    )
    response.raise_for_status()

    history = response.json()

    if prompt_id in history:
        result = history[prompt_id]
        status = result.get("status", {})

        if status.get("status_str") == "error":
            return "failed", result

        if status.get("completed") is True:
            return "completed", result

        return "unknown", result

    response = requests.get(
        f"{COMFYUI_URL}/queue",
        timeout=30
    )
    response.raise_for_status()

    queue = response.json()

    for queue_name in ("queue_running", "queue_pending"):
        for item in queue.get(queue_name, []):
            if len(item) > 1 and item[1] == prompt_id:
                return "generating", None

    return "not_found", None
