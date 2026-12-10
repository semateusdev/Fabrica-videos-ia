"""Scene-based narration and non-destructive audio delivery for topic projects."""
import argparse
import asyncio
import hashlib
import json
import math
import os
import re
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
            'ambient_volume': float(os.environ.get('COLOMBIA_AMBIENT_VOLUME', '0')),
            'ducking': os.environ.get('COLOMBIA_DUCKING', '1') != '0'}


def channel_audio_settings(snapshot):
    """Translate an immutable generic channel snapshot into audio-only options."""
    colombia = snapshot.get('id') == 'colombia_antano'
    ambience_category = snapshot.get('ambience_category', 'auto')
    if colombia and ambience_category == 'none':
        ambience_category = 'auto'
    sound_effects = snapshot.get('sound_effects', True)
    if colombia and not sound_effects:
        sound_effects = True
    return {'provider_name':'edge-tts', 'voice':snapshot.get('audio_voice', 'es-MX-JorgeNeural'),
            'ambient_volume':0,
            'ducking':snapshot.get('audio_ducking', True), 'narration':snapshot.get('narration_enabled', True),
            'narration_volume':snapshot.get('narration_volume', 1.0), 'loudness_lufs':snapshot.get('audio_loudness_lufs', -16),
            'ambience_category':ambience_category, 'ambience_volume':snapshot.get('ambience_volume', 0.45),
            'sound_effects':sound_effects, 'effects_volume':snapshot.get('effects_volume', 0.7),
            'ambience_asset':snapshot.get('ambience_asset'), 'effect_assets':snapshot.get('effect_assets', {})}


def auto_ambience_category(scenes):
    """Choose a neutral or context-matched ambience without using generated audio."""
    text = ' '.join(str(scene.get(key, '')) for scene in scenes
                    for key in ('t2v_prompt_en', 'prompt', 'action', 'narration_es')).lower()
    groups = [
        (('rain', 'lluvia', 'storm', 'tormenta'), 'rain'),
        (('river', 'stream', 'water', 'waterfall', 'rio', 'río', 'agua'), 'river'),
        (('mountain', 'wind', 'viento', 'montana', 'montaña'), 'mountain_wind'),
        (('forest', 'jungle', 'selva', 'bosque', 'tree', 'trees', 'arbol', 'árbol', 'moss', 'foliage', 'vegetation'), 'forest'),
    ]
    for words, category in groups:
        if re.search(r'\b(?:' + '|'.join(re.escape(word) for word in words) + r')\b', text):
            return category
    return 'gentle'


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


