import json
import random
import time
from pathlib import Path

import requests


# ============================================================
# CONFIGURACIÓN
# ============================================================

COMFYUI_URL = "http://127.0.0.1:8188"

WORKFLOW_FILE = "workflow_api.json"

# Tiempo entre consultas a ComfyUI mientras genera
POLL_INTERVAL = 10

# Para la primera prueba dejamos solamente 2 videos
MAX_VIDEOS = 40

# Carpeta lógica de salida configurada en SaveVideo
OUTPUT_PREFIX = "video/MiniMax_H3"


# ============================================================
# PROMPTS
# ============================================================

PROMPTS_FILE = "prompts.txt"

MASTER_PROMPT_FILE = "prompt_maestro.txt"

# ============================================================
# FUNCIONES
# ============================================================

def load_prompts():
    with open(PROMPTS_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]

def load_master_prompt():
    with open(MASTER_PROMPT_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()

def load_workflow():
    print(f"Cargando workflow: {WORKFLOW_FILE}")

    with open(WORKFLOW_FILE, "r", encoding="utf-8") as file:
        return json.load(file)


def submit_workflow(workflow):
    response = requests.post(
        f"{COMFYUI_URL}/prompt",
        json={"prompt": workflow},
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if data.get("node_errors"):
        raise RuntimeError(
            f"ComfyUI encontró errores en los nodos:\n"
            f"{json.dumps(data['node_errors'], indent=2)}"
        )

    prompt_id = data.get("prompt_id")

    if not prompt_id:
        raise RuntimeError(
            f"ComfyUI no devolvió prompt_id:\n{data}"
        )

    return prompt_id


def wait_for_completion(prompt_id, timeout=3600):
    print(f"Esperando generación: {prompt_id}")

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:

        response = requests.get(
            f"{COMFYUI_URL}/history/{prompt_id}",
            timeout=30
        )

        response.raise_for_status()

        data = response.json()

        # Mientras está procesando normalmente todavía no aparece
        # información en /history.
        if prompt_id not in data:
            print("  Generando...", flush=True)
            time.sleep(min(POLL_INTERVAL, max(0, deadline - time.monotonic())))
            continue

        result = data[prompt_id]

        # ComfyUI puede registrar errores dentro del resultado.
        status = result.get("status", {})

        if status.get("status_str") == "error":
            raise RuntimeError(
                f"ComfyUI reportó un error:\n"
                f"{json.dumps(result, indent=2)}"
            )

        if status.get("completed") is True:
            return result
        time.sleep(min(POLL_INTERVAL, max(0, deadline - time.monotonic())))

    raise TimeoutError(f"ComfyUI job {prompt_id} exceeded {timeout}s; check history and queue before retrying")


def get_video_result(result):
    outputs = result.get("outputs", {})

    save_video_node = outputs.get("92")

    if not save_video_node:
        raise RuntimeError(
            "El workflow terminó pero no se encontró "
            "la salida del nodo SaveVideo (92)."
        )

    images = save_video_node.get("images", [])

    if not images:
        raise RuntimeError(
            "El nodo SaveVideo terminó pero no devolvió "
            "ningún archivo."
        )

    return images[0]


# ============================================================
# PROGRAMA PRINCIPAL
# ============================================================

def main():

    print("=" * 60)
    print("AUTOMATIZADOR COMFYUI - MINIMAX H3")
    print("=" * 60)
    
    prompts = load_prompts()
    print(f"Prompts encontrados: {len(prompts)}")

    master_prompt = load_master_prompt()
    print(f"Prompt maestro cargado: {len(master_prompt)} caracteres")

    workflow_template = load_workflow()

    total = min(len(prompts), MAX_VIDEOS)

    print(f"Videos a generar: {total}")
    print()

    for index in range(total):

        video_number = index + 1

        print("=" * 60)
        print(f"VIDEO {video_number}/{total}")
        print("=" * 60)

        # ----------------------------------------------------
        # Copiar workflow para no modificar la plantilla
        # ----------------------------------------------------

        workflow = json.loads(
            json.dumps(workflow_template)
        )

        # ----------------------------------------------------
        # Cambiar PROMPT
        # ----------------------------------------------------

        prompt_final = master_prompt + "\n\n" + prompts[index].strip()
        workflow["140:131"]["inputs"]["prompt"] = prompt_final

        # ----------------------------------------------------
        # Generar SEED nuevo
        # ----------------------------------------------------

        seed = random.randint(
            0,
            2**63 - 1
        )

        workflow["140:129"]["inputs"]["noise_seed"] = seed

        # ----------------------------------------------------
        # Duración
        # ----------------------------------------------------

        workflow["140:133"]["inputs"]["value"] = 7

        # ----------------------------------------------------
        # Nombre del archivo
        # ----------------------------------------------------

        workflow["92"]["inputs"]["filename_prefix"] = (
            f"{OUTPUT_PREFIX}_{video_number:03d}"
        )

        print(f"Prompt: {video_number}")
        print(f"Seed: {seed}")
        print("Duración: 7 segundos")
        print()

        # ----------------------------------------------------
        # ENVIAR A COMFYUI
        # ----------------------------------------------------

        prompt_id = submit_workflow(workflow)

        print(f"Enviado a ComfyUI.")
        print(f"Prompt ID: {prompt_id}")
        print()

        # ----------------------------------------------------
        # ESPERAR HASTA QUE TERMINE
        # ----------------------------------------------------

        start_time = time.time()

        result = wait_for_completion(prompt_id)

        elapsed = time.time() - start_time

        # ----------------------------------------------------
        # OBTENER VIDEO
        # ----------------------------------------------------

        video = get_video_result(result)

        print()
        print("GENERACIÓN TERMINADA")
        print(f"Archivo:   {video.get('filename')}")
        print(f"Subcarpeta: {video.get('subfolder')}")
        print(f"Tipo:      {video.get('type')}")
        print(f"Tiempo:    {elapsed / 60:.2f} minutos")
        print()

        # ----------------------------------------------------
        # SIGUIENTE VIDEO
        # ----------------------------------------------------

        if video_number < total:
            print("Pasando al siguiente video...")
            print()


if __name__ == "__main__":
    from gpu_coordinator import before_comfy, gpu_lock
    with gpu_lock():
        before_comfy()
        main()