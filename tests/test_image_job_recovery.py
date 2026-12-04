import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import generar_imagenes as images

WORKFLOW = images.ROOT / 'workflow_image_api.json'
PNG = b'\x89PNG\r\n\x1a\nTEST'

class ImageJobRecoveryTests(unittest.TestCase):
    def test_ambiguous_submission_does_not_resubmit(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(images,'ROOT',Path(folder)):
            with patch.object(images,'request',side_effect=TimeoutError('TEST')) as request:
                with self.assertRaises(TimeoutError): images.generate_image('TEST','project',1,workflow_path=WORKFLOW)
                with self.assertRaisesRegex(RuntimeError,'outcome is unknown'): images.generate_image('TEST','project',1,workflow_path=WORKFLOW)
                self.assertEqual(request.call_count,1)

    def test_submitted_job_is_recovered_without_duplicate(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(images,'ROOT',Path(folder)):
            output={'status':{'completed':True},'outputs':{'10':{'images':[{'filename':'test.png','subfolder':'','type':'output'}]}}}
            def first(base,route,payload=None):
                self.assertEqual(route,'/prompt'); return json.dumps({'prompt_id':'test-job'}).encode()
            with patch.object(images,'request',side_effect=first):
                with self.assertRaises(TimeoutError): images.generate_image('TEST','project',1,seed=42,workflow_path=WORKFLOW,timeout=0)
            calls=[]
            def second(base,route,payload=None):
                calls.append(route)
                if route.startswith('/history/'): return json.dumps({'test-job':output}).encode()
                if route.startswith('/view?'): return PNG
                self.fail('Unexpected request '+route)
            with patch.object(images,'request',side_effect=second):
                result=images.generate_image('TEST','project',1,seed=42,workflow_path=WORKFLOW,timeout=1)
            self.assertEqual(result.read_bytes(),PNG)
            self.assertNotIn('/prompt',calls)
            job=list((result.parent/'.image_jobs').glob('*.json'))[0]
            self.assertEqual(json.loads(job.read_text(encoding='utf-8'))['state'],'completed')
