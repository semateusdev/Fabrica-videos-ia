import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fabrica

class SimpleCliTests(unittest.TestCase):
    def test_colombia_spanish_flags(self):
        argv=['fabrica.py','--flujo','colombia','--tema','Tranvia de Bogota','--nombre','prueba','--escenas','2','--duracion','5']
        with patch.object(sys,'argv',argv), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        produce.assert_called_once_with('Tranvia de Bogota',name='prueba',count=2,duration=5)

    def test_topic_alone_defaults_to_colombia(self):
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia']), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        produce.assert_called_once_with('Historia',name=None,count=3,duration=10)

    def test_timo_flags_preserve_image_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            story=Path(tmp)/'story.txt';story.write_text('Una aventura',encoding='utf-8')
            argv=['fabrica.py','--flujo','timo','--nombre','aventura','--historia',str(story),'--no-validar-imagenes']
            with patch.object(sys,'argv',argv), patch('fabrica.ejecutar_fabrica') as run:
                fabrica.main()
        run.assert_called_once_with(channel='timo',name='aventura',story='Una aventura',scenes=2,duration=10,validate_images=False)

    def test_resume_spanish_alias(self):
        with patch.object(sys,'argv',['fabrica.py','--reanudar','project']), patch('fabrica.reanudar_fabrica') as resume:
            fabrica.main()
        resume.assert_called_once_with('project',None)

    def test_invalid_duration_is_rejected(self):
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia','--duracion','0']), patch('historical_topic_pipeline.produce') as produce:
            with self.assertRaises(SystemExit): fabrica.main()
        produce.assert_not_called()
