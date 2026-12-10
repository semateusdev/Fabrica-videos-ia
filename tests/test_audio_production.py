import tempfile
import unittest
import re
from pathlib import Path

import audio_production as audio
from historical_assembly import assemble


class SyntheticProvider:
    name = 'synthetic-test'

    def __init__(self, seconds=1):
        self.calls = 0
        self.seconds = seconds

    def synthesize(self, text, voice, destination):
        self.calls += 1
        audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                   f'sine=frequency=700:duration={self.seconds}', '-c:a', 'libmp3lame', str(destination)])


class TimedProvider:
    name = 'timed-test'

    def __init__(self, seconds):
        self.seconds = seconds
        self.calls = 0

    def synthesize(self, text, voice, destination):
        self.calls += 1
        audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                   f'sine=frequency=700:duration={self.seconds[text]}', '-c:a', 'libmp3lame', str(destination)])


class AudioProductionTests(unittest.TestCase):
    def test_colombia_snapshot_ignores_original_audio_and_defaults_to_added_layers(self):
        settings = audio.channel_audio_settings({'id': 'colombia_antano', 'original_audio_enabled': True,
                                                 'audio_ambient_volume': 0.25, 'ambience_category': 'none',
                                                 'sound_effects': False})
        self.assertEqual(settings['ambient_volume'], 0)
        self.assertEqual(settings['ambience_category'], 'auto')
        self.assertTrue(settings['sound_effects'])

    def test_timo_audio_is_cached_and_effects_stay_in_scenes(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('final', 'videos'):
                (root / name).mkdir()
            clips = []
            for i in (1, 2):
                clip = root / 'videos' / f'escena_{i:03d}.mp4'
                audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                           'color=c=blue:s=64x64:r=24:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)])
                clips.append(clip)
            assemble(clips, root / 'final' / 'video_final.mp4', width=64, height=64)
            (root / 'proyecto.json').write_text(json.dumps({'channel': 'timo', 'scenes': [{'id': i, 'status': 'completed'} for i in (1, 2)]}))
            (root / 'escenas.json').write_text(json.dumps({'scenes': [{'id': 1, 'prompt': 'walking through forest'}, {'id': 2, 'prompt': 'waterfall'}]}))
            final, record = audio.deliver_timo_audio(root)
            self.assertTrue(record['probe']['has_audio'])
            events = record['fingerprint']['events']
            self.assertTrue(any(e['layer'] == 'effects' for e in events))
            for event in events:
                scene = next(p for p in record['fingerprint']['plans'] if p['scene_id'] == event['scene_id'])
                self.assertLessEqual(event['absolute_start'] + event['duration'], scene['start'] + scene['duration'] + 1e-6)
            again, _ = audio.deliver_timo_audio(root)
            self.assertEqual(final, again)
            snap_default, _ = audio.deliver_timo_audio(root, audio.timo_channel_audio_settings({}))
            self.assertEqual(final, snap_default)
            changed, _ = audio.deliver_timo_audio(root, {'effects': False})
            self.assertNotEqual(final, changed)
            silent, silent_record = audio.deliver_timo_audio(root, {'ambience':False, 'effects':False})
            self.assertTrue(silent_record['probe']['has_audio'])
            self.assertFalse(silent_record['fingerprint']['settings']['music'])
            self.assertNotEqual(silent, final)

    def test_mix_cache_and_timing_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'final').mkdir()
            clips = []
            for i in range(2):
                clip = root / f'clip{i}.mp4'
                cmd = [audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                       'color=c=blue:s=64x64:r=24:d=2']
                if i == 0:
                    cmd += ['-f', 'lavfi', '-i', 'sine=frequency=200:duration=2', '-c:a', 'aac']
                cmd += ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)]
                audio.run(cmd)
                clips.append(clip)
            base = root / 'final' / 'silent.mp4'
            assemble(clips, base, width=64, height=64)
            scenes = [{'id': 1, 'narration_es': 'Uno'}, {'id': 2, 'narration_es': 'Dos'}]
            provider = SyntheticProvider()
            final, record = audio.produce_audio(root, base, clips, scenes, provider=provider)
            self.assertEqual(provider.calls, 2)
            self.assertTrue(record['probe']['has_audio'])
            narrations = record['fingerprint']['narrations']
            self.assertEqual(record['fingerprint']['settings']['ambient_volume'], 0)
            self.assertAlmostEqual(narrations[0]['start'], 0, places=2)
            self.assertLess(narrations[1]['start'], 2)
            self.assertAlmostEqual(narrations[1]['start'] - narrations[0]['end'], 0.08, places=2)
            self.assertTrue(all(rec['end'] - rec['start'] <= rec['scene_duration'] + 1e-6 for rec in narrations))
            repeated, _ = audio.produce_audio(root, base, clips, scenes, provider=provider)
            self.assertEqual(final, repeated)
            self.assertEqual(provider.calls, 2)
            with self.assertRaisesRegex(ValueError, 'Scene 1 narration cannot fit'):
                audio.produce_audio(root, base, clips, [{'id': 1, 'narration_es': 'long'}, scenes[1]],
                                    provider=TimedProvider({'long': 6, 'Dos': 1}))
            self.assertTrue((root / 'audio' / 'recovery.json').exists())

    def test_continuous_narration_may_cross_scene_cuts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'final').mkdir()
            clips = []
            for i in range(2):
                clip = root / f'clip{i}.mp4'
                audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                           'color=c=blue:s=64x64:r=24:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)])
                clips.append(clip)
            base = root / 'final' / 'silent.mp4'
            assemble(clips, base, width=64, height=64)
            scenes = [{'id': 1, 'narration_es': 'Uno'}, {'id': 2, 'narration_es': 'Dos'}]
            provider = TimedProvider({'Uno': 1.5, 'Dos': 2.8})
            final, record = audio.produce_audio(root, base, clips, scenes, provider=provider)
            narrations = record['fingerprint']['narrations']
            self.assertEqual(provider.calls, 2)
            self.assertGreater(narrations[1]['end'] - narrations[1]['start'], 2)
            self.assertLessEqual(narrations[1]['end'], record['probe']['duration'] + 0.001)
            self.assertFalse((root / 'audio' / 'recovery.json').exists())

    def test_generated_scene_audio_is_muted_and_auto_ambience_is_added(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'final').mkdir()
            clip = root / 'clip.mp4'
            audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                       'color=c=blue:s=64x64:r=24:d=2', '-f', 'lavfi', '-i', 'sine=frequency=900:duration=2',
                       '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(clip)])
            base = root / 'final' / 'silent.mp4'
            assemble([clip], base, width=64, height=64)
            scenes = [{'id': 1, 'narration_es': 'El río atraviesa el bosque.',
                       't2v_prompt_en': 'A river flows through a Colombian forest.'}]
            import json
            narrated, narrated_record = audio.produce_audio(
                root, base, [clip], scenes, provider=SyntheticProvider(), ambient_volume=1.0,
                ambience_category='none', sound_effects=False)
            self.assertEqual(narrated_record['fingerprint']['settings']['ambient_volume'], 0)
            def band_volume(path, frequency):
                measured = audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'info', '-i', str(path),
                                      '-map', '0:a:0', '-af', f'bandpass=f={frequency}:width_type=h:w=40,volumedetect',
                                      '-f', 'null', '-'], 60)
                value = re.search(r'mean_volume: (-?[0-9.]+) dB', measured.stderr)
                self.assertIsNotNone(value)
                return float(value.group(1))
            self.assertLess(band_volume(narrated, 900), band_volume(narrated, 700) - 10)

            final, record = audio.produce_audio(root, base, [clip], scenes, narration=False,
                                                ambient_volume=1.0, ambience_category='auto', sound_effects=False)
            settings = record['fingerprint']['settings']
            self.assertEqual(settings['ambient_volume'], 0)
            self.assertEqual(record['fingerprint']['sound_events'][0]['category'], 'river')
            self.assertNotEqual(final, narrated)


if __name__ == '__main__':
    unittest.main()