def produce_audio(project, base_video, clips, scenes, voice='es-MX-JorgeNeural', ambient_volume=0.0, ducking=True, provider=None, provider_name='edge-tts', narration=True, narration_volume=1.0, loudness_lufs=-16, ambience_category='none', ambience_volume=0.45, sound_effects=False, effects_volume=0.7, ambience_asset=None, effect_assets=None):
    project = Path(project).resolve()
    base_video = Path(base_video).resolve()
    clips = [Path(p).resolve() for p in clips]
    if narration and provider is None:
        if provider_name != 'edge-tts': raise ValueError(f'Unknown TTS provider: {provider_name}')
        provider = EdgeTTS()
    if (len(clips) != len(scenes) or not clips or not 0 <= ambient_volume <= 1 or
            not math.isfinite(narration_volume) or not 0 <= narration_volume <= 2 or
            not math.isfinite(loudness_lufs) or not -30 <= loudness_lufs <= -10 or
            ambience_category not in ('none','auto','forest','rain','river','mountain_wind','custom') or
            (ambience_category == 'custom' and not ambience_asset) or
            not math.isfinite(ambience_volume) or not 0 <= ambience_volume <= 2 or
            not math.isfinite(effects_volume) or not 0 <= effects_volume <= 2):
        raise ValueError('Invalid clips, scenes or ambient volume')
    # MiniMax scene audio is never reused. Narration, added ambience and
    # effects are the only audio layers in the delivery.
    ambient_volume = 0.0
    ffmpeg = resolve_media_tool('ffmpeg')
    folder = project / 'audio'; cache = folder / 'narration'; cache.mkdir(parents=True, exist_ok=True)
    settings = {'provider': provider.name if narration else 'none', 'voice': voice, 'ambient_volume': ambient_volume,
                'ducking': ducking, 'max_speed': 1.35, 'narration_gap': 0.08,
                'narration_layout': 'continuous_across_scenes', 'version': 3}
    if not narration: settings['narration'] = False
    if narration_volume != 1.0: settings['narration_volume'] = narration_volume
    if loudness_lufs != -16: settings['loudness_lufs'] = loudness_lufs
    if ambience_category != 'none': settings.update(ambience_category=ambience_category, ambience_volume=ambience_volume)
    if sound_effects: settings.update(sound_effects=True, effects_volume=effects_volume)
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
    for scene, info in (zip(scenes, clip_info) if narration else ()):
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
        if settings['narration_layout'] == 'continuous_across_scenes':
            # The voice flows across cuts, so a single scene does not have to
            # contain its narration. The total duration is validated below.
            speed = 1.0
        else:
            available = max(0.1, info['duration'] - 0.12)
            speed = max(1.0, length / available)
            if speed > settings['max_speed']:
                save(folder / 'recovery.json', {'status': 'timing_error', 'scene_id': scene['id'], 'duration': length,
                                              'available': available, 'narration_sha256': sha(target), 'settings': settings})
                raise ValueError(f"Scene {scene['id']} narration cannot fit without exceeding {settings['max_speed']}x")
        records.append({'id': scene['id'], 'text_sha256': hashlib.sha256(text.encode()).hexdigest(),
                        'audio': target.relative_to(project).as_posix(), 'audio_sha256': sha(target),
                        'source_duration': length, 'speed': speed, 'scene_duration': info['duration']})
    if records:
        # Keep the voice continuous across scene cuts instead of waiting for
        # each scene start and leaving a hole after short passages.
        gap = settings['narration_gap']
        gap_total = gap * (len(records) - 1)
        available = None
        if settings['narration_layout'] == 'continuous_across_scenes':
            # Gaps are fixed, so only the spoken time can be sped up.
            available = base_info['duration'] - gap_total
            natural = sum(rec['source_duration'] for rec in records)
            if available <= 0:
                raise ValueError('Narration gaps exceed the video duration')
            factor = max(1.0, natural / available)
        else:
            natural = sum(rec['source_duration'] / rec['speed'] for rec in records)
            factor = max(1.0, (natural + gap_total) / base_info['duration'])
        if factor > settings['max_speed']:
            culprit = max(records, key=lambda rec: rec['source_duration'])
            save(folder / 'recovery.json', {'status': 'timing_error', 'scene_id': culprit['id'],
                                          'mode': settings['narration_layout'], 'duration': culprit['source_duration'],
                                          'available': available, 'speed': factor,
                                          'narration_sha256': culprit['audio_sha256'], 'settings': settings})
            raise ValueError(f"Scene {culprit['id']} narration cannot fit without exceeding {settings['max_speed']}x")
        cursor = 0.0
        for rec in records:
            rec['speed'] = rec['speed'] * factor if settings['narration_layout'] != 'continuous_across_scenes' else factor
            rec['start'] = cursor
            rec['end'] = cursor + rec['source_duration'] / rec['speed']
            cursor = rec['end'] + gap
    sound_events = []
    def add_sound(category, start, length, volume, loop, scene_id=None, asset_override=None):
        asset = (asset_override or sound_asset(project, category, len(sound_events))).resolve()
        if not asset.is_relative_to(project / 'audio'):
            raise ValueError('Sound asset is outside the project audio directory')
        sound_events.append({'category':category, 'start':start, 'duration':length, 'volume':volume, 'loop':loop,
                             'scene_id':scene_id, 'asset':asset.relative_to(project).as_posix(), 'asset_sha256':sha(asset)})
    if ambience_category == 'auto':
        add_sound(auto_ambience_category(scenes), 0.0, base_info['duration'], ambience_volume, True)
    elif ambience_category != 'none':
        custom = import_channel_sound(project, ambience_asset) if ambience_category == 'custom' else None
        add_sound(ambience_category, 0.0, base_info['duration'], ambience_volume, True, asset_override=custom)
    if sound_effects:
        imported_effects = {}
        for scene, info, start in zip(scenes, clip_info, starts):
            plan = plan_scene_sounds({'prompt':scene.get('t2v_prompt_en', scene.get('prompt', ''))}, info['duration'])
            for cue in plan['effects']:
                length = min(float(cue['duration']), info['duration'] - float(cue['start']))
                if length > 0:
                    name = (effect_assets or {}).get(cue['category'])
                    if name and name not in imported_effects:
                        imported_effects[name] = import_channel_sound(project, name)
                    add_sound(cue['category'], start + float(cue['start']), length,
                              float(cue['volume']) * effects_volume, False, scene['id'], imported_effects.get(name))
    fingerprint = {'settings': settings, 'base_sha256': sha(base_video), 'clip_sha256': [sha(p) for p in clips], 'narrations': records}
    if ambience_category != 'none' or sound_effects:
        fingerprint['sound_events'] = sound_events
        fingerprint['sound_timing'] = 'approximate; video frames not inspected'
    key = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()[:20]
    final = project / 'final' / (('video_narrado_' if narration else 'video_sin_narracion_') + key + '.mp4')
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
    for event in sound_events: args += (['-stream_loop', '-1'] if event['loop'] else []) + ['-i', str(project / event['asset'])]
    filters = []
    for i, info in enumerate(clip_info):
        if info['has_audio'] and ambient_volume > 0:
            filters.append(f'[{i+1}:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={info["duration"]},asetpts=PTS-STARTPTS,afade=t=in:d=0.06,afade=t=out:st={max(0,info["duration"]-0.06)}:d=0.06[e{i}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={info["duration"]},asetpts=PTS-STARTPTS[e{i}]')
        if narration:
            rec = records[i]
            delay = round(rec['start'] * 1000)
            filters.append(f'[{1+len(clips)+i}:a]aresample=48000,aformat=channel_layouts=stereo,atempo={rec["speed"]:.8f},afade=t=in:d=0.02,afade=t=out:st={max(0,rec["source_duration"]/rec["speed"]-0.03):.6f}:d=0.03,adelay={delay}|{delay}[n{i}]')
    filters.append(''.join(f'[e{i}]' for i in range(len(clips))) + f'concat=n={len(clips)}:v=0:a=1,volume={ambient_volume}[env]')
    background = '[env]'
    if sound_events:
        labels = []
        for i, event in enumerate(sound_events):
            index = 1 + len(clips) + len(records) + i
            length = event['duration']; fade_in = min(0.3 if event['loop'] else 0.025, length/2)
            fade_out = min(0.4 if event['loop'] else 0.08, length/2); delay = round(event['start'] * 1000)
            filters.append(f'[{index}:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={length},asetpts=PTS-STARTPTS,volume={event["volume"]},afade=t=in:d={fade_in},afade=t=out:st={length-fade_out}:d={fade_out},adelay={delay}|{delay}[sound{i}]')
            labels.append(f'[sound{i}]')
        filters.append('[env]' + ''.join(labels) + f'amix=inputs={len(labels)+1}:duration=first:normalize=0[background]')
        background = '[background]'
    if narration:
        if narration_volume == 1.0:
            filters.append(''.join(f'[n{i}]' for i in range(len(clips))) + f'amix=inputs={len(clips)}:duration=longest:normalize=0,apad,atrim=duration={base_info["duration"]}[narr]')
        else:
            filters.append(''.join(f'[n{i}]' for i in range(len(clips))) + f'amix=inputs={len(clips)}:duration=longest:normalize=0,apad,atrim=duration={base_info["duration"]},volume={narration_volume}[narr]')
    if not narration:
        filters.append(background + 'anull[mix]')
    elif ducking and (ambient_volume or sound_events):
        filters += ['[narr]asplit=2[voice][side]', background + '[side]sidechaincompress=threshold=0.015:ratio=8:attack=20:release=300[bg]', '[bg][voice]amix=inputs=2:duration=first:normalize=0[mix]']
    else:
        filters.append(background + '[narr]amix=inputs=2:duration=first:normalize=0[mix]')
    filters.append(f'[mix]loudnorm=I={loudness_lufs:g}:TP=-1.5:LRA=11,alimiter=limit=0.84:level=false,aresample=48000[out]')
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


