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
