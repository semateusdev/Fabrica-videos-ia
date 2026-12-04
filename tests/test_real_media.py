import subprocess
import tempfile
import unittest
from pathlib import Path
from historical_assembly import assemble
from media_tools import resolve_media_tool

class RealMediaTests(unittest.TestCase):
    def test_real_assembly_and_scene_samples(self):
        try:
            ffmpeg = resolve_media_tool('ffmpeg')
            resolve_media_tool('ffprobe')
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); clips=[]
            for index,(color,duration) in enumerate((('red',1),('blue',2))):
                path=root/f'clip{index}.mp4'
                subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i',f'color=c={color}:s=160x90:r=24:d={duration}',
                    '-f','lavfi','-i',f'sine=frequency=440:duration={duration}','-c:v','libx264',
                    '-pix_fmt','yuv420p','-c:a','aac','-shortest','-n',str(path)],check=True,timeout=60)
                clips.append(path)
            muted=assemble(clips,root/'muted.mp4',width=144,height=256,aspect='pad',audio='mute')
            ambient=assemble(clips,root/'ambient.mp4',width=144,height=256,aspect='crop',audio='ambient')
            disclosed=assemble(clips,root/'disclosed.mp4',width=576,height=1024,aspect='pad',audio='mute',disclosure='RECONSTRUCCION GENERADA CON IA')
            self.assertFalse(muted['has_audio']); self.assertTrue(ambient['has_audio'])
            self.assertEqual(disclosed['width'],576)
            self.assertAlmostEqual(muted['duration'],3,delta=.15)
