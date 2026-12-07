import tempfile
import unittest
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


class AudioProductionTests(unittest.TestCase):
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
            self.assertAlmostEqual(record['fingerprint']['narrations'][1]['start'], 2, places=2)
            repeated, _ = audio.produce_audio(root, base, clips, scenes, provider=provider)
            self.assertEqual(final, repeated)
            self.assertEqual(provider.calls, 2)
            with self.assertRaisesRegex(ValueError, 'Scene 1 narration cannot fit'):
                audio.produce_audio(root, base, clips, [{'id': 1, 'narration_es': 'long'}, scenes[1]],
                                    provider=SyntheticProvider(seconds=4))
            self.assertTrue((root / 'audio' / 'recovery.json').exists())


if __name__ == '__main__':
    unittest.main()
