import unittest
from unittest.mock import Mock
import gpu_coordinator as gpu

class CoordinatorTests(unittest.TestCase):
    def test_busy_queue_never_unloads(self):
        session = Mock()
        session.get.return_value.json.return_value = {'queue_running': [1], 'queue_pending': []}
        with self.assertRaises(RuntimeError): gpu.before_ollama(session=session)
        session.post.assert_not_called()

    def test_release_and_ollama_gate(self):
        session = Mock()
        queue, stats = Mock(), Mock()
        queue.json.return_value = {'queue_running': [], 'queue_pending': []}
        stats.json.return_value = {'devices': [{'type': 'cuda', 'torch_vram_total': 0}]}
        session.get.side_effect = [queue, stats]
        gpu.before_ollama(session=session)
        session.post.assert_called_once()
        session = Mock(); session.get.return_value.json.return_value = {'models': [{'name':'TEST'}]}
        with self.assertRaises(RuntimeError): gpu.before_comfy(session=session)

    def test_comfy_queue_rejects_other_jobs_but_allows_recovery(self):
        session = Mock()
        ollama, queue = Mock(), Mock()
        ollama.json.return_value = {'models': []}
        queue.json.return_value = {'queue_running': [[0, 'existing']], 'queue_pending': []}
        session.get.side_effect = [ollama, queue]
        gpu.before_comfy(session=session, prompt_id='existing')
        session.get.side_effect = [ollama, queue]
        with self.assertRaises(RuntimeError): gpu.before_comfy(session=session)

    def test_invalid_queue_never_unloads(self):
        session = Mock()
        session.get.return_value.json.return_value = {}
        with self.assertRaises(RuntimeError): gpu.before_ollama(session=session)
        session.post.assert_not_called()

    def test_release_poll_waits_for_verified_zero(self):
        session=Mock(); queue, busy, free = Mock(), Mock(), Mock()
        queue.json.return_value={'queue_running':[], 'queue_pending':[]}
        busy.json.return_value={'devices':[{'type':'cuda','torch_vram_total':33554432}]}
        free.json.return_value={'devices':[{'type':'cuda','torch_vram_total':0}]}
        session.get.side_effect=[queue,busy,free]
        with unittest.mock.patch('gpu_coordinator.time.sleep'):
            result=gpu.before_ollama(session=session,release_timeout=1)
        self.assertEqual(result['devices'][0]['torch_vram_total'],0)

    def test_release_timeout_fails_closed(self):
        session=Mock(); queue, busy=Mock(),Mock()
        queue.json.return_value={'queue_running':[], 'queue_pending':[]}
        busy.json.return_value={'devices':[{'type':'cuda','torch_vram_total':33554432}]}
        session.get.side_effect=[queue,busy]
        with self.assertRaises(RuntimeError): gpu.before_ollama(session=session,release_timeout=0)

    def test_small_allocator_residue_requires_free_vram(self):
        session=Mock(); queue, stats=Mock(),Mock()
        queue.json.return_value={'queue_running':[], 'queue_pending':[]}
        stats.json.return_value={'devices':[{'type':'cuda','torch_vram_total':67108864, 'torch_vram_free':33554432, 'vram_free':7*1024**3}]}
        session.get.side_effect=[queue,stats]
        gpu.before_ollama(session=session,release_timeout=0)
        stats.json.return_value['devices'][0]['vram_free']=1024**3
        session.get.side_effect=[queue,stats]
        with self.assertRaises(RuntimeError): gpu.before_ollama(session=session,release_timeout=0)

    def test_live_model_allocation_is_not_residual(self):
        session=Mock(); queue, stats=Mock(),Mock()
        queue.json.return_value={'queue_running':[], 'queue_pending':[]}
        stats.json.return_value={'devices':[{'type':'cuda','torch_vram_total':1024**3, 'torch_vram_free':0, 'vram_free':7*1024**3}]}
        session.get.side_effect=[queue,stats]
        with self.assertRaises(RuntimeError): gpu.before_ollama(session=session,release_timeout=0)
