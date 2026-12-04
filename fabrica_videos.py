
import copy
import json
import random
import time

from scene_planner import generate_scenes
from generar_videos import (
    load_workflow,
    load_master_prompt,
    submit_workflow,
    wait_for_completion,
    get_video_result,
)

# Configuracion inicial
STORY = (
    "A spectacled bear explores a Colombian Andean "
    "forest and discovers a hidden waterfall."
)

SCENE_COUNT = 1
SCENE_DURATION = 10
OUTPUT_PREFIX = "video/FabricaIA"


def main():
    print("FABRICA DE VIDEOS IA")
    print("=" * 50)

    # 1. Generar escenas con Ollama
    print("Generando escenas con Ollama...")

    scenes = generate_scenes(
        STORY,
        count=SCENE_COUNT,
        duration=SCENE_DURATION,
    )

    print(json.dumps(
        scenes,
        indent=2,
        ensure_ascii=False,
    ))

    from gpu_coordinator import before_comfy, gpu_lock
    with gpu_lock():
        before_comfy()
        # 2. Cargar workflow y reglas
        template = load_workflow()
        master_prompt = load_master_prompt()

        # 3. Generar videos secuencialmente
        for scene in scenes:
            scene_id = scene["id"]

            workflow = copy.deepcopy(template)

            workflow["140:131"]["inputs"]["prompt"] = (
                master_prompt + "\n\n" + scene["prompt"]
            )

            workflow["140:129"]["inputs"]["noise_seed"] = (
                random.randint(0, 2**63 - 1)
            )

            workflow["140:133"]["inputs"]["value"] = (
                scene["duration_seconds"]
            )

            workflow["92"]["inputs"]["filename_prefix"] = (
                f"{OUTPUT_PREFIX}_escena_{scene_id:03d}"
            )

            print(f"\nGenerando escena {scene_id}...")

            start = time.time()

            prompt_id = submit_workflow(workflow)
            result = wait_for_completion(prompt_id)
            video = get_video_result(result)

            elapsed = (time.time() - start) / 60

            print(f"Escena {scene_id} terminada")
            print(f"Archivo: {video.get('filename')}")
            print(f"Tiempo: {elapsed:.2f} minutos")

        print("\nGENERACION FINALIZADA")


if __name__ == "__main__":
    main()