def timo_channel_audio_settings(snapshot):
    """Adjust only Timo's existing sound layers; voice and music stay disabled."""
    return {'ambience':snapshot.get('timo_ambience_enabled', True),
            'effects':snapshot.get('timo_effects_enabled', True),
            'ambience_volume':snapshot.get('timo_ambience_volume', 0.45),
            'effects_volume':snapshot.get('timo_effects_volume', 0.7),
            'narration':False, 'dialogue':False, 'human_voices':False, 'music':False, 'original_audio':False}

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
    continuous = category in ('forest', 'mountain_wind', 'rain', 'river', 'insects', 'gentle')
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
    project = Path(project).resolve()
    audio_root = (project / 'audio').resolve()
    directory = (audio_root / 'library' / category).resolve()
    if not audio_root.is_relative_to(project) or not directory.is_relative_to(audio_root):
        raise ValueError('Sound library is outside the project audio directory')
    candidates = sorted(p for p in directory.glob('*') if not p.is_symlink() and p.is_file() and
                        p.suffix.lower() in ('.wav', '.mp3', '.flac') and p.stat().st_size <= 25*1024*1024 and
                        p.resolve().is_relative_to(directory))
    if candidates: return candidates[variation % len(candidates)]
    starter = (audio_root / 'starter').resolve()
    if not starter.is_relative_to(audio_root): raise ValueError('Sound cache is outside the project audio directory')
    asset = starter_asset(starter, category, variation % 2)
    if asset.is_symlink() or not asset.resolve().is_relative_to(starter): raise ValueError('Invalid sound cache asset')
    return asset


