import subprocess
import sys
import unittest
import gpu_coordinator

class GPULockTests(unittest.TestCase):
    def test_second_process_cannot_acquire_until_release(self):
        command=[sys.executable,'-c','from gpu_coordinator import gpu_lock\nwith gpu_lock(): pass']
        with gpu_coordinator.gpu_lock():
            busy=subprocess.run(command,capture_output=True,text=True,timeout=10)
            self.assertNotEqual(busy.returncode,0)
            self.assertIn('Another factory process',busy.stderr)
        free=subprocess.run(command,capture_output=True,text=True,timeout=10)
        self.assertEqual(free.returncode,0,free.stderr)
