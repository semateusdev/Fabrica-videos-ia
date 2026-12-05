
import json
import subprocess
import sys
from pathlib import Path

import requests

from generar_videos import COMFYUI_URL
from media_tools import resolve_media_tool


def montar_video(project_dir):
    project_dir = Path(project_dir).resolve()

    metadata = json.loads(
        (project_dir / "proyecto.json").read_text(
            encoding="utf-8"
        )
    )

    scenes = sorted(
        metadata["scenes"],
        key=lambda scene: scene["id"]
    )

    if not scenes:
        raise ValueError("El proyecto no tiene escenas")

    if any(s["status"] != "completed" for s in scenes):
        raise RuntimeError(
            "Todas las escenas deben estar completadas"
        )

    videos_dir = project_dir / "videos"
    videos_dir.mkdir(exist_ok=True)

    # Descargar los clips registrados en ComfyUI
    local_videos = []

    for scene in scenes:
        video = scene["video"]

        filename = video["filename"]
        subfolder = video.get("subfolder", "")
        file_type = video.get("type", "output")

        destination = videos_dir / f"escena_{scene['id']:03d}.mp4"

        if not destination.exists():
            print(f"Recuperando escena {scene['id']}...")

            with requests.get(
                f"{COMFYUI_URL}/view",
                params={
                    "filename": filename,
                    "subfolder": subfolder,
                    "type": file_type,
                },
                stream=True,
                timeout=120,
            ) as response:
                response.raise_for_status()

                with destination.open("wb") as output:
                    for chunk in response.iter_content(
                        chunk_size=1024 * 1024
                    ):
                        if chunk:
                            output.write(chunk)

        local_videos.append(destination)

    # Crear lista para FFmpeg
    concat_file = videos_dir / "concat.txt"

    concat_file.write_text(
        "".join(
            f"file '{video.as_posix()}'\n"
            for video in local_videos
        ),
        encoding="utf-8"
    )

    final_dir = project_dir / "final"
    final_dir.mkdir(exist_ok=True)

    output_file = final_dir / "video_final.mp4"

    if output_file.exists():
        print(f"Usando montaje existente: {output_file}")
        return output_file

    command = [
        resolve_media_tool("ffmpeg"),
        "-n",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_file),
        "-c", "copy",
        str(output_file),
    ]

    print("Uniendo escenas con FFmpeg...")

    subprocess.run(command, check=True)

    print(f"\nVIDEO FINAL: {output_file}")

    return output_file


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(
            "Uso: python montar_video.py "
            "<ruta_del_proyecto>"
        )
        sys.exit(1)

    montar_video(sys.argv[1])
