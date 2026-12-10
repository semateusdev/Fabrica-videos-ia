import copy
import json
import random
import argparse
import time
from datetime import datetime, timezone
from pathlib import Path

from recuperar_generacion import check_generation
from workflow_selector import prepare_scene_workflow


from generar_videos import (
    load_workflow,
    load_master_prompt,
    submit_workflow,
    wait_for_completion,
    get_video_result,
)

class ImageQualityRejected(RuntimeError):
    """A bounded image batch failed quality checks; not a technical error."""


def save_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )
    temporary.replace(path)


def select_image(project_dir, scene, validate_images):
    from generar_imagenes import generate_image
    import hashlib
    from image_validator import validate_image, PROFILE
    scene_id = scene["id"]
    prompt = scene.get("image_prompt") or scene["prompt"]
    folder = project_dir / "imagenes"
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob(f"scene_{scene_id:03d}_*.png"))
    if not validate_images:
        return existing[-1] if existing else generate_image(prompt, project_dir.name, scene_id)
    profile_hash = hashlib.sha256(PROFILE.read_bytes()).hexdigest()
    def fingerprint(image):
        return hashlib.sha256(image.read_bytes()).hexdigest()
    def report_path(image):
        return image.with_suffix(".validation.json")
    def cached(image):
        path = report_path(image)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data.get("prompt") == prompt and data.get("profile_hash") == profile_hash
                and data.get("image_hash") == fingerprint(image)):
            return data.get("evaluation")
        return None
    feedback = ""
    pending = []
    for image in existing:
        evaluation = cached(image)
        if evaluation is None:
            pending.append(image)
        elif evaluation.get("approved") is True:
            print(f"Reutilizando imagen aprobada: {image.name}")
            return image
        else:
            feedback = evaluation.get("feedback", "")
    # Three evaluations per execution; resume starts a new bounded batch.
    for attempt in range(1, 4):
        print(f"Validación de escena {scene_id}: intento {attempt}/3")
        if pending:
            image = pending.pop(0)
        else:
            correction = f". Correct these defects: {feedback}" if feedback else ""
            image = generate_image(prompt + correction, project_dir.name, scene_id)
        # Verify that ComfyUI is idle and has released its model allocations.
        from gpu_coordinator import before_ollama
        before_ollama()
        # V3 uses the profile, not reference pixels; candidate satisfies legacy path check.
        evaluation = validate_image(image, prompt, image)
        save_json(report_path(image), {"prompt": prompt, "profile_hash": profile_hash,
                  "image_hash": fingerprint(image), "evaluation": evaluation})
        if evaluation.get("approved") is True:
            return image
        feedback = evaluation.get("feedback", "")
        print(f"Imagen rechazada: {feedback}")
    raise ImageQualityRejected("Tres imágenes no aprobadas. Reanuda para otros tres intentos o usa --no-validate-images.")


def prepare_channel_workflow(channel, scene, project_dir, master_prompt):
    """Select the channel strategy after the caller enforces its review gates."""
    if channel == 'colombia_antano':
        raise ValueError('Colombia uses the direct T2V production pipeline')
    return prepare_scene_workflow(scene, project_dir, master_prompt)


def generate_project(project_dir, validate_images=None):
    metadata = json.loads((Path(project_dir)/"proyecto.json").read_text(encoding="utf-8"))
    if metadata.get("channel") == "colombia_antano":
        from historical_topic_pipeline import generate_topic_project, PIPELINE
        if metadata.get("pipeline") != PIPELINE:
            raise ValueError("Legacy Colombia I2V projects are preserved but cannot generate under the T2V-only policy")
        return generate_topic_project(project_dir)
    from gpu_coordinator import gpu_lock
    with gpu_lock():
        return _generate_project_locked(project_dir, validate_images)


