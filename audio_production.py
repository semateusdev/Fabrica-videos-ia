"""Scene-based narration and non-destructive audio delivery for topic projects."""
import argparse
import asyncio
import hashlib
import json
import math
import os
import subprocess
import tempfile
import random
import struct
import wave
from pathlib import Path

from historical_assembly import probe_video
from media_tools import resolve_media_tool


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(args, timeout=600):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout)


def probe(path):
    result = run([resolve_media_tool('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], 60)
    return json.loads(result.stdout)


def duration(path):
    value = float(probe(path)['format']['duration'])
    if not math.isfinite(value) or value <= 0:
        raise ValueError('Invalid media duration')
    return value


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


class EdgeTTS:
    name = 'edge-tts'

    def synthesize(self, text, voice, destination):
        import edge_tts
        async def generate():
            await asyncio.wait_for(edge_tts.Communicate(text, voice).save(str(destination)), 90)
        asyncio.run(generate())


def default_settings():
    return {'provider_name': os.environ.get('COLOMBIA_TTS_PROVIDER', 'edge-tts'),
            'voice': os.environ.get('COLOMBIA_TTS_VOICE', 'es-MX-JorgeNeural'),
            'ambient_volume': float(os.environ.get('COLOMBIA_AMBIENT_VOLUME', '0.25')),
            'ducking': os.environ.get('COLOMBIA_DUCKING', '1') != '0'}


def voices_and_samples(project, provider=None):
    import edge_tts
    voices = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), 60))
    colombian = [v['ShortName'] for v in voices if v.get('Locale') == 'es-CO']
    if not colombian:
        raise RuntimeError('No Colombian Spanish voices found')
    folder = Path(project) / 'audio' / 'samples'
    folder.mkdir(parents=True, exist_ok=True)
    text = 'Así eran las plazas de mercado en la Bogotá de los años cincuenta.'
    for voice in colombian:
        target = folder / (voice + '.mp3')
        if not target.exists():
            temp = folder / (voice + '.partial.mp3')
            (provider or EdgeTTS()).synthesize(text, voice, temp)
            duration(temp)
            os.link(temp, target)
            temp.unlink()
    save(folder / 'voices.json', {'voices': colombian, 'sample_text': text})
    return colombian


