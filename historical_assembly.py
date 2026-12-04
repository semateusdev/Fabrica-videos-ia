"""Verified, non-overwriting assembly for historical clips."""
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path
from media_tools import resolve_media_tool


def probe_video(path, ffprobe='ffprobe', timeout=60):
    ffprobe = resolve_media_tool('ffprobe', ffprobe)
    result = subprocess.run([ffprobe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                            capture_output=True, text=True, check=True, timeout=timeout)
    data = json.loads(result.stdout)
    streams = data.get('streams', [])
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    duration = float(data.get('format', {}).get('duration', 0))
    if not video or not math.isfinite(duration) or duration <= 0 or not video.get('width') or not video.get('height'):
        raise ValueError('Invalid video streams or duration')
    return {'duration':duration, 'width':video['width'], 'height':video['height'],
            'has_audio':any(s.get('codec_type') == 'audio' for s in streams)}


def assemble(clips, output, width=576, height=1024, aspect='pad', audio='mute', ffmpeg='ffmpeg', ffprobe='ffprobe', timeout=600, disclosure=None):
    ffmpeg = resolve_media_tool('ffmpeg', ffmpeg)
    ffprobe = resolve_media_tool('ffprobe', ffprobe)
    clips = [Path(p).resolve(strict=True) for p in clips]
    output = Path(output).resolve()
    if not clips or output.exists():
        raise ValueError('Clips required and output must not exist')
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ValueError('Dimensions must be positive even integers')
    if aspect not in ('pad', 'crop') or audio not in ('mute', 'ambient'):
        raise ValueError('Unsupported aspect or audio policy')
    if disclosure is not None and (not isinstance(disclosure,str) or not disclosure.strip() or len(disclosure)>180 or any(ord(c)<32 for c in disclosure)):
        raise ValueError('Invalid on-screen disclosure')
    probes = [probe_video(path, ffprobe) for path in clips]
    if audio == 'ambient' and any(not p['has_audio'] for p in probes):
        raise ValueError('Ambient policy requires an audio stream in every clip')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.assemble-', dir=output.parent) as folder:
        temporary = Path(folder) / 'final.mp4'
        fontfile=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'arial.ttf'
        if disclosure and not fontfile.is_file(): raise FileNotFoundError('Arial font required for video disclosure overlay')
        textfile=Path(folder)/'disclosure.txt'
        if disclosure: textfile.write_text(disclosure.strip().replace('\n',' '),encoding='utf-8')
        def filter_path(path): return str(path.resolve()).replace('\\','/').replace(':','\\:')
        filters = []
        for i in range(len(clips)):
            scale = 'decrease' if aspect == 'pad' else 'increase'
            finish = f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2' if aspect == 'pad' else f'crop={width}:{height}'
            video_filter=f'[{i}:v]scale={width}:{height}:force_original_aspect_ratio={scale},{finish},setsar=1,fps=24,setpts=PTS-STARTPTS'
            if disclosure:
                video_filter+=f",drawtext=fontfile='{filter_path(fontfile)}':textfile='{filter_path(textfile)}':fontsize={max(16,width//30)}:fontcolor=white:box=1:boxcolor=black@0.68:boxborderw=10:x=16:y=16"
            filters.append(video_filter+f'[v{i}]')
            if audio == 'ambient':
                filters.append(f'[{i}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}]')
        inputs = ''.join(f'[v{i}]' + (f'[a{i}]' if audio == 'ambient' else '') for i in range(len(clips)))
        filters.append(inputs + f'concat=n={len(clips)}:v=1:a={1 if audio == "ambient" else 0}[vout]' + ('[aout]' if audio == 'ambient' else ''))
        command = [ffmpeg, '-nostdin', '-v', 'error']
        for clip in clips: command += ['-i', str(clip)]
        command += ['-filter_complex', ';'.join(filters), '-map', '[vout]', '-c:v', 'libx264', '-pix_fmt', 'yuv420p']
        command += ['-map', '[aout]', '-c:a', 'aac'] if audio == 'ambient' else ['-an']
        command += ['-n', str(temporary)]
        subprocess.run(command, check=True, timeout=timeout)
        result = probe_video(temporary, ffprobe)
        if result['width'] != width or result['height'] != height or result['has_audio'] != (audio == 'ambient'):
            raise ValueError('Output stream verification failed')
        expected = sum(p['duration'] for p in probes)
        if abs(result['duration'] - expected) > max(0.5, 0.05 * expected):
            raise ValueError('Output duration differs from input duration')
        # Link rather than replace so a concurrent creator cannot be overwritten.
        os.link(temporary, output)
    return result
