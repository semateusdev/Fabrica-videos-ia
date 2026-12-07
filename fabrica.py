
import argparse
import json
from pathlib import Path

from project_manager import create_project
from planificar_proyecto import plan_project
from generar_proyecto import generate_project
from montar_video import montar_video


def legacy_cli_defaults(snapshot):
    """Retain old CLI defaults until each corresponding registry field changes."""
    from backend.channel_registry import revisions
    channel = snapshot['id']
    if channel not in ('timo', 'colombia_antano'):
        raise ValueError('Not a legacy channel')
    rows = sorted((row for row in revisions(channel) if row['revision'] <= snapshot['revision']),
                  key=lambda row: row['revision'])
    if not rows or rows[-1]['revision'] != snapshot['revision']:
        raise ValueError('Missing channel configuration history')
    migration = {'default_scene_count':3, 'default_scene_duration':10 if channel == 'timo' else 5}
    historical_cli = {'default_scene_count':2 if channel == 'timo' else 3, 'default_scene_duration':10}
    defaults = {}
    for key in historical_cli:
        values = [row['configuration'].get(key, migration[key]) for row in rows]
        changed = any(value != values[0] for value in values[1:])
        defaults[key] = snapshot[key] if changed else historical_cli[key]
    return defaults['default_scene_count'], defaults['default_scene_duration']


def ejecutar_fabrica(
    channel,
    name,
    story,
    scenes=2,
    duration=10,
    validate_images=None,
    channel_snapshot=None,
):
    print("=" * 60)
    print("FABRICA DE VIDEOS IA")
    print("=" * 60)

    # 1. Crear proyecto
    print("\n[1/4] Creando proyecto...")

    options = {'channel_snapshot': channel_snapshot, 'production_request': {'scenes':scenes, 'duration':duration}} if channel_snapshot else {}
    project_dir = create_project(
        channel=channel,
        name=name,
        story=story,
        **options,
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
        from audio_production import deliver_timo_audio, timo_channel_audio_settings
        final_video, _ = deliver_timo_audio(project_dir, timo_channel_audio_settings(channel_snapshot)) if channel_snapshot else deliver_timo_audio(project_dir)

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

    if metadata.get("channel") == "colombia_antano" or metadata.get('pipeline') in ('historical_t2v_v1', 'reference_i2v_v1'):
        from historical_topic_pipeline import resume_topic
        return resume_topic(project_dir)

    if not scenes_file.is_file():
        request = metadata.get('production_request')
        snapshot = metadata.get('channel_snapshot')
        if metadata.get('channel') == 'timo' and isinstance(request, dict) and isinstance(snapshot, dict):
            count, duration = request.get('scenes'), request.get('duration')
            if type(count) is not int or not 1 <= count <= 20 or type(duration) is not int or not 1 <= duration <= 60:
                raise ValueError('Invalid saved production request')
            plan_project(project_dir, count=count, duration=duration)
            metadata = json.loads(metadata_file.read_text(encoding='utf-8'))
        else:
            raise FileNotFoundError(f"El proyecto no tiene escenas: {scenes_file}")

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
        from audio_production import deliver_timo_audio, timo_channel_audio_settings
        snapshot = metadata.get('channel_snapshot')
        final_video, _ = deliver_timo_audio(project_dir, timo_channel_audio_settings(snapshot)) if snapshot else deliver_timo_audio(project_dir)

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
        help="Identificador de canal registrado (o colombia / timo)",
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
        default=None,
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

    # Preserve legacy CLI defaults until their corresponding channel defaults
    # are explicitly changed; capture all other settings at this revision.
    legacy_snapshot = None
    if args.channel in ('timo', 'colombia_antano'):
        from backend.channel_registry import get as get_channel
        legacy_snapshot = get_channel(args.channel)
        if not legacy_snapshot:
            parser.error('Canal no encontrado en el registro')
        if legacy_snapshot['archived']:
            parser.error('El canal está archivado')
        if not legacy_snapshot['production_available']:
            parser.error('La configuración del canal no permite producir')
        if any(legacy_snapshot.get(key) is not None for key in ('llm_provider', 'llm_model', 'llm_reasoning', 'llm_max_tokens')):
            from llm_provider import ProviderError, load_config, validate_channel_llm
            try:
                validate_channel_llm(load_config(), legacy_snapshot)
            except ProviderError:
                parser.error('El modelo configurado ya no está disponible')

    if args.channel and args.channel not in ('timo', 'colombia_antano'):
        import re
        from backend.channel_registry import get as get_channel
        from llm_provider import ProviderError, load_config, validate_channel_llm
        if not re.fullmatch(r'[a-z0-9]+(?:_[a-z0-9]+)*', args.channel) or len(args.channel) > 64:
            parser.error('Identificador de canal no válido')
        snapshot = get_channel(args.channel)
        if not snapshot: parser.error('Canal no encontrado en el registro')
        if snapshot['archived']: parser.error('El canal está archivado')
        if not snapshot['production_available']: parser.error('La estrategia o sus recursos no están disponibles; revisa la configuración del canal')
        try: validate_channel_llm(load_config(), snapshot)
        except ProviderError: parser.error('El modelo configurado ya no está disponible')
        if snapshot['input_type'] == 'story':
            if not args.story_file: parser.error('Este canal requiere --historia')
            text = Path(args.story_file).read_text(encoding='utf-8').strip()
        else:
            text = (args.topic or '').strip()
        if not text: parser.error('Indica un tema o historia no vacíos')
        count = args.scenes if args.scenes is not None else snapshot['default_scene_count']
        duration = args.duration if args.duration is not None else snapshot['default_scene_duration']
        from production_strategies import strategy
        capability = strategy(snapshot['strategy'])
        limits = capability['duration_seconds']
        if not 1 <= count <= 20 or not limits['min'] <= duration <= limits['max']:
            parser.error(f"Las escenas deben estar entre 1 y 20 y la duración entre {limits['min']} y {limits['max']} segundos")
        from historical_topic_pipeline import produce
        produce(text, name=args.name, count=count, duration=duration, plan_only=args.plan_only,
                research=False if args.no_research else None, channel_snapshot=snapshot)
        return

    if legacy_snapshot and (args.duration is None or args.scenes is None):
        default_count, default_duration = legacy_cli_defaults(legacy_snapshot)
    else:
        default_count, default_duration = (3 if args.channel == 'colombia_antano' else 2), 10
    if args.duration is None:
        args.duration = default_duration

    if args.channel == "colombia_antano" and args.topic:
        from historical_topic_pipeline import produce
        if args.scenes is not None and args.scenes < 1 or args.duration < 1:
            parser.error("--scenes y --duration deben ser mayores que cero")
        options = {'channel_snapshot': legacy_snapshot}
        if args.plan_only:
            options['plan_only'] = True
        if args.no_research:
            options['research'] = False
        produce(args.topic, name=args.name, count=args.scenes if args.scenes is not None else default_count, duration=args.duration, **options)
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

    options = {'channel_snapshot': legacy_snapshot} if legacy_snapshot else {}
    ejecutar_fabrica(
        channel=args.channel,
        name=args.name,
        story=story,
        scenes=args.scenes if args.scenes is not None else default_count,
        duration=args.duration,
        validate_images=args.validate_images,
        **options,
    )


if __name__ == "__main__":
    main()