def produce_audio(project, base_video, clips, scenes, voice='es-MX-JorgeNeural', ambient_volume=0.25, ducking=True, provider=None, provider_name='edge-tts'):
    project = Path(project).resolve()
    base_video = Path(base_video).resolve()
    clips = [Path(p).resolve() for p in clips]
    if provider is None:
        if provider_name != 'edge-tts': raise ValueError(f'Unknown TTS provider: {provider_name}')
        provider = EdgeTTS()
    if len(clips) != len(scenes) or not clips or not 0 <= ambient_volume <= 1:
        raise ValueError('Invalid clips, scenes or ambient volume')
    ffmpeg = resolve_media_tool('ffmpeg')
    folder = project / 'audio'; cache = folder / 'narration'; cache.mkdir(parents=True, exist_ok=True)
    settings = {'provider': provider.name, 'voice': voice, 'ambient_volume': ambient_volume,
                'ducking': ducking, 'max_speed': 1.35, 'version': 1}
    clip_info = [probe_video(p) for p in clips]
    # Assembly converts each video to 24 fps before concatenation. Its video
    # stream, rather than a possibly longer audio/container duration, defines
    # the actual displayed boundary.
    for path, info in zip(clips, clip_info):
        video = next(s for s in probe(path)['streams'] if s.get('codec_type') == 'video')
        video_duration = float(video.get('duration') or info['duration'])
        info['duration'] = round(video_duration * 24) / 24
    starts = []; elapsed = 0
    for info in clip_info:
        starts.append(elapsed); elapsed += info['duration']
    base_info = probe_video(base_video)
    if abs(base_info['duration'] - elapsed) > max(0.25, len(clips) / 24):
        raise ValueError('Scene durations do not match the disclosed video')
    records = []
    for scene, info, start in zip(scenes, clip_info, starts):
        text = scene.get('narration_es', '').strip()
        if not text: raise ValueError(f"Scene {scene['id']} has no narration")
        key = hashlib.sha256(json.dumps([provider.name, voice, text], ensure_ascii=False).encode()).hexdigest()
        target = cache / (key + '.mp3'); meta = cache / (key + '.json')
        if target.exists():
            if not meta.exists() or json.loads(meta.read_text(encoding='utf-8')).get('sha256') != sha(target):
                raise ValueError(f"Scene {scene['id']} cached narration is unverified")
        else:
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                tmpfile = Path(tmp) / 'speech.mp3'
                provider.synthesize(text, voice, tmpfile)
                length = duration(tmpfile)
                digest = sha(tmpfile)
                os.link(tmpfile, target)
                save(meta, {'sha256': digest, 'duration': length, 'voice': voice, 'provider': provider.name})
        length = duration(target)
        available = info['duration'] - 0.12
        speed = max(1.0, length / available)
        if speed > settings['max_speed']:
            save(folder / 'recovery.json', {'status': 'timing_error', 'scene_id': scene['id'], 'duration': length,
                                          'available': available, 'narration_sha256': sha(target), 'settings': settings})
            raise ValueError(f"Scene {scene['id']} narration cannot fit without exceeding {settings['max_speed']}x")
        records.append({'id': scene['id'], 'text_sha256': hashlib.sha256(text.encode()).hexdigest(),
                        'audio': target.relative_to(project).as_posix(), 'audio_sha256': sha(target),
                        'source_duration': length, 'speed': speed, 'start': start,
                        'end': start + length / speed, 'scene_duration': info['duration']})
    fingerprint = {'settings': settings, 'base_sha256': sha(base_video), 'clip_sha256': [sha(p) for p in clips], 'narrations': records}
    key = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()[:20]
    final = project / 'final' / ('video_narrado_' + key + '.mp4')
    checkpoint = final.with_suffix('.audio.json')
    if final.exists() or checkpoint.exists():
        if not final.is_file() or not checkpoint.is_file(): raise ValueError('Incomplete audio delivery; inspect before recovery')
        record = json.loads(checkpoint.read_text(encoding='utf-8'))
        if record['fingerprint'] != fingerprint or record['final_sha256'] != sha(final): raise ValueError('Audio delivery integrity mismatch')
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(final), '-map', '0', '-f', 'null', '-'])
        return final, record
    args = [ffmpeg, '-nostdin', '-v', 'error', '-i', str(base_video)]
    for clip in clips: args += ['-i', str(clip)]
    for rec in records: args += ['-i', str(project / rec['audio'])]
    filters = []
    for i, (info, rec) in enumerate(zip(clip_info, records)):
        if info['has_audio']:
            filters.append(f'[{i+1}:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={info["duration"]},asetpts=PTS-STARTPTS,afade=t=in:d=0.06,afade=t=out:st={max(0,info["duration"]-0.06)}:d=0.06[e{i}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={info["duration"]},asetpts=PTS-STARTPTS[e{i}]')
        delay = round(rec['start'] * 1000)
        filters.append(f'[{1+len(clips)+i}:a]aresample=48000,aformat=channel_layouts=stereo,atempo={rec["speed"]:.8f},afade=t=in:d=0.02,afade=t=out:st={max(0,rec["source_duration"]/rec["speed"]-0.03):.6f}:d=0.03,adelay={delay}|{delay}[n{i}]')
    filters.append(''.join(f'[e{i}]' for i in range(len(clips))) + f'concat=n={len(clips)}:v=0:a=1,volume={ambient_volume}[env]')
    filters.append(''.join(f'[n{i}]' for i in range(len(clips))) + f'amix=inputs={len(clips)}:duration=longest:normalize=0,apad,atrim=duration={base_info["duration"]}[narr]')
    if ducking and ambient_volume:
        filters += ['[narr]asplit=2[voice][side]', '[env][side]sidechaincompress=threshold=0.015:ratio=8:attack=20:release=300[bg]', '[bg][voice]amix=inputs=2:duration=first:normalize=0[mix]']
    else:
        filters.append('[env][narr]amix=inputs=2:duration=first:normalize=0[mix]')
    filters.append('[mix]loudnorm=I=-16:TP=-1.5:LRA=11,alimiter=limit=0.84:level=false,aresample=48000[out]')
    with tempfile.TemporaryDirectory(dir=final.parent) as tmp:
        output = Path(tmp) / 'output.mp4'
        args += ['-filter_complex', ';'.join(filters), '-map', '0:v:0', '-map', '[out]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-n', str(output)]
        run(args)
        output_info = probe_video(output)
        if not output_info['has_audio'] or (output_info['width'], output_info['height']) != (base_info['width'], base_info['height']) or abs(output_info['duration'] - base_info['duration']) > 0.15:
            raise ValueError('Final stream validation failed')
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(output), '-map', '0', '-f', 'null', '-'])
        record = {'fingerprint': fingerprint, 'final_sha256': sha(output), 'probe': output_info, 'decode': 'passed'}
        os.link(output, final)
        save(checkpoint, record)
    return final, record


