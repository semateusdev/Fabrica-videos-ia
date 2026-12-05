import hashlib
import tempfile
import unittest
from pathlib import Path

from postproduction import stamp, subtitles, export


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


if __name__ == '__main__': unittest.main()
