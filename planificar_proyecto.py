
import json
import sys
from pathlib import Path

from scene_planner import generate_scenes
from project_manager import save_scenes


def plan_project(project_dir, count=2, duration=10):
    project_dir = Path(project_dir).resolve()

    story_file = project_dir / "historia.txt"
    metadata_file = project_dir / "proyecto.json"

    if not story_file.is_file():
        raise FileNotFoundError(
            f"No se encontró la historia: {story_file}"
        )

    if not metadata_file.is_file():
        raise FileNotFoundError(
            f"No se encontró el proyecto: {metadata_file}"
        )

    metadata = json.loads(
        metadata_file.read_text(encoding="utf-8")
    )

    channel = metadata["channel"]

    print(f"Canal: {channel}")

    story = story_file.read_text(
        encoding="utf-8"
    ).strip()

    if not story:
        raise ValueError("La historia está vacía")

    print(f"Planificando: {project_dir.name}")
    print(f"Escenas solicitadas: {count}")
    print(f"Duración por escena: {duration} segundos")

    if channel == "colombia_antano":
        raise ValueError("Use fabrica.py --topic para planificar Colombia")
    else:
        snapshot = metadata.get('channel_snapshot')
        options = {'channel_config':snapshot} if snapshot else {}
        scenes = generate_scenes(
            story, count=count, duration=duration, channel=channel,
            **options,
        )

    if channel == 'timo':
        from audio_production import plan_scene_sounds
        for scene in scenes:
            scene['sound_plan'] = plan_scene_sounds(scene, scene['duration_seconds'])
    save_scenes(project_dir, scenes)

    print("\nESCENAS GUARDADAS")
    print(json.dumps(
        {"scenes": scenes},
        indent=2,
        ensure_ascii=False
    ))

    print(f"\nArchivo: {project_dir / 'escenas.json'}")

    return scenes


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(
            "Uso: python planificar_proyecto.py "
            "<ruta_del_proyecto>"
        )
        sys.exit(1)

    plan_project(sys.argv[1])