# Timo's profile is deliberately independent of Colombia's narrated delivery.
TIMO_AUDIO = {'narration': False, 'dialogue': False, 'human_voices': False,
              'music': False, 'ambience': True, 'effects': True,
              'original_audio': False, 'ambience_volume': 0.45, 'effects_volume': 0.7}

SOUND_CATEGORIES = ('forest', 'mountain_wind', 'rain', 'river', 'birds', 'insects',
                    'leaves', 'footsteps_grass', 'footsteps_soil', 'footsteps_rocks',
                    'footsteps_wood', 'splash', 'jump', 'landing', 'object', 'gentle')


def plan_scene_sounds(scene, seconds):
    """Infer approximate cues from existing scene text, without inference calls."""
    text = ' '.join(str(scene.get(k, '')) for k in ('prompt', 'image_prompt', 'description', 'action')).lower()
    seconds = float(seconds)
    def cue(category, start, length, volume, loop=False):
        return {'category': category, 'start': round(start, 3), 'duration': round(length, 3),
                'volume': volume, 'loop': loop, 'fade_in': 0.3 if loop else 0.025,
                'fade_out': 0.4 if loop else 0.08}
    ambience = [cue('forest', 0, seconds, 0.55, True)]
    for words, category in [(('waterfall', 'river', 'stream', 'río', 'agua'), 'river'),
                            (('rain', 'lluvia'), 'rain'), (('mountain', 'wind', 'montaña', 'viento'), 'mountain_wind')]:
        if any(w in text for w in words): ambience.append(cue(category, 0, seconds, 0.35, True))
    effects = []
    if any(w in text for w in ('walk', 'step', 'camina', 'pasea', 'path')):
        category = 'footsteps_rocks' if any(w in text for w in ('rocky', 'rocks', 'rocas')) else 'footsteps_wood' if 'wooden' in text else 'footsteps_grass' if any(w in text for w in ('grass', 'moss', 'forest')) else 'footsteps_soil'
        for n in range(min(4, max(1, int(seconds // 1.2)))):
            start = 0.6 + n * 0.85
            if start + 0.3 < seconds: effects.append(cue(category, start, 0.3, 0.8))
    for words, category in [(('jump', 'salta'), 'jump'), (('land', 'aterriza'), 'landing'),
                            (('splash', 'salpica'), 'splash'), (('touch', 'pick up', 'toma', 'toca'), 'object'),
                            (('leaves', 'foliage', 'hojas'), 'leaves')]:
        if any(w in text for w in words): effects.append(cue(category, seconds * 0.45, min(0.7, seconds * 0.4), 0.6))
    return {'timing': 'approximate; video frames not inspected', 'ambience': ambience, 'effects': effects}


def starter_asset(folder, category, variation=0):
    """Deterministic original synthesized sound; no samples or model dependencies."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{category}_{variation}_v1.wav'
    if target.exists(): return target
    rate = 16000
    continuous = category in ('forest', 'mountain_wind', 'rain', 'river', 'insects')
    length = 4.0 if continuous else 0.55
    rng = random.Random(f'original-sound-v1:{category}:{variation}')
    state = 0.0
    samples = bytearray()
    for i in range(int(rate * length)):
        t = i / rate
        noise = rng.uniform(-1, 1)
        state = 0.94 * state + 0.06 * noise
        if continuous:
            value = state * (0.8 + 0.2 * math.sin(2 * math.pi * 0.23 * t))
            if category in ('rain', 'river'): value += noise * 0.10
            if category == 'forest': value += 0.035 * math.sin(2 * math.pi * (1300 + 180 * math.sin(t * 4)) * t) * max(0, math.sin(t * 3)) ** 12
        else:
            envelope = math.exp(-t * (8 if category.startswith('footsteps') else 5))
            tone = math.sin(2 * math.pi * (120 + variation * 35 + (350 if category in ('birds', 'gentle', 'jump') else 0)) * t)
            value = (0.65 * state + 0.15 * noise + 0.25 * tone) * envelope
        samples += struct.pack('<h', max(-32767, min(32767, int(value * 20000))))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        output = Path(tmp) / 'sound.wav'
        with wave.open(str(output), 'wb') as wav:
            wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            wav.writeframes(samples)
        try: os.link(output, target)
        except FileExistsError: pass
    return target


def sound_asset(project, category, variation):
    if category not in SOUND_CATEGORIES: return None
    # User imports are categorized by directory, and can be WAV, MP3 or FLAC.
    directory = Path(project) / 'audio' / 'library' / category
    candidates = sorted(p for p in directory.glob('*') if p.is_file() and p.suffix.lower() in ('.wav', '.mp3', '.flac'))
    if candidates: return candidates[variation % len(candidates)]
    return starter_asset(Path(project) / 'audio' / 'starter', category, variation % 2)


def deliver_timo_audio(project, settings=None):
    project = Path(project).resolve()
    meta = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
    if meta.get('channel') != 'timo': raise ValueError('Expected a Timo project')
    settings = {**TIMO_AUDIO, **(settings or {})}
    if any(settings[k] for k in ('narration', 'dialogue', 'human_voices', 'music')):
        raise ValueError('Timo does not support voices or music')
    scenes = sorted(json.loads((project / 'escenas.json').read_text(encoding='utf-8'))['scenes'], key=lambda x: x['id'])
    if not scenes or any(s['status'] != 'completed' for s in meta['scenes']): raise ValueError('Scenes must be complete')
    clips = [project / 'videos' / f"escena_{s['id']:03d}.mp4" for s in scenes]
    base = project / 'final' / 'video_final.mp4'
    if not base.is_file() or not all(p.is_file() for p in clips): raise FileNotFoundError('Existing final and scene clips are required')
    lengths = [duration(p) for p in clips]
    total = duration(base)
    if abs(sum(lengths) - total) > max(0.3, len(clips) * 0.1): raise ValueError('Scene durations do not match final')
    plans, events, start = [], [], 0.0
    counts = {}
    for scene, length in zip(scenes, lengths):
        plan = scene.get('sound_plan') or plan_scene_sounds(scene, length)
        plans.append({'scene_id': scene['id'], 'start': start, 'duration': length, 'plan': plan})
        for layer in ('ambience', 'effects'):
            if not settings[layer]: continue
            for cue in plan.get(layer, []):
                local_start = max(0.0, float(cue['start']))
                length_cue = min(float(cue['duration']), length - local_start)
                if length_cue <= 0: continue
                category = cue['category']; count = counts.get(category, 0); counts[category] = count + 1
                asset = sound_asset(project, category, 0 if layer == 'ambience' else count)
                if not asset: continue
                events.append({**cue, 'duration': length_cue, 'scene_id': scene['id'], 'scene_start': start,
                               'absolute_start': start + local_start, 'layer': layer,
                               'asset': asset.relative_to(project).as_posix(), 'asset_sha256': sha(asset)})
        start += length
    # A continuous layer spanning adjacent scenes must not restart at each cut.
    render_events = []
    for event in events:
        previous = next((e for e in render_events if e['layer'] == 'ambience' and
                         event['layer'] == 'ambience' and e['category'] == event['category'] and
                         e['asset_sha256'] == event['asset_sha256'] and e['volume'] == event['volume'] and
                         abs(e['absolute_start'] + e['duration'] - event['absolute_start']) < 0.01), None)
        if previous:
            previous['duration'] += event['duration']
            previous['fade_out'] = event['fade_out']
        else:
            render_events.append(dict(event))
    fingerprint = {'version': 2, 'settings': settings, 'base_sha256': sha(base),
                   'clip_sha256': [sha(p) for p in clips], 'plans': plans, 'events': events}
    key = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()[:20]
    final = project / 'final' / f'video_sonido_{key}.mp4'
    checkpoint = final.with_suffix('.audio.json')
    ffmpeg = resolve_media_tool('ffmpeg')
    if final.exists() or checkpoint.exists():
        if not final.is_file() or not checkpoint.is_file(): raise ValueError('Incomplete audio delivery')
        record = json.loads(checkpoint.read_text(encoding='utf-8'))
        if record['fingerprint'] != fingerprint or record['final_sha256'] != sha(final): raise ValueError('Audio delivery integrity mismatch')
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(final), '-map', '0', '-f', 'null', '-'])
        return final, record
    args = [ffmpeg, '-nostdin', '-v', 'error', '-i', str(base)]
    filters = []; labels = []
    for i, event in enumerate(render_events):
        args += (['-stream_loop', '-1'] if event.get('loop') else []) + ['-i', str(project / event['asset'])]
        d = event['duration']; fade_in = min(float(event.get('fade_in', 0)), d / 2); fade_out = min(float(event.get('fade_out', 0)), d / 2)
        volume = float(event['volume']) * float(settings[event['layer'] + '_volume'])
        delay = round(event['absolute_start'] * 1000)
        filters.append(f'[{i+1}:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={d},asetpts=PTS-STARTPTS,volume={volume},afade=t=in:d={fade_in},afade=t=out:st={d-fade_out}:d={fade_out},adelay={delay}|{delay}[a{i}]')
        labels.append(f'[a{i}]')
    if settings['original_audio'] and any(s.get('codec_type') == 'audio' for s in probe(base)['streams']):
        filters.append('[0:a]aresample=48000,aformat=channel_layouts=stereo[original]'); labels.append('[original]')
    if not labels: raise ValueError('No audio layers selected or available')
    filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=longest:normalize=0,apad,atrim=duration={total},loudnorm=I=-18:TP=-2:LRA=11,alimiter=limit=0.79:level=false,aresample=48000[out]')
    with tempfile.TemporaryDirectory(dir=final.parent) as tmp:
        output = Path(tmp) / 'output.mp4'
        run(args + ['-filter_complex', ';'.join(filters), '-map', '0:v:0', '-map', '[out]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-n', str(output)])
        info = probe_video(output)
        if not info['has_audio'] or abs(info['duration'] - total) > 0.15: raise ValueError('Final stream validation failed')
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(output), '-map', '0', '-f', 'null', '-'])
        record = {'fingerprint': fingerprint, 'final_sha256': sha(output), 'probe': info, 'decode': 'passed'}
        os.link(output, final); save(checkpoint, record)
    return final, record


def main():
    defaults = default_settings()
    parser = argparse.ArgumentParser(description='Narrate an existing Colombia project without generating video or plans')
    parser.add_argument('project')
    parser.add_argument('--provider', default=defaults['provider_name'], choices=['edge-tts'])
    parser.add_argument('--voice', default=defaults['voice'])
    parser.add_argument('--ambient-volume', type=float, default=defaults['ambient_volume'])
    parser.add_argument('--no-ducking', action='store_true')
    parser.add_argument('--samples', action='store_true')
    parser.add_argument('--original-audio', action='store_true', help='Include original Timo audio only after reviewing its contents')
    parser.add_argument('--no-effects', action='store_true')
    parser.add_argument('--timo-ambience-volume', type=float, default=0.45)
    parser.add_argument('--effects-volume', type=float, default=0.7)
    args = parser.parse_args()
    if args.samples:
        print('\n'.join(voices_and_samples(args.project)))
        return
    metadata = json.loads((Path(args.project) / 'proyecto.json').read_text(encoding='utf-8'))
    if metadata.get('channel') == 'timo':
        final, _ = deliver_timo_audio(args.project, {'original_audio': args.original_audio,
                                      'effects': not args.no_effects, 'ambience_volume': args.timo_ambience_volume,
                                      'effects_volume': args.effects_volume})
        print(final)
        return
    from historical_topic_pipeline import deliver_topic_project
    manifest = deliver_topic_project(args.project, audio_settings={'provider_name': args.provider, 'voice': args.voice, 'ambient_volume': args.ambient_volume, 'ducking': defaults['ducking'] and not args.no_ducking})
    print(manifest['final']['path'])


if __name__ == '__main__':
    main()
