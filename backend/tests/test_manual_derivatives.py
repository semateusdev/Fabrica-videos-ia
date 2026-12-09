import hashlib
import subprocess
from pathlib import Path
from unittest.mock import patch

from backend import delivery_events,jobs,manual_derivatives,manual_media,persistence,publishing
from backend.tests.test_manual_reminders import ManualReminderTest
from media_tools import resolve_media_tool


class ManualDerivativeTest(ManualReminderTest):
    def test_incompatible_synthetic_video_creates_verified_copy_without_touching_source(self):
        project=Path(self.temp.name)/'source';(project/'final').mkdir(parents=True)
        original=project/'final'/'video.mp4'
        subprocess.run([resolve_media_tool('ffmpeg'),'-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=480x640:r=15',
            '-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','1.2','-c:v','mpeg4','-c:a','aac',str(original)],
            check=True,capture_output=True,timeout=60)
        digest=hashlib.sha256(original.read_bytes()).hexdigest()
        job=jobs.create('new_video','dynamic','synthetic',parameters={'text':'Prueba'});jobs.update(job['id'],'running')
        self.assertTrue(delivery_events.complete(job,('final/video.mp4',digest)));self.assertTrue(publishing.process_delivery())
        with persistence.connect() as db:ident=db.execute("SELECT id FROM publications WHERE project_id='synthetic'").fetchone()[0]
        with (patch('backend.publishing_media.project_path',return_value=project),
              patch('backend.manual_derivatives.project_path',return_value=project)):
            self.assertTrue(manual_media.process_one())
            derivative=manual_derivatives.get(ident);self.assertEqual(derivative['state'],'ready')
            self.assertEqual(derivative['source_hash'],digest);self.assertNotEqual(derivative['artifact_hash'],digest)
            self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),digest)
            report=derivative['report'];self.assertFalse(report['platform_confirmed'])
            self.assertEqual(report['observed']['video_codec'],'h264');self.assertEqual(report['observed']['frame_rate'],24)
            self.assertEqual(self.client.get('/api/publishing/publications/'+ident+'/download-derivative').status_code,200)
            self.assertFalse(manual_media.process_one())
            self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),digest)
            copy=manual_derivatives.verified_path(ident);copy.write_bytes(b'changed derivative fixture')
            self.assertEqual(self.client.get('/api/publishing/publications/'+ident+'/download-derivative').status_code,409)
            original.write_bytes(b'changed synthetic fixture')
            self.assertEqual(self.client.get('/api/publishing/publications/'+ident+'/download-derivative').status_code,409)

    def test_plan_reuses_compatible_files_and_does_not_trim_long_videos(self):
        base={'observed':{'width':480,'height':640,'frame_rate':24,'rotation_degrees':0,'display_aspect_ratio':0.75},
              'checks':[{'code':key,'status':'pass'} for key in ('decode','video_audio','api_codec','api_frame_rate','api_dimensions','api_duration','api_size')]}
        self.assertIsNone(manual_derivatives._plan(base))
        base['checks'][2]['status']='fail';base['checks'][5]['status']='fail'
        self.assertIsNone(manual_derivatives._plan(base))
