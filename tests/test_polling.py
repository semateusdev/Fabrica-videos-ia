import unittest
from unittest.mock import patch
import generar_videos

class PollingTests(unittest.TestCase):
    def test_timeout_retains_job_id(self):
        with patch.object(generar_videos.requests, 'get') as get:
            with self.assertRaisesRegex(TimeoutError, 'test-id'):
                generar_videos.wait_for_completion('test-id', timeout=0)
            get.assert_not_called()

    def test_completed_history(self):
        with patch.object(generar_videos.requests, 'get') as get:
            get.return_value.json.return_value = {'test-id': {'status': {'completed': True}}}
            self.assertTrue(generar_videos.wait_for_completion('test-id', timeout=1)['status']['completed'])