def _generate_project_locked(project_dir, validate_images=None):
    project_dir = Path(project_dir).resolve()

    metadata_file = project_dir / "proyecto.json"
    scenes_file = project_dir / "escenas.json"

    metadata = json.loads(
        metadata_file.read_text(encoding="utf-8")
    )

    if metadata.get('channel') == 'colombia_antano':
        raise ValueError('Colombia uses the direct T2V production pipeline')

    scenes_data = json.loads(scenes_file.read_text(encoding="utf-8"))
    scenes = scenes_data["scenes"]

    if validate_images is None:
        validate_images = metadata.get("validate_images", True)
    metadata["validate_images"] = validate_images
    save_json(metadata_file, metadata)
    master_prompt = load_master_prompt()

    scene_status = {
        scene["id"]: scene
        for scene in metadata["scenes"]
    }

    for scene in scenes:
        scene_id = scene["id"]
        status = scene_status[scene_id]

        if status["status"] == "completed":
            print(f"Escena {scene_id}: ya completada")
            continue

        print(f"\nGenerando escena {scene_id}...")

        try:
            start = time.time()
            result = None

            # An interrupted or timed-out submission may already be queued.
            if status.get("submission_uncertain") and not status.get("prompt_id"):
                raise RuntimeError("Previous submission outcome is unknown; inspect ComfyUI before retrying")

            # Recuperar un trabajo enviado anteriormente
            previous_id = status.get("prompt_id")

            if previous_id:
                state, previous_result = check_generation(
                    previous_id
                )

                if state == "completed":
                    print("Recuperando video ya generado...")
                    result = previous_result

                elif state == "generating":
                    print("Esperando generación existente...")
                    result = wait_for_completion(previous_id)

                elif state == "unknown":
                    raise RuntimeError(
                        "El trabajo tiene un estado desconocido. "
                        "Revisar ComfyUI antes de continuar."
                    )

                elif state == "not_found":
                    raise RuntimeError(
                        "El trabajo anterior no aparece en ComfyUI. "
                        "No se enviará otro automáticamente."
                    )

                elif state == "failed":
                    raise RuntimeError(
                        "El trabajo anterior falló en ComfyUI."
                    )

            # Enviar un trabajo nuevo solo cuando no existe uno previo
            if result is None:
                from gpu_coordinator import before_comfy
                before_comfy()
                # Automatic references only for Timo; preserve manual references.
                if project_dir.parent.name == "timo" and not scene.get("reference_image"):
                    image = select_image(project_dir, scene, validate_images)
                    if image.parent.resolve() != (project_dir / "imagenes").resolve():
                        raise RuntimeError("Unexpected image output directory")
                    scene["reference_image"] = image.name
                    save_json(scenes_file, scenes_data)
                # Vision validation may have loaded Ollama after image generation.
                before_comfy()
                workflow, mode = prepare_channel_workflow(
                    metadata.get("channel"), scene, project_dir, master_prompt
                )
                print(f"Modo de generación: {mode}")
                status["status"] = "generating"
                metadata["status"] = "generating"
                save_json(metadata_file, metadata)

                # Persist uncertainty before the network call: the request may
                # succeed remotely even when the response never arrives.
                status["submission_uncertain"] = True
                save_json(metadata_file, metadata)
                prompt_id = submit_workflow(workflow)

                status["prompt_id"] = prompt_id
                status.pop("submission_uncertain", None)
                save_json(metadata_file, metadata)

                result = wait_for_completion(prompt_id)

            video = get_video_result(result)


            status["status"] = "completed"
            status.pop("error", None)
            status["video"] = video
            status["duration_minutes"] = round(
                (time.time() - start) / 60, 2
            )
            status["completed_at"] = datetime.now(timezone.utc).isoformat()

            save_json(metadata_file, metadata)

            print(f"Escena {scene_id} completada")
            print(f"Archivo: {video.get('filename')}")

        except Exception as error:
            classification = "rejected" if isinstance(error, ImageQualityRejected) else "technical_error"
            status["status"] = classification
            status["error"] = str(error)
            metadata["status"] = classification
            save_json(metadata_file, metadata)
            raise

    metadata["status"] = "completed"
    save_json(metadata_file, metadata)

    print("\nPROYECTO COMPLETADO")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project_dir")
    parser.add_argument("--validate-images", action=argparse.BooleanOptionalAction, default=None)
    args = parser.parse_args()
    generate_project(args.project_dir, args.validate_images)
