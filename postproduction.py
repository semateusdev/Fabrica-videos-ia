"""Offline, non-destructive postproduction of an existing audio delivery."""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

from audio_production import probe, run, sha
from media_tools import resolve_media_tool

DEFAULTS = {
    'colombia_antano': {'subtitles': True, 'subtitle_mode': 'burn', 'thumbnail': True, 'profile': 'source', 'branding': None, 'remove_top_label': False},
    'timo': {'subtitles': False, 'subtitle_mode': 'burn', 'thumbnail': False, 'profile': 'source', 'branding': None, 'remove_top_label': False},
}
PROFILES = {
    'source': None,
    'vertical_720': 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2',
    'square_720': 'scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=720:720:(ow-iw)/2:(oh-ih)/2,setsar=1',
    'horizontal_720': 'scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1',
}
PRESENTATION_DEFAULTS = {'subtitle_font_size':10, 'subtitle_color':'#FFFFFF', 'subtitle_outline_color':'#000000',
                         'subtitle_position':'bottom', 'subtitle_words_per_phrase':4,
                         'watermark_position':'top_right', 'watermark_width':290}


def channel_postproduction_options(snapshot):
    """Map a channel snapshot to the existing offline export options."""
    options = {'subtitles':snapshot.get('subtitles', True), 'subtitle_mode':snapshot.get('subtitle_mode', 'burn'),
               'thumbnail':snapshot.get('thumbnail', True), 'profile':snapshot.get('export_profile', 'source')}
    options.update({key:snapshot.get(key, value) for key,value in PRESENTATION_DEFAULTS.items()})
    if snapshot.get('watermark_enabled', True) and snapshot.get('watermark'):
        from backend.channel_assets import watermark_path
        options['branding'] = str(watermark_path(snapshot['watermark']))
    else:
        options['branding'] = None
    return options


def colombia_postproduction_options(snapshot, base):
    options = channel_postproduction_options(snapshot)
    if snapshot.get('watermark_enabled', True) and not snapshot.get('watermark'):
        options['branding'] = base.get('branding')
    return {**base, **options}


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


