import hashlib
import json
import tempfile
import unittest
import subprocess
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
import historical_topic_pipeline as pipeline
from project_manager import save_scenes


class TopicPipelineTests(unittest.TestCase):
    def setUp(self):
        check=patch.object(pipeline,'verify_executed_graph',return_value='historyhash')
        check.start()
        self.addCleanup(check.stop)

    def test_legacy_migration_preserves_original_and_resumes_existing_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'old'; root.mkdir()
            old={'channel':'colombia_antano','topic':'Boyacá','scene_count':3,'duration_per_scene':5,'scenes':[]}
            original=json.dumps(old)
            (root/'proyecto.json').write_text(original,encoding='utf-8')
            migrated=Path(folder)/'old_creative_migration'; migrated.mkdir()
            (migrated/'proyecto.json').write_text(json.dumps({**old,'pipeline':pipeline.PIPELINE}),encoding='utf-8')
            with patch.object(pipeline,'resume_topic',wraps=pipeline.resume_topic) as resume, \
                 patch.object(pipeline,'generate_topic_project'), patch.object(pipeline,'deliver_topic_project',return_value='done'):
                (migrated/'escenas.json').write_text(json.dumps({'scenes':[]}),encoding='utf-8')
                (migrated/'creative').mkdir()
                (migrated/'creative/research.json').write_text('{}',encoding='utf-8')
                self.assertEqual(resume(root),'done')
                self.assertEqual(resume.call_count,2)
            self.assertEqual((root/'proyecto.json').read_text(encoding='utf-8'),original)

    def test_generic_formats_preserve_synthetic_source_dimensions(self):
        from media_tools import resolve_media_tool
        for fmt, dimensions in [('square', (128, 128)), ('horizontal', (160, 96))]:
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory(prefix='topic_format_') as folder:
                root = self.make_project(folder)
                clip = root/'videos'/'escena_001.mp4'
                subprocess.run([resolve_media_tool('ffmpeg'), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                                f'color=c=black:s={dimensions[0]}x{dimensions[1]}:r=24:d=1', '-c:v', 'libx264',
                                '-pix_fmt', 'yuv420p', str(clip)], check=True)
                digest = hashlib.sha256(clip.read_bytes()).hexdigest()
                meta = json.loads((root/'proyecto.json').read_text(encoding='utf-8'))
                meta.update(channel='format_test', topic='Fixture', channel_snapshot={'generation_format':fmt, 'id':'format_test', 'strategy':'direct_t2v', 'revision':1})
                meta['scenes'][0].update(status='completed', clip='videos/escena_001.mp4', clip_sha256=digest,
                                         requested_duration_seconds=1, generated_duration_seconds=1,
                                         prompt_id='fixture', workflow_sha256='fixture')
                (root/'proyecto.json').write_text(json.dumps(meta), encoding='utf-8')
                from audio_production import default_settings
                settings = default_settings(); settings.update(narration=False, ambient_volume=0)
                manifest = pipeline.deliver_topic_project(root, audio_settings=settings)
                output = root/manifest['final']['silent_assembly']
                probe = pipeline.probe_video(output)
                self.assertEqual((probe['width'], probe['height']), dimensions)
                self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), digest)
                with patch.object(pipeline, 'assemble', side_effect=AssertionError('assembly was regenerated')):
                    pipeline.deliver_topic_project(root, audio_settings=settings, reuse_only=True)

    def test_format_mismatch_blocks_completed_clip_recovery(self):
        with tempfile.TemporaryDirectory(prefix='topic_format_') as folder:
            root = self.make_project(folder)
            clip = root/'videos'/'escena_001.mp4'; clip.write_bytes(b'clip')
            meta = json.loads((root/'proyecto.json').read_text(encoding='utf-8'))
            meta.update(channel='format_test', channel_snapshot={'generation_format':'square', 'id':'format_test', 'strategy':'direct_t2v', 'revision':1})
            meta['scenes'][0].update(status='completed', clip='videos/escena_001.mp4', clip_sha256=hashlib.sha256(b'clip').hexdigest(),
                                     prompt='historic scene', generated_duration_seconds=5)
            (root/'proyecto.json').write_text(json.dumps(meta), encoding='utf-8')
            with patch.object(pipeline, 'probe_video', return_value={'duration':5, 'width':480, 'height':864}), \
                 patch.object(pipeline, 'submit_workflow') as submit:
                with self.assertRaisesRegex(ValueError, 'dimensions do not match'):
                    pipeline.generate_topic_project(root)
                submit.assert_not_called()
    def test_delivery_has_narration_and_preserves_disclosed_assembly(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(folder)
            clip=root/'videos'/'escena_001.mp4'; clip.write_bytes(b'clip')
            meta=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))
            meta['topic']='Test topic'
            meta['scenes'][0].update({'status':'completed','clip':'videos/escena_001.mp4',
                'clip_sha256':hashlib.sha256(b'clip').hexdigest(),'requested_duration_seconds':5,
                'generated_duration_seconds':5,'prompt_id':'job','workflow_sha256':'hash'})
            (root/'proyecto.json').write_text(json.dumps(meta),encoding='utf-8')
            probe={'duration':5,'width':576,'height':1024,'has_audio':False}
            def assemble(clips,output,**kwargs):
                self.assertEqual(kwargs,{'audio':'mute'})
                output.parent.mkdir(exist_ok=True); output.write_bytes(b'final')
                return probe
            audio_record={'final_sha256':'audiohash','probe':{**probe,'has_audio':True},'decode':'passed'}
            with patch.object(pipeline,'assemble',side_effect=assemble), patch.object(pipeline,'_decode_video',return_value={'ffmpeg_decode':'passed'}), patch.object(pipeline,'probe_video',return_value=probe), patch('audio_production.produce_audio',return_value=(root/'final'/'narrated.mp4',audio_record)):
                manifest=pipeline.deliver_topic_project(root)
            self.assertIsNone(manifest['visual_disclosure'])
            self.assertEqual(manifest['final']['presentation_policy'],'plain_narration_v1')
            self.assertTrue(manifest['final']['path'].endswith('narrated.mp4'))
            self.assertTrue(manifest['final']['silent_assembly'].endswith('video_final_reconstruccion.mp4'))

    def test_audio_only_does_not_create_missing_assembly(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(folder)
            clip=root/'videos'/'escena_001.mp4'; clip.write_bytes(b'clip')
            meta=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))
            meta['scenes'][0].update({'status':'completed','clip':'videos/escena_001.mp4',
                                       'clip_sha256':hashlib.sha256(b'clip').hexdigest()})
            (root/'proyecto.json').write_text(json.dumps(meta),encoding='utf-8')
            with patch.object(pipeline,'assemble') as assemble:
                with self.assertRaisesRegex(ValueError, 'Audio-only delivery requires'):
                    pipeline.deliver_topic_project(root, reuse_only=True)
                assemble.assert_not_called()

    def make_project(self, folder):
        root = Path(folder)
        for name in ('videos', 'final', 'research', 'creative'):
            (root / name).mkdir(parents=True, exist_ok=True)
        (root / 'proyecto.json').write_text(json.dumps({
            'channel': 'colombia_antano', 'pipeline': pipeline.PIPELINE,
            'duration_per_scene': 5, 'scene_count': 1
        }), encoding='utf-8')
        (root/'creative/research.json').write_text(json.dumps({'sources':[], 'limitations':['illustrative']}),encoding='utf-8')
        scene = {'id':1,'duration_seconds':5,'narration_es':'test','t2v_prompt_en':'historic scene',
                 'source_ids':['s1']}
        save_scenes(root,[scene])
        return root

    def test_t2v_submit_and_resume_without_duplicate(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root = self.make_project(folder)
            def download(video,path):
                path.write_bytes(b'test video')
                return path
            with patch.object(pipeline,'gpu_lock',side_effect=nullcontext), \
                 patch.object(pipeline,'before_comfy'), \
                 patch.object(pipeline,'submit_workflow',return_value='job') as submit, \
                 patch.object(pipeline,'wait_for_completion',return_value={}), \
                 patch.object(pipeline,'get_video_result',return_value={'filename':'x.mp4'}), \
                 patch.object(pipeline,'_download_video',side_effect=download), \
                 patch.object(pipeline,'probe_video',return_value={'duration':5,'width':576,'height':1024,'has_audio':False}), \
                 patch.object(pipeline,'_decode_video',return_value={'ffmpeg_decode':'passed'}):
                pipeline.generate_topic_project(root)
                pipeline.generate_topic_project(root)
                submit.assert_called_once()
                graph = submit.call_args.args[0]
                self.assertFalse(any(v['class_type']=='LoadImage' or 'lora' in v['class_type'].lower() for v in graph.values()))
                state=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]
                self.assertEqual(state['status'],'completed')
                self.assertEqual(state['source_ids'],['s1'])

    def test_ambiguous_submit_blocks_retry(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(folder)
            with patch.object(pipeline,'gpu_lock',side_effect=nullcontext), \
                 patch.object(pipeline,'before_comfy'), \
                 patch.object(pipeline,'submit_workflow',side_effect=TimeoutError('unknown')) as submit:
                with self.assertRaises(TimeoutError):
                    pipeline.generate_topic_project(root)
                with self.assertRaisesRegex(RuntimeError,'outcome unknown'):
                    pipeline.generate_topic_project(root)
                submit.assert_called_once()

    def test_changed_prompt_uses_versioned_clip_and_preserves_previous_generation(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(folder); old_clip=root/'videos'/'escena_001.mp4'; old_clip.write_bytes(b'old clip')
            plan=json.loads((root/'escenas.json').read_text(encoding='utf-8'))
            revised='Cinematic historical reconstruction of the documented test scene.'
            plan['scenes'][0]['t2v_prompt_en']=revised
            (root/'escenas.json').write_text(json.dumps(plan),encoding='utf-8')
            metadata=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))
            metadata['scenes'][0].update({'status':'completed','prompt_id':'old-job','prompt':'historic scene',
                'clip':'videos/escena_001.mp4','clip_sha256':hashlib.sha256(b'old clip').hexdigest(),
                'generated_duration_seconds':5,'source_ids':['s1'],'workflow_sha256':'old-workflow'})
            (root/'proyecto.json').write_text(json.dumps(metadata),encoding='utf-8')
            def download(video,path): path.write_bytes(b'new clip'); return path
            with patch.object(pipeline,'gpu_lock',side_effect=nullcontext), patch.object(pipeline,'before_comfy'), \
                 patch.object(pipeline,'submit_workflow',return_value='new-job'), patch.object(pipeline,'wait_for_completion',return_value={}), \
                 patch.object(pipeline,'get_video_result',return_value={'filename':'new.mp4'}), patch.object(pipeline,'_download_video',side_effect=download), \
                 patch.object(pipeline,'probe_video',return_value={'duration':5,'width':576,'height':1024,'has_audio':False}), \
                 patch.object(pipeline,'_decode_video',return_value={'ffmpeg_decode':'passed'}):
                pipeline.generate_topic_project(root)
            updated=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]
            self.assertEqual(updated['clip'],'videos/escena_001_r02.mp4')
            self.assertEqual(updated['status'],'completed')
            self.assertEqual(updated['generation_history'][0]['prompt_id'],'old-job')
            self.assertEqual(old_clip.read_bytes(),b'old clip')

    def test_untracked_clip_is_not_silently_regenerated(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(folder); (root/'videos'/'escena_001.mp4').write_bytes(b'untracked')
            with patch.object(pipeline,'gpu_lock',side_effect=nullcontext),patch.object(pipeline,'before_comfy'), \
                 patch.object(pipeline,'submit_workflow') as submit:
                with self.assertRaisesRegex(RuntimeError,'Untracked scene clip'):
                    pipeline.generate_topic_project(root)
                submit.assert_not_called()

    def test_recovery_preserves_revision_and_recovers_prior_comfy_history(self):
        with tempfile.TemporaryDirectory(prefix='topic_') as folder:
            root=self.make_project(Path(folder)/'project')
            old_clip=root/'videos'/'escena_001.mp4'; old_clip.write_bytes(b'old clip')
            current_clip=root/'videos'/'escena_001_r02.mp4'; current_clip.write_bytes(b'new clip')
            prompt='historic scene'
            old_graph={'1':{'class_type':'MiniMaxH3ImageToVideo','inputs':{'prompt':'previous prompt'}}}
            current_graph={'1':{'class_type':'MiniMaxH3ImageToVideo','inputs':{'prompt':prompt}}}
            def job(job_id,graph,filename):
                return {'status':{'status_str':'success','completed':True,'messages':[]},
                    'prompt':[0,job_id,graph,{},'92'],
                    'outputs':{'92':{'images':[{'filename':filename,'subfolder':'video','type':'output'}]}}}
            history={'old-job':job('old-job',old_graph,'Colombia_project_escena_001_00001_.mp4'),
                     'new-job':job('new-job',current_graph,'Colombia_project_escena_001_00002_.mp4')}
            (root/'delivery').mkdir(exist_ok=True)
            manifest={'scenes':[{'id':1,'prompt_id':'new-job','clip':'videos/escena_001_r02.mp4',
                'clip_sha256':hashlib.sha256(current_clip.read_bytes()).hexdigest(),'source_ids':['s1'],
                'requested_duration_seconds':5,'generated_duration_seconds':5,'workflow_sha256':'saved-hash'}]}
            (root/'delivery'/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
            queue=type('Response',(),{'raise_for_status':lambda self:None,'json':lambda self:{'queue_running':[],'queue_pending':[]}})()
            histories=type('Response',(),{'raise_for_status':lambda self:None,'json':lambda self:history})()
            current=type('Response',(),{'raise_for_status':lambda self:None,'json':lambda self:{'new-job':history['new-job']}})()
            def get(url,**kwargs):
                if url.endswith('/queue'): return queue
                if kwargs.get('params'): return histories
                return current
            with patch.object(pipeline.requests,'get',side_effect=get), \
                 patch.object(pipeline,'probe_video',return_value={'duration':5,'width':576,'height':1024,'has_audio':False}), \
                 patch.object(pipeline,'_decode_video',return_value={'ffmpeg_decode':'passed'}):
                pipeline.recover_topic_state(root)
            restored=json.loads((root/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]
            self.assertEqual(restored['revision'],2)
            self.assertEqual(restored['generation_history'][0]['prompt_id'],'old-job')
            self.assertEqual(restored['generation_history'][0]['clip_sha256'],hashlib.sha256(old_clip.read_bytes()).hexdigest())