def import_channel_sound(project, name):
    """Copy a verified immutable channel sound into the project without overwriting."""
    from backend.channel_assets import sound_path
    project = Path(project).resolve()
    source = sound_path(name)
    root = (project / 'audio' / 'imported').resolve()
    if not root.is_relative_to(project / 'audio'):
        raise ValueError('Sound import directory is outside the project')
    root.mkdir(parents=True, exist_ok=True)
    target = root / name
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError('Invalid sound import target')
    if target.exists():
        if sha(target) != name[:64]: raise ValueError('Imported sound has changed')
        return target
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(source.read_bytes()); tmp.flush(); os.fsync(tmp.fileno())
        except Exception:
            temporary.unlink(missing_ok=True); raise
    try:
        if sha(temporary) != name[:64]: raise ValueError('Channel sound changed during import')
        try: os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or sha(target) != name[:64]: raise ValueError('Imported sound has changed')
    finally:
        temporary.unlink(missing_ok=True)
    return target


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
    if not labels:
        filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={total}[silent]')
        labels.append('[silent]')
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
    parser.add_argument('--provider', choices=['edge-tts'])
    parser.add_argument('--voice')
    parser.add_argument('--ambient-volume', type=float)
    parser.add_argument('--no-ducking', action='store_true')
    parser.add_argument('--samples', action='store_true')
    parser.add_argument('--original-audio', action='store_true', help='Include original Timo audio only after reviewing its contents')
    parser.add_argument('--no-effects', action='store_true')
    parser.add_argument('--timo-ambience-volume', type=float)
    parser.add_argument('--effects-volume', type=float)
    args = parser.parse_args()
    if args.samples:
        print('\n'.join(voices_and_samples(args.project)))
        return
    metadata = json.loads((Path(args.project) / 'proyecto.json').read_text(encoding='utf-8'))
    if metadata.get('channel') == 'timo':
        settings = timo_channel_audio_settings(metadata['channel_snapshot']) if metadata.get('channel_snapshot') else {}
        if args.original_audio: settings['original_audio'] = True
        if args.no_effects: settings['effects'] = False
        if args.timo_ambience_volume is not None: settings['ambience_volume'] = args.timo_ambience_volume
        if args.effects_volume is not None: settings['effects_volume'] = args.effects_volume
        final, _ = deliver_timo_audio(args.project, settings)
        print(final)
        return
    from historical_topic_pipeline import deliver_topic_project
    snapshot = metadata.get('channel_snapshot', {})
    if snapshot:
        defaults = channel_audio_settings(snapshot)
    if args.provider is not None: defaults['provider_name'] = args.provider
    if args.voice is not None: defaults['voice'] = args.voice
    if args.ambient_volume is not None: defaults['ambient_volume'] = args.ambient_volume
    if args.no_ducking: defaults['ducking'] = False
    manifest = deliver_topic_project(args.project, audio_settings=defaults, reuse_only=True)
    print(manifest['final']['path'])


if __name__ == '__main__':
    main()