def subtitles(project, fingerprint, words_per_phrase=4, duration_seconds=None):
    if type(words_per_phrase) is not int or not 1 <= words_per_phrase <= 20:
        raise ValueError('Invalid subtitle phrase length')
    if duration_seconds is not None and (not math.isfinite(duration_seconds) or duration_seconds <= 0):
        raise ValueError('Invalid subtitle duration')
    scenes = {s['id']: s for s in json.loads((project / 'escenas.json').read_text(encoding='utf-8'))['scenes']}
    lines = []
    for rec in fingerprint['narrations']:
        text = scenes[rec['id']]['narration_es'].strip()
        if hashlib.sha256(text.encode()).hexdigest() != rec['text_sha256']:
            raise ValueError('Narration text does not match the audio delivery')
        if not 0 <= rec['start'] < rec['end']:
            raise ValueError('Invalid narration timing')
        if duration_seconds is not None and rec['end'] > duration_seconds + 0.05:
            raise ValueError('Narration exceeds the delivery duration')
        words = text.split()
        chunks = [' '.join(words[i:i + words_per_phrase]) for i in range(0, len(words), words_per_phrase)]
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
    presentation = dict(PRESENTATION_DEFAULTS)
    subtitle_language = 'spa'
    if channel in DEFAULTS:
        settings = dict(DEFAULTS[channel])
    else:
        metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
        snapshot = metadata.get('channel_snapshot', {})
        if metadata.get('channel') != channel or snapshot.get('id') != channel or snapshot.get('strategy') not in ('direct_t2v', 'reference_i2v'):
            raise ValueError('Unsupported postproduction channel')
        settings = dict(DEFAULTS['colombia_antano'])
        subtitle_language = {'es':'spa','en':'eng','pt':'por','fr':'fra','de':'deu','it':'ita'}.get(str(snapshot.get('narration_language') or snapshot.get('language','es')).split('-')[0].lower(), 'und')
        channel_options = channel_postproduction_options(snapshot)
        settings.update({key:value for key,value in channel_options.items() if key in settings})
        presentation.update({key:value for key,value in channel_options.items() if key in presentation})
    if set(options) - set(settings) - set(presentation):
        raise ValueError('Unknown postproduction settings')
    settings.update({key:value for key,value in options.items() if key in settings})
    presentation.update({key:value for key,value in options.items() if key in presentation})
    if (type(presentation['subtitle_font_size']) is not int or not 5 <= presentation['subtitle_font_size'] <= 40 or
            type(presentation['subtitle_words_per_phrase']) is not int or not 1 <= presentation['subtitle_words_per_phrase'] <= 20 or
            type(presentation['watermark_width']) is not int or not 10 <= presentation['watermark_width'] <= 1000 or
            presentation['subtitle_position'] not in ('bottom','top') or
            presentation['watermark_position'] not in ('top_right','top_left','bottom_right','bottom_left') or
            any(not isinstance(presentation[key],str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', presentation[key]) for key in ('subtitle_color','subtitle_outline_color'))):
        raise ValueError('Invalid subtitle or watermark settings')
    if channel != 'colombia_antano' and settings['remove_top_label']:
        raise ValueError('Historical crop is not supported for this channel')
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
    if settings['subtitles'] and not fingerprint.get('narrations'):
        raise ValueError('Subtitles require an audio delivery with narration')
    brand = Path(settings['branding']).resolve() if settings['branding'] else None
    brand_hash = sha(brand) if brand else None
    subtitle_text = subtitles(project, fingerprint, presentation['subtitle_words_per_phrase'],
                              record.get('probe', {}).get('duration')) if settings['subtitles'] else None
    key_data = {'source_sha256': sha(source), 'channel': channel, 'settings': {**settings, 'branding': brand_hash},
                'subtitle_sha256': hashlib.sha256(subtitle_text.encode()).hexdigest() if subtitle_text else None, 'version': 7}
    if presentation != PRESENTATION_DEFAULTS:
        key_data['presentation'] = presentation
    if settings['subtitle_mode'] == 'selectable' and subtitle_language != 'spa':
        key_data['subtitle_language'] = subtitle_language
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
            style = f"FontName=Arial,FontSize={presentation['subtitle_font_size']},Bold=1,Outline=1.2,Shadow=1,MarginV=38"
            def ass_color(value): return '&H00' + value[5:7] + value[3:5] + value[1:3]
            if presentation['subtitle_color'].upper() != '#FFFFFF': style += ',PrimaryColour=' + ass_color(presentation['subtitle_color'])
            if presentation['subtitle_outline_color'].upper() != '#000000': style += ',OutlineColour=' + ass_color(presentation['subtitle_outline_color'])
            if presentation['subtitle_position'] == 'top': style += ',Alignment=8'
            filters.append("subtitles=filename=subtitles.srt:force_style='" + style + "'")
        if brand:
            prefix = '[0:v]' + (','.join(filters) if filters else 'null') + '[base];'
            positions = {'top_right':'W-w-12:50', 'top_left':'12:50', 'bottom_right':'W-w-12:H-h-50', 'bottom_left':'12:H-h-50'}
            args += ['-filter_complex', prefix + f"[1:v]scale={presentation['watermark_width']}:-1[logo];[base][logo]overlay={positions[presentation['watermark_position']]}:shortest=1[v]", '-map', '[v]']
        else:
            args += ['-map', '0:v:0']
            if filters: args += ['-vf', ','.join(filters)]
        args += ['-map', '0:a:0']
        if subtitle_text and settings['subtitle_mode'] == 'selectable': args += ['-map', f'{2 if brand else 1}:s:0', '-c:s', 'mov_text', '-metadata:s:s:0', 'language='+subtitle_language]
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
    parser.add_argument('--channel', required=True)
    parser.add_argument('--config', help='JSON object keyed by channel')
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding='utf-8')) if args.config else {}
    print(export(args.project, args.source, args.channel, config.get(args.channel, {})))


if __name__ == '__main__': main()
