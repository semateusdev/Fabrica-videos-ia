import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import generar_proyecto

class ChannelStrategyTests(unittest.TestCase):
    def test_timo_uses_existing_strategy(self):
        scene = {'id': 1}
        with patch.object(generar_proyecto, 'prepare_scene_workflow', return_value=({}, 'I2V')) as generic:
            generar_proyecto.prepare_channel_workflow('timo', scene, Path('test'), 'TEST')
            generic.assert_called_once_with(scene, Path('test'), 'TEST')
