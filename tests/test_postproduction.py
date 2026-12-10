import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from postproduction import stamp, subtitles, export, colombia_postproduction_options, audio_signature
from audio_production import probe, sha
from media_tools import resolve_media_tool


class PostproductionTests(unittest.TestCase):
    def test_subtitle_uses_recorded_timing_and_checks_text(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / 'escenas.json').write_text('{"scenes":[{"id":1,"narration_es":"Hola"}]}', encoding='utf-8')
            record = {'narrations': [{'id': 1, 'text_sha256': hashlib.sha256(b'Hola').hexdigest(),
                                      'start': 1.25, 'end': 3.5, 'scene_duration': 4}]}
            self.assertIn('00:00:01,250 --> 00:00:03,500', subtitles(project, record))
            record['narrations'][0]['text_sha256'] = 'wrong'
            with self.assertRaises(ValueError): subtitles(project, record)

    def test_subtitles_allow_continuous_narration_across_scene_cuts(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            text = 'Hola mundo'
            (project / 'escenas.json').write_text('{"scenes":[{"id":1,"narration_es":"Hola mundo"}]}', encoding='utf-8')
            rec = {'id': 1, 'text_sha256': hashlib.sha256(text.encode()).hexdigest(),
                   'start': 1.5, 'end': 4.3, 'scene_duration': 2}
            result = subtitles(project, {'narrations': [rec]}, duration_seconds=4.4)
            self.assertIn('00:00:01,500 --> 00:00:04,300', result)
            rec['end'] = 4.6
            with self.assertRaisesRegex(ValueError, 'exceeds the delivery duration'):
                subtitles(project, {'narrations': [rec]}, duration_seconds=4.4)

    def test_timo_rejects_subtitles_before_accessing_media(self):
        with self.assertRaises(ValueError):
            export('.', 'missing.mp4', 'timo', {'subtitles': True})

    def test_long_narration_is_split_within_recorded_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            text = 'Uno dos tres cuatro cinco seis siete ocho'
            import json
            (project / 'escenas.json').write_text(json.dumps({'scenes': [{'id': 1, 'narration_es': text}]}), encoding='utf-8')
            rec = {'id': 1, 'text_sha256': hashlib.sha256(text.encode()).hexdigest(),
                   'start': 1, 'end': 5, 'scene_duration': 4}
            result = subtitles(project, {'narrations': [rec]})
            self.assertIn('Uno dos tres cuatro', result)
            self.assertIn('cinco seis siete ocho', result)
            self.assertIn('00:00:01,000 -->', result)
            self.assertIn('--> 00:00:05,000', result)

    def test_timestamp_rounds_across_minute(self):
        self.assertEqual(stamp(59.9996), '00:01:00,000')

    def test_colombia_default_watermark_is_preserved_and_can_be_disabled(self):
        base = {'branding':'branding/colombia_antano.png', 'subtitles':True, 'profile':'source'}
        self.assertEqual(colombia_postproduction_options({}, base)['branding'], base['branding'])
        self.assertIsNone(colombia_postproduction_options({'watermark_enabled':False}, base)['branding'])

    def test_padded_export_profiles_preserve_audio_and_source(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            snapshot = {'id':'misterios', 'strategy':'direct_t2v', 'subtitles':False, 'thumbnail':False}
            (project / 'proyecto.json').write_text(json.dumps({'channel':'misterios', 'channel_snapshot':snapshot}), encoding='utf-8')
            source = project / 'delivery.mp4'
            subprocess.run([resolve_media_tool('ffmpeg'), '-nostdin', '-v', 'error',
                            '-f', 'lavfi', '-i', 'color=c=red:s=144x256:r=10:d=1',
                            '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
                            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(source)],
                           check=True, capture_output=True, timeout=60)
            original_hash = sha(source)
            source.with_suffix('.audio.json').write_text(json.dumps({'final_sha256':original_hash, 'fingerprint':{'narrations':[]}}), encoding='utf-8')
            for profile, dimensions in (('square_720',(720,720)), ('horizontal_720',(1280,720))):
                with self.subTest(profile=profile):
                    output = export(project, source, 'misterios', {'profile':profile, 'subtitles':False, 'thumbnail':False})
                    video = next(stream for stream in probe(output)['streams'] if stream['codec_type']=='video')
                    self.assertEqual((video['width'], video['height']), dimensions)
                    self.assertEqual(audio_signature(source), audio_signature(output))
                    self.assertEqual(sha(source), original_hash)


if __name__ == '__main__': unittest.main()
