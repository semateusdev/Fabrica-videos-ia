import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from media_tools import resolve_media_tool

class MediaToolTests(unittest.TestCase):
    def test_explicit_and_path_resolution(self):
        with patch('media_tools.shutil.which', side_effect=lambda value: '/test/tool' if value in ('ffmpeg','custom') else None), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_media_tool('ffmpeg'), '/test/tool')
            self.assertEqual(resolve_media_tool('ffmpeg','custom'), '/test/tool')
            with self.assertRaises(FileNotFoundError): resolve_media_tool('ffprobe','missing')

    def test_winget_and_environment_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            tool=Path(folder)/'Microsoft/WinGet/Packages/Example.FFmpeg/source/bin/ffprobe.exe'
            tool.parent.mkdir(parents=True); tool.write_bytes(b'TEST')
            with patch('media_tools.shutil.which', return_value=None), patch('media_tools._project_media_dir', return_value=Path(folder)/'missing'), patch.dict(os.environ, {'LOCALAPPDATA':folder}, clear=True):
                self.assertEqual(resolve_media_tool('ffprobe'), str(tool))
                with self.assertRaises(FileNotFoundError): resolve_media_tool('ffmpeg')
            with patch('media_tools.shutil.which', return_value='configured'), patch.dict(os.environ, {'FFPROBE_PATH':'custom'}, clear=True):
                self.assertEqual(resolve_media_tool('ffprobe'), 'configured')

    def test_project_relative_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = Path(folder) / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
            tool.write_bytes(b'TEST')
            with patch('media_tools.shutil.which', return_value=None), patch('media_tools._project_media_dir', return_value=Path(folder)), patch.dict(os.environ, {}, clear=True):
                self.assertEqual(resolve_media_tool('ffmpeg'), str(tool))
