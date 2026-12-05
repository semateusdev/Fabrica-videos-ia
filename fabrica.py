
import argparse
import json
from pathlib import Path

from project_manager import create_project
from planificar_proyecto import plan_project
from generar_proyecto import generate_project
from montar_video import montar_video


def ejecutar_fabrica(
    channel,
    name,
    story,
    scenes=2,
    duration=10,
    validate_images=None,
):
    print("=" * 60)
    print("FABRICA DE VIDEOS IA")
    print("=" * 60)

    # 1. Crear proyecto
    print("\n[1/4] Creando proyecto...")

    project_dir = create_project(
        channel=channel,
        name=name,
        story=story,
    )

    print(f"Proyecto: {project_dir}")

    # 2. Planificar escenas con Ollama
    print("\n[2/4] Planificando escenas...")

    plan_project(
        project_dir,
        count=scenes,
        duration=duration,
    )

    # 3. Generar videos con ComfyUI
    print("\n[3/4] Generando videos...")

    generate_project(project_dir, validate_images)

    # 4. Montar video final con FFmpeg
    print("\n[4/4] Montando video final...")

    final_video = montar_video(project_dir)
    if channel == 'timo':
        from audio_production import deliver_timo_audio
        final_video, _ = deliver_timo_audio(project_dir)

    print("\n" + "=" * 60)
    print("PROYECTO FINALIZADO")
    print("=" * 60)
    print(f"Video: {final_video}")

    return final_video


def reanudar_fabrica(project_dir, validate_images=None):
    project_dir = Path(project_dir).resolve()

    metadata_file = project_dir / "proyecto.json"
    scenes_file = project_dir / "escenas.json"

    if not metadata_file.is_file():
        raise FileNotFoundError(
            f"No existe el proyecto: {metadata_file}"
        )

    metadata = json.loads(
        metadata_file.read_text(encoding="utf-8")
    )

    if metadata.get("channel") == "colombia_antano":
        from historical_topic_pipeline import resume_topic
        return resume_topic(project_dir)

    if not scenes_file.is_file():
        raise FileNotFoundError(
            f"El proyecto no tiene escenas: {scenes_file}"
        )

    print("=" * 60)
    print("REANUDANDO FABRICA IA")
    print("=" * 60)
    print(f"Proyecto: {project_dir.name}")

    pending = [
        scene for scene in metadata["scenes"]
        if scene["status"] != "completed"
    ]

    print(f"Escenas pendientes: {len(pending)}")

    if pending:
        generate_project(project_dir, validate_images)

    final_video = project_dir / "final" / "video_final.mp4"

    if not final_video.is_file():
        final_video = montar_video(project_dir)
    if metadata.get('channel') == 'timo':
        from audio_production import deliver_timo_audio
        final_video, _ = deliver_timo_audio(project_dir)

    print("\nPROYECTO FINALIZADO")
    print(f"Video: {final_video}")

    return final_video



def main():
    parser = argparse.ArgumentParser(
        description="Fabrica local de videos IA",
        epilog="Ejemplos: --flujo colombia --tema \"Tranvia de Bogota\" --escenas 3 --duracion 5 | --flujo timo --nombre aventura --historia historia.txt | --reanudar RUTA"
    )

    parser.add_argument(
        "--channel", "--flujo",
        required=False,
        choices=["timo", "colombia", "colombia_antano", "canal_misterio"],
        help="Flujo: colombia o timo",
    )

    parser.add_argument("--topic", "--tema", help="Tema para produccion historica autonoma")
    parser.add_argument("--plan-only", action="store_true", help="Planificar Colombia sin generar video")
    parser.add_argument("--no-research", action="store_true", help="Omitir investigacion externa opcional")

    parser.add_argument(
        "--name", "--nombre",
        required=False,
    )

    parser.add_argument(
        "--story-file", "--historia",
        required=False,
        help="Archivo TXT con la historia",
    )

    parser.add_argument(
        "--scenes", "--escenas",
        type=int,
        default=None,
    )

    parser.add_argument(
        "--duration", "--duracion",
        type=int,
        default=10,
    )

    parser.add_argument(
        "--resume", "--reanudar",
        help="Ruta de un proyecto existente para reanudarlo",
    )

    parser.add_argument("--validate-images", "--validar-imagenes", action=argparse.BooleanOptionalAction, default=None,
                        help="Validar imágenes automáticas de Timo (por defecto sí)")
    args = parser.parse_args()


    if args.channel == "colombia":
        args.channel = "colombia_antano"
    if args.topic and not args.channel:
        args.channel = "colombia_antano"

    if args.resume:
        reanudar_fabrica(args.resume, args.validate_images)
        return

    if args.channel == "colombia_antano" and args.topic:
        from historical_topic_pipeline import produce
        if args.scenes is not None and args.scenes < 1 or args.duration < 1:
            parser.error("--scenes y --duration deben ser mayores que cero")
        options = {}
        if args.plan_only:
            options['plan_only'] = True
        if args.no_research:
            options['research'] = False
        produce(args.topic, name=args.name, count=args.scenes or 3, duration=args.duration, **options)
        return

    if not all((args.channel, args.name, args.story_file)):
        parser.error(
            "Para crear un proyecto nuevo debes indicar "
            "--channel, --name y --story-file"
        )


    if args.scenes is not None and args.scenes < 1 or args.duration < 1:
        parser.error(
            "--scenes y --duration deben ser mayores que cero"
        )

    if args.channel == "colombia_antano":
        parser.error("Colombia requiere --topic para investigacion autonoma y T2V")

    story = Path(args.story_file).read_text(
        encoding="utf-8"
    ).strip()

    if not story:
        parser.error("El archivo de historia está vacío")

    ejecutar_fabrica(
        channel=args.channel,
        name=args.name,
        story=story,
        scenes=args.scenes or 2,
        duration=args.duration,
        validate_images=args.validate_images,
    )


if __name__ == "__main__":
    main()
