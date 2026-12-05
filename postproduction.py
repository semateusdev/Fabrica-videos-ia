"""Offline, non-destructive postproduction of an existing audio delivery."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from audio_production import probe, run, sha
from media_tools import resolve_media_tool

DEFAULTS = {
    'colombia_antano': {'subtitles': True, 'subtitle_mode': 'burn', 'thumbnail': True, 'profile': 'source', 'branding': None, 'remove_top_label': False},
    'timo': {'subtitles': False, 'subtitle_mode': 'burn', 'thumbnail': False, 'profile': 'source', 'branding': None, 'remove_top_label': False},
}
PROFILES = {'source': None, 'vertical_720': 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2'}


def audio_signature(path):
    ffmpeg = resolve_media_tool('ffmpeg')
    result = run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                  '-f', 'hash', '-hash', 'sha256', '-'], 600)
    stream = next(s for s in probe(path)['streams'] if s['codec_type'] == 'audio')
    return {'decoded_sha256': result.stdout.strip(), 'start_time': float(stream.get('start_time', 0)),
            'duration': float(stream['duration']), 'sample_rate': stream['sample_rate'],
            'channels': stream['channels']}


def stamp(seconds):
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f'{hours:02}:{minutes:02}:{sec:02},{ms:03}'


def subtitles(project, fingerprint):
    scenes = {s['id']: s for s in json.loads((project / 'escenas.json').read_text(encoding='utf-8'))['scenes']}
    lines = []
    for rec in fingerprint['narrations']:
        text = scenes[rec['id']]['narration_es'].strip()
        if hashlib.sha256(text.encode()).hexdigest() != rec['text_sha256']:
            raise ValueError('Narration text does not match the audio delivery')
        if not 0 <= rec['start'] < rec['end'] <= rec['start'] + rec['scene_duration'] + 0.001:
            raise ValueError('Invalid narration timing')
        words = text.split()
        chunks = [' '.join(words[i:i + 4]) for i in range(0, len(words), 4)]
        weights = [max(1, sum(len(word.strip('.,;:¿?¡!')) for word in chunk.split())) for chunk in chunks]
        total = sum(weights)
        elapsed = 0
        for chunk, weight in zip(chunks, weights):
            start = rec['start'] + (rec['end'] - rec['start']) * elapsed / total
            elapsed += weight
            end = rec['start'] + (rec['end'] - rec['start']) * elapsed / total
            lines.append(f"{len(lines) + 1}\n{stamp(start)} --> {stamp(end)}\n{chunk}\n")
    return '\n'.join(lines)


def export(project, source, channel, options):
    project, source = Path(project).resolve(), Path(source).resolve()
    settings = dict(DEFAULTS[channel])
    if set(options) - set(settings):
        raise ValueError('Unknown postproduction settings')
    settings.update(options)
    if settings['profile'] not in PROFILES:
        raise ValueError('Unknown export profile')
    if settings['subtitle_mode'] not in ('burn', 'selectable'):
        raise ValueError('Unknown subtitle mode')
    if channel == 'timo' and settings['subtitles']:
        raise ValueError('Timo does not allow subtitles')
    if channel == 'timo' and settings['remove_top_label']:
        raise ValueError('Top label removal is only supported for Colombia')
    checkpoint = source.with_suffix('.audio.json')
    record = json.loads(checkpoint.read_text(encoding='utf-8'))
    if sha(source) != record['final_sha256']:
        raise ValueError('Audio delivery checksum mismatch')
    fingerprint = record['fingerprint']
    if channel == 'timo':
        audio_settings = fingerprint['settings']
        if any(audio_settings.get(k) for k in ('narration', 'dialogue', 'human_voices', 'music', 'original_audio')):
            raise ValueError('Timo audio delivery violates its channel policy')
    elif 'narrations' not in fingerprint:
        raise ValueError('Expected a Colombia narration delivery')
    brand = Path(settings['branding']).resolve() if settings['branding'] else None
    brand_hash = sha(brand) if brand else None
    subtitle_text = subtitles(project, fingerprint) if settings['subtitles'] else None
    key_data = {'source_sha256': sha(source), 'channel': channel, 'settings': {**settings, 'branding': brand_hash},
                'subtitle_sha256': hashlib.sha256(subtitle_text.encode()).hexdigest() if subtitle_text else None, 'version': 7}
    key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()[:20]
    folder = project / 'postproduction'; folder.mkdir(exist_ok=True)
    target = folder / f'export_{key}.mp4'; meta = folder / f'export_{key}.json'
    if target.exists() or meta.exists():
        if not target.exists() or not meta.exists() or json.loads(meta.read_text(encoding='utf-8'))['sha256'] != sha(target):
            raise ValueError('Incomplete or altered postproduction export')
        return target
    ffmpeg = resolve_media_tool('ffmpeg')
    before = audio_signature(source)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        temp = Path(temporary); output = temp / 'output.mp4'
        args = [ffmpeg, '-nostdin', '-v', 'error', '-i', str(source)]
        if brand: args += ['-loop', '1', '-i', str(brand)]
        if subtitle_text:
            srt = temp / 'subtitles.srt'; srt.write_text(subtitle_text, encoding='utf-8')
            args += ['-i', str(srt)]
        vf = PROFILES[settings['profile']]
        filters = []
        if settings['remove_top_label']:
            filters.append('crop=iw:ih-42:0:42,scale=iw:ih+42')
        if vf: filters.append(vf)
        if subtitle_text and settings['subtitle_mode'] == 'burn':
            filters.append("subtitles=filename=subtitles.srt:force_style='FontName=Arial,FontSize=10,Bold=1,Outline=1.2,Shadow=1,MarginV=38'")
        if brand:
            prefix = '[0:v]' + (','.join(filters) if filters else 'null') + '[base];'
            args += ['-filter_complex', prefix + '[1:v]scale=290:-1[logo];[base][logo]overlay=W-w-12:50:shortest=1[v]', '-map', '[v]']
        else:
            args += ['-map', '0:v:0']
            if filters: args += ['-vf', ','.join(filters)]
        args += ['-map', '0:a:0']
        if subtitle_text and settings['subtitle_mode'] == 'selectable': args += ['-map', f'{2 if brand else 1}:s:0', '-c:s', 'mov_text', '-metadata:s:s:0', 'language=spa']
        args += ['-c:v', 'libx264' if filters or brand else 'copy', '-c:a', 'copy', '-movflags', '+faststart', '-n', str(output)]
        subprocess.run(args, cwd=temp, check=True, capture_output=True, text=True, timeout=600)
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(output), '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'])
        after = audio_signature(output)
        if before != after:
            raise ValueError(f'Audio content or timing changed: {before} / {after}')
        source_video = next(s for s in probe(source)['streams'] if s['codec_type'] == 'video')
        output_video = next(s for s in probe(output)['streams'] if s['codec_type'] == 'video')
        if abs(float(source_video['start_time']) - float(output_video['start_time'])) > 0.001 or abs(float(source_video['duration']) - float(output_video['duration'])) > 0.05:
            raise ValueError('Video timing changed')
        if settings['thumbnail']:
            thumbnail = temp / 'thumbnail.jpg'
            run([ffmpeg, '-nostdin', '-v', 'error', '-ss', '1', '-i', str(output), '-frames:v', '1', '-q:v', '2', '-n', str(thumbnail)])
            os.link(thumbnail, folder / f'export_{key}.jpg')
        if subtitle_text:
            os.link(srt, folder / f'export_{key}.srt')
        os.link(output, target)
        meta.write_text(json.dumps({'input': source.name, 'fingerprint': key_data, 'sha256': sha(target),
                                    'audio_before': before, 'audio_after': after, 'decode': 'passed'}, indent=2), encoding='utf-8')
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project'); parser.add_argument('source')
    parser.add_argument('--channel', choices=DEFAULTS, required=True)
    parser.add_argument('--config', help='JSON object keyed by channel')
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding='utf-8')) if args.config else {}
    print(export(args.project, args.source, args.channel, config.get(args.channel, {})))


if __name__ == '__main__': main()
