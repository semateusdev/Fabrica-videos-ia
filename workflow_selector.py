
import copy
import json
import random
from pathlib import Path

from generar_videos import load_workflow

import requests

BASE_DIR = Path(__file__).resolve().parent

I2V_WORKFLOW = BASE_DIR / "workflow_i2v_api.json"


COMFYUI_URL = "http://127.0.0.1:8188"

def upload_reference_image(image_path):
    image_path = Path(image_path)

    with image_path.open("rb") as image_file:
        response = requests.post(
            f"{COMFYUI_URL}/upload/image",
            files={
                "image": (
                    image_path.name,
                    image_file,
                    "application/octet-stream",
                )
            },
            data={
                "type": "input",
                "overwrite": "true",
            },
            timeout=120,
        )

    response.raise_for_status()

    result = response.json()

    return result["name"]



def prepare_scene_workflow(
    scene,
    project_dir,
    master_prompt,
):
    project_dir = Path(project_dir)
    metadata_path = project_dir / "proyecto.json"
    if metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata.get("channel") == "colombia_antano":
            raise ValueError("Colombia projects use the direct T2V production pipeline")

    scene_id = scene["id"]
    image_name = scene.get("reference_image")

    # Seleccionar el tipo de generación
    if image_name:
        image_path = project_dir / "imagenes" / image_name

        if not image_path.is_file():
            raise FileNotFoundError(
                f"No existe la imagen de referencia: {image_path}"
            )

        # Por ahora, la imagen debe estar registrada
        # también en la carpeta input de ComfyUI.
        with I2V_WORKFLOW.open("r", encoding="utf-8") as file:
            workflow = json.load(file)

        uploaded_image = upload_reference_image(image_path)

        workflow["114"]["inputs"]["image"] = uploaded_image

        workflow["105:104"]["inputs"]["prompt"] = (
            master_prompt + "\n\n" + scene["prompt"]
        )

        workflow["105:111"]["inputs"]["value"] = (
            scene["duration_seconds"]
        )

        workflow["105:15"]["inputs"]["noise_seed"] = (
            random.randint(0, 2**32 - 1)
        )

        mode = "I2V"

    else:
        workflow = copy.deepcopy(load_workflow())

        workflow["140:131"]["inputs"]["prompt"] = (
            master_prompt + "\n\n" + scene["prompt"]
        )

        workflow["140:129"]["inputs"]["noise_seed"] = (
            random.randint(0, 2**63 - 1)
        )

        workflow["140:133"]["inputs"]["value"] = (
            scene["duration_seconds"]
        )

        mode = "T2V"

    workflow["92"]["inputs"]["filename_prefix"] = (
        f"video/FabricaIA_{project_dir.name}_"
        f"escena_{scene_id:03d}"
    )

    return workflow, mode


