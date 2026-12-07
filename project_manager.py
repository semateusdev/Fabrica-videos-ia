
import json
import re
from datetime import datetime
from pathlib import Path

PROJECTS_DIR = Path(__file__).resolve().parent / "proyectos"

CHANNELS = {
    "timo": "Las aventuras de Timo",
    "colombia_antano": "Colombia de antaño",
}


def create_project(channel, name, story, *, channel_snapshot=None, production_request=None, topic_pipeline=None):
    if not re.fullmatch(r'[a-z0-9]+(?:_[a-z0-9]+)*', channel):
        raise ValueError('Identificador de canal no válido')
    if channel not in CHANNELS and (not isinstance(channel_snapshot, dict) or
                                     channel_snapshot.get('id') != channel or
                                     channel_snapshot.get('strategy') not in ('direct_t2v', 'reference_i2v') or
                                     not isinstance(channel_snapshot.get('revision'), int)):
        raise ValueError(f"Canal no válido: {channel}")

    if not isinstance(story, str) or not story.strip():
        raise ValueError("La historia no puede estar vacía")

    if production_request is not None:
        if not isinstance(production_request, dict): raise ValueError('Invalid saved production request')
        count = production_request.get('scenes')
        duration = production_request.get('duration')
        if type(count) is not int or not 1 <= count <= 20 or type(duration) is not int or not 1 <= duration <= 60:
            raise ValueError('Invalid saved production request')
        if 'research' in production_request and type(production_request['research']) is not bool:
            raise ValueError('Invalid saved research setting')
    if topic_pipeline is not None and (topic_pipeline not in ('historical_t2v_v1','reference_i2v_v1') or production_request is None):
        raise ValueError('Invalid topic production pipeline')
    if channel == 'colombia_antano' and topic_pipeline == 'reference_i2v_v1':
        raise ValueError('Colombia only supports direct T2V')

    slug = re.sub(
        r"[^a-z0-9_]+",
        "_",
        name.lower().strip().replace(" ", "_")
    ).strip("_")

    if not slug:
        raise ValueError("El nombre del proyecto no es válido")

    project_dir = PROJECTS_DIR / channel / slug

    # Evitar sobrescribir proyectos existentes
    if project_dir.exists():
        raise FileExistsError(
            f"El proyecto ya existe: {project_dir}"
        )

    project_dir.mkdir(parents=True)

    for folder in ("imagenes", "videos", "final"):
        (project_dir / folder).mkdir()

    (project_dir / "historia.txt").write_text(
        story.strip(),
        encoding="utf-8"
    )

    metadata = {
        "name": name,
        "channel": channel,
        "channel_name": channel_snapshot['name'] if channel_snapshot else CHANNELS[channel],
        "status": "created",
        "created_at": datetime.now().isoformat(
            timespec="seconds"
        ),
        "scenes": []
    }
    if channel_snapshot is not None:
        metadata['channel_snapshot'] = channel_snapshot
    if production_request is not None:
        metadata['production_request'] = {'scenes':count, 'duration':duration}
        if 'research' in production_request:
            metadata['production_request']['research'] = production_request['research']
    if topic_pipeline is not None:
        metadata.update({'pipeline':topic_pipeline, 'topic':story.strip(), 'scene_count':count, 'duration_per_scene':duration})

    (project_dir / "proyecto.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    return project_dir


def save_scenes(project_dir, scenes):
    project_dir = Path(project_dir)

    scenes_file = project_dir / "escenas.json"

    scenes_file.write_text(
        json.dumps(
            {"scenes": scenes},
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    metadata_file = project_dir / "proyecto.json"

    metadata = json.loads(
        metadata_file.read_text(encoding="utf-8")
    )

    metadata["scenes"] = [
        {
            "id": scene["id"],
            "status": "pending"
        }
        for scene in scenes
    ]

    metadata["status"] = "planned"

    metadata_file.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


if __name__ == "__main__":
    project = create_project(
        channel="timo",
        name="prueba_fabrica_001",
        story=(
            "Timo explores a Colombian Andean forest "
            "and discovers a small waterfall."
        )
    )

    print(f"Proyecto creado: {project}")
