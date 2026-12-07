import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fabrica

class SimpleCliTests(unittest.TestCase):
    def setUp(self):
        self.snapshots = {ident: {'id': ident, 'revision': 4, 'archived': False, 'production_available': True,
                                  'default_scene_count':3, 'default_scene_duration':10 if ident == 'timo' else 5}
                          for ident in ('colombia_antano', 'timo')}
        self.history = {ident:[{'revision':1,'configuration':{'default_scene_count':3,'default_scene_duration':10 if ident == 'timo' else 5}},
                               {'revision':4,'configuration':{'default_scene_count':3,'default_scene_duration':10 if ident == 'timo' else 5}}]
                        for ident in self.snapshots}
        registry = patch('backend.channel_registry.get', side_effect=lambda ident: self.snapshots.get(ident))
        registry.start()
        self.addCleanup(registry.stop)
        history = patch('backend.channel_registry.revisions', side_effect=lambda ident: self.history[ident])
        history.start()
        self.addCleanup(history.stop)

    def test_colombia_spanish_flags(self):
        argv=['fabrica.py','--flujo','colombia','--tema','Tranvia de Bogota','--nombre','prueba','--escenas','2','--duracion','5']
        with patch.object(sys,'argv',argv), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        produce.assert_called_once_with('Tranvia de Bogota',name='prueba',count=2,duration=5,channel_snapshot=self.snapshots['colombia_antano'])

    def test_topic_alone_defaults_to_colombia(self):
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia']), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        produce.assert_called_once_with('Historia',name=None,count=3,duration=10,channel_snapshot=self.snapshots['colombia_antano'])

    def test_timo_flags_preserve_image_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            story=Path(tmp)/'story.txt';story.write_text('Una aventura',encoding='utf-8')
            argv=['fabrica.py','--flujo','timo','--nombre','aventura','--historia',str(story),'--no-validar-imagenes']
            with patch.object(sys,'argv',argv), patch('fabrica.ejecutar_fabrica') as run:
                fabrica.main()
        run.assert_called_once_with(channel='timo',name='aventura',story='Una aventura',scenes=2,duration=10,validate_images=False,channel_snapshot=self.snapshots['timo'])

    def test_legacy_cli_uses_edited_defaults_and_honors_explicit_overrides(self):
        self.snapshots['colombia_antano'].update(default_scene_count=4, default_scene_duration=8)
        self.history['colombia_antano'][-1]['configuration'].update(default_scene_count=4, default_scene_duration=8)
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia']), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        self.assertEqual((produce.call_args.kwargs['count'],produce.call_args.kwargs['duration']), (4,8))
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia','--escenas','2','--duracion','6']), patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        self.assertEqual((produce.call_args.kwargs['count'],produce.call_args.kwargs['duration']), (2,6))
        self.snapshots['timo'].update(default_scene_count=5, default_scene_duration=7)
        self.history['timo'][-1]['configuration'].update(default_scene_count=5, default_scene_duration=7)
        with tempfile.TemporaryDirectory() as tmp:
            story=Path(tmp)/'story.txt';story.write_text('Una aventura',encoding='utf-8')
            with patch.object(sys,'argv',['fabrica.py','--flujo','timo','--nombre','aventura','--historia',str(story)]), patch('fabrica.ejecutar_fabrica') as run:
                fabrica.main()
        self.assertEqual((run.call_args.kwargs['scenes'],run.call_args.kwargs['duration']), (5,7))

    def test_legacy_cli_retains_intent_after_default_is_changed_back(self):
        self.history['timo'].insert(1, {'revision':2,'configuration':{'default_scene_count':4,'default_scene_duration':10}})
        self.assertEqual(fabrica.legacy_cli_defaults(self.snapshots['timo']), (3,10))

    def test_legacy_cli_ignores_revisions_newer_than_the_snapshot(self):
        self.history['timo'].append({'revision':5,'configuration':{'default_scene_count':8,'default_scene_duration':8}})
        self.assertEqual(fabrica.legacy_cli_defaults(self.snapshots['timo']), (2,10))

    def test_archived_legacy_channels_cannot_start(self):
        for ident in ('colombia_antano', 'timo'):
            with self.subTest(channel=ident):
                self.snapshots[ident]['archived'] = True
                with patch.object(sys, 'argv', ['fabrica.py', '--flujo', ident, '--tema', 'Tema']), \
                        patch('historical_topic_pipeline.produce') as produce, patch('fabrica.ejecutar_fabrica') as run:
                    with self.assertRaises(SystemExit): fabrica.main()
                produce.assert_not_called()
                run.assert_not_called()

    def test_legacy_configured_model_is_validated_before_start(self):
        from llm_provider import ProviderError
        self.snapshots['colombia_antano'].update(llm_provider='openrouter', llm_model='unavailable')
        with patch.object(sys, 'argv', ['fabrica.py', '--tema', 'Tema']), \
                patch('llm_provider.load_config', return_value={}), \
                patch('llm_provider.validate_channel_llm', side_effect=ProviderError('unavailable')), \
                patch('historical_topic_pipeline.produce') as produce:
            with self.assertRaises(SystemExit): fabrica.main()
        produce.assert_not_called()

    def test_resume_spanish_alias(self):
        with patch.object(sys,'argv',['fabrica.py','--reanudar','project']), patch('fabrica.reanudar_fabrica') as resume:
            fabrica.main()
        resume.assert_called_once_with('project',None)

    def test_invalid_duration_is_rejected(self):
        with patch.object(sys,'argv',['fabrica.py','--tema','Historia','--duracion','0']), patch('historical_topic_pipeline.produce') as produce:
            with self.assertRaises(SystemExit): fabrica.main()
        produce.assert_not_called()

    def test_registered_channel_uses_snapshot_and_configured_defaults(self):
        snapshot={'id':'misterios','name':'Misterios','revision':4,'archived':False,'production_available':True,
                  'input_type':'topic','strategy':'direct_t2v','default_scene_count':4,'default_scene_duration':8}
        argv=['fabrica.py','--flujo','misterios','--tema','El universo','--nombre','prueba','--plan-only']
        with patch.object(sys,'argv',argv), patch('backend.channel_registry.get',return_value=snapshot), \
                patch('llm_provider.load_config',return_value={'mode':'local'}), \
                patch('historical_topic_pipeline.produce') as produce:
            fabrica.main()
        produce.assert_called_once_with('El universo',name='prueba',count=4,duration=8,plan_only=True,
                                        research=None,channel_snapshot=snapshot)

    def test_registered_archived_channel_cannot_start(self):
        snapshot={'id':'misterios','archived':True,'production_available':True}
        with patch.object(sys,'argv',['fabrica.py','--flujo','misterios','--tema','Tema']), \
                patch('backend.channel_registry.get',return_value=snapshot), \
                patch('historical_topic_pipeline.produce') as produce:
            with self.assertRaises(SystemExit): fabrica.main()
        produce.assert_not_called()

    def test_former_mystery_identifier_uses_registered_generic_strategy(self):
        snapshot={'id':'canal_misterio','name':'Misterio','revision':1,'archived':False,'production_available':True,
                  'input_type':'topic','strategy':'direct_t2v','default_scene_count':4,'default_scene_duration':7}
        with patch.object(sys,'argv',['fabrica.py','--flujo','canal_misterio','--tema','El universo','--plan-only']), \
                patch('backend.channel_registry.get',return_value=snapshot), \
                patch('llm_provider.load_config',return_value={'mode':'local'}), \
                patch('historical_topic_pipeline.produce') as produce, patch('fabrica.ejecutar_fabrica') as legacy:
            fabrica.main()
        produce.assert_called_once_with('El universo',name=None,count=4,duration=7,plan_only=True,
                                        research=None,channel_snapshot=snapshot)
        legacy.assert_not_called()

    def test_generic_cli_checks_duration_against_strategy_capabilities(self):
        snapshot={'id':'cosmos','name':'Cosmos','revision':1,'archived':False,'production_available':True,
                  'input_type':'topic','strategy':'direct_t2v','default_scene_count':1,'default_scene_duration':5}
        capability={'duration_seconds':{'min':3,'max':8}}
        with patch.object(sys,'argv',['fabrica.py','--flujo','cosmos','--tema','Tema','--duracion','9']), \
                patch('backend.channel_registry.get',return_value=snapshot), \
                patch('llm_provider.load_config',return_value={'mode':'local'}), \
                patch('production_strategies.strategy',return_value=capability), \
                patch('historical_topic_pipeline.produce') as produce:
            with self.assertRaises(SystemExit): fabrica.main()
        produce.assert_not_called()

    def test_registered_story_input_reaches_generic_pipeline(self):
        snapshot={'id':'historia','name':'Historia','revision':2,'archived':False,'production_available':True,
                  'input_type':'story','strategy':'reference_i2v','default_scene_count':2,'default_scene_duration':5}
        with tempfile.TemporaryDirectory() as tmp:
            story=Path(tmp)/'story.txt';story.write_text('Una historia',encoding='utf-8')
            with patch.object(sys,'argv',['fabrica.py','--flujo','historia','--historia',str(story),'--no-research','--plan-only']), \
                    patch('backend.channel_registry.get',return_value=snapshot), \
                    patch('llm_provider.load_config',return_value={'mode':'local'}), \
                    patch('historical_topic_pipeline.produce') as produce:
                fabrica.main()
        produce.assert_called_once_with('Una historia',name=None,count=2,duration=5,plan_only=True,
                                        research=False,channel_snapshot=snapshot)
