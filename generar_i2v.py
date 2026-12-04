
import json
import random
from pathlib import Path

from generar_videos import submit_workflow, wait_for_completion, get_video_result

WORKFLOW_FILE = Path(__file__).parent / "workflow_i2v_api.json"


def generar_i2v(imagen, prompt, duracion=10):
    with WORKFLOW_FILE.open("r", encoding="utf-8") as f:
        workflow = json.load(f)

    # Imagen inicial
    workflow["114"]["inputs"]["image"] = imagen

    # Prompt de movimiento
    workflow["105:104"]["inputs"]["prompt"] = prompt

    # Duración: el workflow utiliza un nodo auxiliar
    # para calcular la cantidad de fotogramas.
    workflow["105:111"]["inputs"]["value"] = duracion

    # Semilla aleatoria
    workflow["105:15"]["inputs"]["noise_seed"] = random.randint(
        0, 2**32 - 1
    )

    # Archivo de salida
    workflow["92"]["inputs"]["filename_prefix"] = (
        "video/FabricaIA_I2V_prueba"
    )

    print("Enviando generación I2V a ComfyUI...")

    prompt_id = submit_workflow(workflow)
    print(f"Prompt ID: {prompt_id}")

    resultado = wait_for_completion(prompt_id)
    video = get_video_result(resultado)

    print("VIDEO I2V GENERADO")
    print(video)

    return video


if __name__ == "__main__":
    from gpu_coordinator import before_comfy, gpu_lock
    with gpu_lock():
        before_comfy()
        generar_i2v(
            imagen="Osito explorador junto al arroyo.png",
            prompt=(
                "Use the reference image as the exact first frame. "
                "Timo, a small spectacled bear, gently walks forward "
                "on two legs beside the forest stream. "
                "Preserve his exact appearance and the 3D animation style. "
                "Natural smooth movement and stable camera. "
                "No dialogue, no voices, no music, no text."
            ),
            duracion=10,
        )
