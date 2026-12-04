
import json
import re
from datetime import datetime
from pathlib import Path

PROJECTS_DIR = Path(__file__).resolve().parent / "proyectos"

CHANNELS = {
    "timo": "Las aventuras de Timo",
    "colombia_antano": "Colombia de antaño",
}


def create_project(channel, name, story):
    if channel not in CHANNELS:
        raise ValueError(f"Canal no válido: {channel}")

    if not isinstance(story, str) or not story.strip():
        raise ValueError("La historia no puede estar vacía")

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
        "channel_name": CHANNELS[channel],
        "status": "created",
        "created_at": datetime.now().isoformat(
            timespec="seconds"
        ),
        "scenes": []
    }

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
