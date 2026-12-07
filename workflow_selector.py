
import copy
import json
import random
from pathlib import Path

from generar_videos import load_workflow

import requests

BASE_DIR = Path(__file__).resolve().parent

I2V_WORKFLOW = BASE_DIR / "workflow_i2v_api.json"


COMFYUI_URL = "http://127.0.0.1:8188"

def upload_reference_image(image_path, *, overwrite=True):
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
                "overwrite": "true" if overwrite else "false",
            },
            timeout=120,
        )

    response.raise_for_status()

    result = response.json()

    name = result["name"]
    if not isinstance(name, str) or not name or len(name) > 255 or any(c in name for c in ('/', '\\', '\x00', '\r', '\n')):
        raise ValueError('Invalid uploaded image name')
    return name


def build_reference_i2v(scene, project_name, uploaded_image, seed=None, lora='turbo', generation_format='vertical'):
    """Build only the approved existing I2V graph; never accept user graphs."""
    from historical_t2v_workflow import frame_count_for_duration
    if not project_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in project_name):
        raise ValueError('Invalid project name')
    if not isinstance(uploaded_image, str) or not uploaded_image or any(c in uploaded_image for c in ('/', '\\', '\x00', '\r', '\n')):
        raise ValueError('Invalid uploaded image name')
    prompt = scene.get('t2v_prompt_en')
    if not isinstance(prompt, str) or not prompt.strip(): raise ValueError('Missing I2V prompt')
    duration = scene.get('duration_seconds')
    frame_count_for_duration(duration)
    graph = json.loads(I2V_WORKFLOW.read_text(encoding='utf-8-sig'))
    required = {'92':'SaveVideo', '114':'LoadImage', '105:104':'MiniMaxH3ImageToVideo',
                '105:111':'PrimitiveFloat', '105:15':'RandomNoise', '105:121':'LoraLoaderModelOnly'}
    if any(graph.get(key, {}).get('class_type') != kind for key, kind in required.items()):
        raise ValueError('Incompatible approved reference I2V workflow')
    from production_strategies import configure_generation_format
    configure_generation_format(graph, '105:104', generation_format)
    if graph['105:104']['inputs'].get('first_frame') != ['114', 0]:
        raise ValueError('Approved I2V workflow does not use its reference image')
    if lora not in ('turbo', 'none'):
        raise ValueError('Unsupported I2V LoRA')
    if lora == 'none':
        if (graph.get('105:9', {}).get('class_type') != 'BasicScheduler' or
                graph.get('105:16', {}).get('class_type') != 'BasicGuider' or
                graph.get('105:124', {}).get('class_type') != 'PrimitiveInt'):
            raise ValueError('Incompatible approved reference I2V scheduler')
        graph['105:9']['inputs'].update(model=['105:6', 0], steps=['105:124', 0])
        graph['105:16']['inputs']['model'] = ['105:6', 0]
        for key in ('105:121', '105:122', '105:123', '105:125', '105:126'):
            graph.pop(key, None)
    graph['114']['inputs']['image'] = uploaded_image
    graph['105:104']['inputs']['prompt'] = prompt.strip()
    graph['105:111']['inputs']['value'] = float(duration)
    graph['105:15']['inputs']['noise_seed'] = random.randrange(2**32) if seed is None else seed
    graph['92']['inputs']['filename_prefix'] = f'video/FabricaIA_{project_name}_escena_{scene["id"]:03d}'
    return graph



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


