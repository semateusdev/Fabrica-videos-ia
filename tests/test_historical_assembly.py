import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import historical_assembly as assembly

@patch("historical_assembly.resolve_media_tool", side_effect=lambda name, configured=None: name)
class AssemblyTests(unittest.TestCase):
    def test_verified_pad_mute_command(self, resolve):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); clips=[root/'a.mp4', root/'b.mp4']
            for path in clips: path.write_bytes(b'TEST')
            inputs={'duration':1,'width':640,'height':480,'has_audio':False}
            output={'duration':2,'width':576,'height':1024,'has_audio':False}
            def run(command, **kwargs): Path(command[-1]).write_bytes(b'TEST output')
            with patch.object(assembly, 'probe_video', side_effect=[inputs, inputs, output]), patch.object(assembly.subprocess, 'run', side_effect=run) as call:
                result=assembly.assemble(clips, root/'final.mp4')
            self.assertEqual(result, output)
            command=call.call_args.args[0]
            self.assertIn('pad=576:1024', command[command.index('-filter_complex')+1])
            self.assertIn('-an', command)
            self.assertTrue((root/'final.mp4').is_file())

    def test_missing_audio_fails_before_encoding(self, resolve):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); clip=root/'a.mp4';clip.write_bytes(b'TEST')
            with patch.object(assembly, 'probe_video', return_value={'duration':1,'width':1,'height':1,'has_audio':False}), patch.object(assembly.subprocess, 'run') as run:
                with self.assertRaises(ValueError): assembly.assemble([clip], root/'out.mp4', audio='ambient')
                run.assert_not_called()

    def test_ai_reconstruction_disclosure_is_burned_into_every_clip(self, resolve):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); clip=root/'a.mp4';clip.write_bytes(b'TEST')
            with patch.object(assembly,'probe_video',side_effect=[{'duration':1,'width':480,'height':864,'has_audio':False},
                                                                   {'duration':1,'width':576,'height':1024,'has_audio':False}]), \
                 patch.object(assembly.subprocess,'run',side_effect=lambda command,**kwargs:Path(command[-1]).write_bytes(b'video')) as run:
                assembly.assemble([clip],root/'out.mp4',disclosure='AI reconstruction')
            graph=run.call_args.args[0][run.call_args.args[0].index('-filter_complex')+1]
            self.assertIn('drawtext=',graph)
            self.assertIn('disclosure.txt',graph)
            self.assertIn('fontcolor=white',graph)
