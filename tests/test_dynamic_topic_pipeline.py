"""Offline integration for configurable channels through the real planner."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fabrica
import historical_topic_pipeline as pipeline


class DynamicTopicPipelineTests(unittest.TestCase):
    def test_research_choice_survives_interruption_before_planning(self):
        for requested in (True, False):
            with self.subTest(research=requested), tempfile.TemporaryDirectory() as temp, \
                    patch('project_manager.PROJECTS_DIR', Path(temp)):
                snapshot = {'id':'misterios', 'name':'Misterios', 'revision':1, 'strategy':'direct_t2v',
                            'research_strategy':'colombia_historical'}
                with patch('colombia_creative.prepare', side_effect=RuntimeError('interrupted')):
                    with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                        pipeline.produce('El universo', name='prueba', count=1, duration=5,
                                         research=requested, channel_snapshot=snapshot)
                project = Path(temp)/'misterios'/'prueba'
                saved = json.loads((project/'proyecto.json').read_text(encoding='utf-8'))
                self.assertIs(saved['production_request']['research'], requested)
                with patch('colombia_creative.prepare') as prepare, \
                        patch.object(pipeline, 'generate_topic_project'), \
                        patch.object(pipeline, 'deliver_topic_project', return_value='delivery'):
                    self.assertEqual(pipeline.resume_topic(project), 'delivery')
                self.assertIs(prepare.call_args.kwargs['research'], requested)
                self.assertEqual(prepare.call_args.kwargs['channel_config'], snapshot)

    def test_research_strategy_defaults_keep_legacy_behavior(self):
        self.assertTrue(pipeline.research_requested('colombia_antano', {}))
        self.assertFalse(pipeline.research_requested('misterios', {}))
        self.assertFalse(pipeline.research_requested('colombia_antano', {'research_strategy':'none'}))
        self.assertTrue(pipeline.research_requested('misterios', {'research_strategy':'colombia_historical'}))

    def test_optional_research_failure_does_not_block_planning(self):
        snapshot = {'id':'misterios', 'name':'Misterios', 'revision':1, 'strategy':'direct_t2v',
                    'research_strategy':'colombia_historical'}
        plan = {'hook':'Inicio', 'setting':'Cielo', 'visual_style':'Oscuro', 'continuity':'Estrellas',
                'closure':'Final', 'uncertainties':['Sin fuentes'],
                'scenes':[{'id':1,'action':'Brilla una estrella','narration_es':'Una estrella brilla.'}]}
        prompts = {'scenes':[{'id':1,'prompt_en':'A star shines.'}]}
        with tempfile.TemporaryDirectory() as temp, patch('project_manager.PROJECTS_DIR', Path(temp)), \
                patch('historical_research.collect', side_effect=ConnectionError('offline')) as collect, \
                patch('colombia_creative.call', side_effect=[plan, prompts]):
            project = pipeline.produce('Una estrella', name='prueba', count=1, duration=5,
                                       plan_only=True, channel_snapshot=snapshot)
            evidence = json.loads((project/'creative'/'research.json').read_text(encoding='utf-8'))
            collect.assert_called_once()
            self.assertEqual(evidence['sources'], [])
            self.assertIn('offline', evidence['limitations'][0])
            self.assertTrue((project/'escenas.json').exists())

    def test_generic_channel_plan_and_resume_keep_project_snapshot(self):
        snapshot = {'id': 'misterios_universales', 'revision': 3, 'schema_version': 1,
                    'name': 'Misterios universales', 'strategy': 'direct_t2v', 'input_type': 'topic',
                    'theme': 'Cosmos', 'audience': 'Curiosos', 'language': 'es', 'narration_language':'en-US',
                    'description': 'Historias del universo', 'editorial_instructions': 'Narrar con asombro',
                    'visual_instructions': 'Cielo estrellado'}
        calls = []

        def fixture(project, stage, instruction, data, schema):
            calls.append((stage, instruction, data))
            if stage == 'creative_plan':
                return {'hook': 'Inicio', 'setting': 'Espacio', 'visual_style': 'Oscuro', 'continuity': 'Estrellas',
                        'closure': 'Final', 'uncertainties': [],
                        'scenes': [{'id': 1, 'action': 'Una estrella brilla', 'narration_es': 'Una estrella brilla.'}]}
            return {'scenes': [{'id': 1, 'prompt_en': 'A star shines in deep space.'}]}

        with tempfile.TemporaryDirectory() as temp, patch('project_manager.PROJECTS_DIR', Path(temp)), \
                patch('colombia_creative.call', side_effect=fixture):
            project = pipeline.produce('El universo', name='prueba', count=1, duration=5, plan_only=True,
                                       research=False, channel_snapshot=snapshot)
            metadata = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
            self.assertEqual(metadata['channel_snapshot'], snapshot)
            self.assertEqual(metadata['channel'], snapshot['id'])
            self.assertEqual(calls[0][2]['channel']['editorial_instructions'], 'Narrar con asombro')
            self.assertEqual(calls[0][2]['channel']['narration_language'], 'en-US')
            self.assertIn('narration_language', calls[0][1])
            self.assertEqual(calls[1][2]['channel']['visual_instructions'], 'Cielo estrellado')
            self.assertNotIn('Colombian', calls[0][1])
            with patch.object(pipeline, 'generate_topic_project') as generate, \
                    patch.object(pipeline, 'deliver_topic_project', return_value='delivery'):
                self.assertEqual(fabrica.reanudar_fabrica(project), 'delivery')
                generate.assert_called_once_with(project.resolve())
            self.assertEqual(json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))['channel_snapshot'], snapshot)

    def test_synthetic_audio_and_postproduction_use_snapshot(self):
        import hashlib
        import audio_production as audio
        from historical_assembly import assemble
        from postproduction import export, audio_signature
        from tests.test_audio_production import SyntheticProvider

        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            (project / 'final').mkdir()
            clip = project / 'clip.mp4'
            audio.run([audio.resolve_media_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i',
                       'color=c=blue:s=64x64:r=24:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)])
            source_hash = hashlib.sha256(clip.read_bytes()).hexdigest()
            base = project / 'final' / 'silent.mp4'
            assemble([clip], base, width=64, height=64)
            snapshot = {'id': 'misterios', 'strategy': 'direct_t2v', 'revision': 1,
                        'subtitles': True, 'subtitle_mode': 'selectable', 'thumbnail': False, 'export_profile': 'source', 'language':'es', 'narration_language':'en-US'}
            (project / 'proyecto.json').write_text(json.dumps({'channel': 'misterios', 'channel_snapshot': snapshot}), encoding='utf-8')
            scenes = [{'id': 1, 'narration_es': 'Una estrella brilla.', 't2v_prompt_en':'A person walks on grass.'}]
            (project / 'escenas.json').write_text(json.dumps({'scenes': scenes}), encoding='utf-8')
            audio_file, record = audio.produce_audio(project, base, [clip], scenes, provider=SyntheticProvider(),
                                                     voice='es-CO-TestNeural', ambient_volume=0, ducking=False)
            varied, varied_record = audio.produce_audio(project, base, [clip], scenes, provider=SyntheticProvider(),
                                                        voice='es-CO-TestNeural', ambient_volume=0, ducking=False,
                                                        narration_volume=0.5, loudness_lufs=-20)
            self.assertNotEqual(varied, audio_file)
            self.assertEqual(varied_record['fingerprint']['settings']['narration_volume'], 0.5)
            self.assertEqual(varied_record['fingerprint']['settings']['loudness_lufs'], -20)
            output = export(project, audio_file, 'misterios', {})
            streams = audio.probe(output)['streams']
            subtitle = next(stream for stream in streams if stream['codec_type'] == 'subtitle')
            self.assertEqual(subtitle.get('tags', {}).get('language'), 'eng')
            self.assertEqual(record['fingerprint']['settings']['voice'], 'es-CO-TestNeural')
            self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), source_hash)
            self.assertFalse(output.with_suffix('.jpg').exists())
            from backend import channel_assets
            from PIL import Image
            import io
            image = io.BytesIO(); Image.new('RGBA', (12, 12), color=(255,0,0,255)).save(image, format='PNG')
            with patch.object(channel_assets, 'ROOT', project), patch.object(channel_assets, 'WATERMARK_ROOT', project/'watermarks'):
                watermark = channel_assets.save_image(image.getvalue(), 'watermarks')
                snapshot.update(subtitle_mode='burn', subtitle_font_size=12, subtitle_color='#FFEEDD',
                                subtitle_outline_color='#000000', subtitle_position='top', subtitle_words_per_phrase=2,
                                watermark=watermark, watermark_position='bottom_left', watermark_width=20)
                (project / 'proyecto.json').write_text(json.dumps({'channel':'misterios', 'channel_snapshot':snapshot}), encoding='utf-8')
                styled = export(project, audio_file, 'misterios', {})
                self.assertEqual(audio_signature(audio_file), audio_signature(styled))
                self.assertNotEqual(styled, output)
                srt = styled.with_suffix('.srt').read_text(encoding='utf-8')
                self.assertIn('Una estrella', srt); self.assertIn('brilla.', srt); self.assertEqual(srt.count('-->'), 2)
            with patch('audio_production.EdgeTTS') as tts:
                no_voice, silent_record = audio.produce_audio(project, base, [clip], scenes, narration=False, ambient_volume=0)
                tts.assert_not_called()
            self.assertEqual(silent_record['fingerprint']['narrations'], [])
            self.assertTrue(audio.probe(no_voice)['streams'])
            snapshot.update(subtitles=False, narration_enabled=False, watermark=None)
            (project / 'proyecto.json').write_text(json.dumps({'channel': 'misterios', 'channel_snapshot': snapshot}), encoding='utf-8')
            no_voice_export = export(project, no_voice, 'misterios', {})
            self.assertTrue(no_voice_export.is_file())
            layered, layer_record = audio.produce_audio(project, base, [clip], scenes, narration=False, ambient_volume=0,
                                                        ambience_category='rain', ambience_volume=0.4,
                                                        sound_effects=True, effects_volume=0.6)
            events = layer_record['fingerprint']['sound_events']
            self.assertTrue(any(event['category']=='rain' for event in events))
            self.assertTrue(any(event['category'].startswith('footsteps_') for event in events))
            self.assertTrue(all(event['start'] + event['duration'] <= 2.01 for event in events))
            self.assertNotEqual(layered, no_voice)
            again, _ = audio.produce_audio(project, base, [clip], scenes, narration=False, ambient_volume=0,
                                           ambience_category='rain', ambience_volume=0.4, sound_effects=True, effects_volume=0.6)
            self.assertEqual(again, layered)
            def video_hash(path):
                return audio.run([audio.resolve_media_tool('ffmpeg'), '-v','error','-i',str(path),'-map','0:v:0',
                                  '-f','hash','-hash','sha256','-']).stdout.strip()
            self.assertEqual(video_hash(base), video_hash(layered))
            self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), source_hash)
            import wave
            custom_data = io.BytesIO()
            with wave.open(custom_data, 'wb') as wav:
                wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                wav.writeframes(b'\x00\x00' * 16000)
            with patch.object(channel_assets, 'ROOT', project), patch.object(channel_assets, 'SOUND_ROOT', project/'channel_sounds'):
                sound_id = channel_assets.save_sound(custom_data.getvalue())
                custom_output, custom_record = audio.produce_audio(project, base, [clip], scenes, narration=False,
                                                                    ambient_volume=0, ambience_category='custom',
                                                                    ambience_asset=sound_id)
                self.assertTrue(custom_output.is_file())
                self.assertEqual(custom_record['fingerprint']['sound_events'][0]['asset_sha256'], sound_id[:64])
                self.assertEqual(video_hash(base), video_hash(custom_output))
                effect_output, effect_record = audio.produce_audio(project, base, [clip], scenes, narration=False,
                                                                    ambient_volume=0, sound_effects=True,
                                                                    effect_assets={'footsteps_grass':sound_id})
                footsteps = [event for event in effect_record['fingerprint']['sound_events'] if event['category']=='footsteps_grass']
                self.assertTrue(footsteps)
                self.assertTrue(all(event['asset_sha256']==sound_id[:64] for event in footsteps))
                self.assertEqual(video_hash(base), video_hash(effect_output))
                self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), source_hash)

    def test_channel_budget_cannot_raise_global_limit(self):
        from types import SimpleNamespace
        import llm_provider
        config = {'mode': 'openrouter', 'remote': {'model': 'test/model'},
                  'limits': {'project': 0.25, 'daily': 1.0, 'benchmark': 1.0}}
        with patch.object(llm_provider, 'load_config', return_value=config), \
                patch.object(llm_provider, 'Ledger'), patch.object(llm_provider, 'OpenRouter') as provider:
            provider.return_value.generate.return_value = ({'ok': True}, SimpleNamespace(cost=0), {}, {})
            for requested, expected in ((0.1, 0.1), (5, 0.25)):
                llm_provider.generate_json('instruction', {}, {}, task='creative_plan', default_model='test/model',
                                           max_tokens=100, project='test-project', project_budget=requested)
                self.assertEqual(provider.return_value.generate.call_args.kwargs['config']['limits']['project'], expected)
            self.assertEqual(config['limits']['project'], 0.25)

    def test_channel_model_selection_is_allowlisted_and_cannot_raise_token_limit(self):
        import llm_provider as llm
        cfg = {'mode':'hybrid', 'local':{'model':'local/model'},
               'remote':{'model':'remote/model', 'reasoning_effort':'high', 'api_key':'private'},
               'tasks':{'creative_plan':{'max_tokens':2000}}}
        catalog = llm.configured_channel_models(cfg)
        self.assertNotIn('private', json.dumps(catalog))
        local = {'llm_provider':'ollama', 'llm_model':'local/model', 'llm_max_tokens':4000}
        selected = llm.select_channel_task(cfg, 'creative_plan', 'fallback', 4000, local)
        self.assertEqual((selected['provider'], selected['model'], selected['max_tokens']), ('ollama','local/model',2000))
        self.assertFalse(selected.get('reasoning_effort'))
        remote = {'llm_provider':'openrouter', 'llm_model':'remote/model', 'llm_reasoning':'high', 'llm_max_tokens':512}
        selected = llm.select_channel_task(cfg, 'creative_plan', 'fallback', 4000, remote)
        self.assertEqual((selected['model'], selected['reasoning_effort'], selected['max_tokens']), ('remote/model','high',512))
        with self.assertRaises(llm.ProviderError):
            llm.select_channel_task({**cfg,'mode':'local'}, 'creative_plan', 'fallback', 4000, remote)
        with self.assertRaises(llm.ProviderError):
            llm.select_channel_task(cfg, 'creative_plan', 'fallback', 4000, {**remote,'llm_model':'unapproved/model'})
        with self.assertRaises(llm.ProviderError):
            llm.select_channel_task(cfg, 'creative_plan', 'fallback', 4000, {**remote,'llm_reasoning':'low'})

    def test_switching_provider_without_explicit_cap_cannot_raise_task_limit(self):
        import llm_provider as llm
        cfg = {'mode':'hybrid', 'local':{'model':'local/model','max_tokens':4096},
               'remote':{'model':'remote/model','max_tokens':512}, 'tasks':{}}
        local = llm.select_channel_task(cfg, 'creative_plan', 'fallback', 4000,
                                        {'llm_provider':'ollama','llm_model':'local/model'})
        self.assertEqual(local['max_tokens'], 512)
        cfg['local']['max_tokens'], cfg['remote']['max_tokens'] = 256, 4096
        remote = llm.select_channel_task(cfg, 'auxiliary', 'fallback', 4000,
                                         {'llm_provider':'openrouter','llm_model':'remote/model'})
        self.assertEqual(remote['max_tokens'], 256)
        lower = llm.select_channel_task(cfg, 'auxiliary', 'fallback', 4000,
                                        {'llm_provider':'openrouter','llm_model':'remote/model','llm_max_tokens':128})
        self.assertEqual(lower['max_tokens'], 128)

    def test_task_models_are_catalogued_without_enabling_remote_in_local_mode(self):
        import llm_provider as llm
        config = {'mode':'hybrid', 'local':{'model':'local/default'},
                  'remote':{'model':'remote/default','reasoning_effort':'medium','api_key':'secret'},
                  'tasks':{'creative_plan':{'model':'remote/planner','reasoning_effort':'high'},
                           'cinematic_prompt':{'model':'remote/planner','reasoning_effort':'low'},
                           'auxiliary':{'model':'local/helper'},
                           'bad':{'provider':'ollama','model':'../invalid model'}}}
        models = llm.configured_channel_models(config)
        self.assertEqual(len([m for m in models if m['model']=='remote/planner']), 1)
        planner = next(m for m in models if m['model']=='remote/planner')
        self.assertEqual(set(planner['reasoning_levels']), {'high','low'})
        self.assertIn({'provider':'ollama','model':'local/helper','reasoning_levels':[]}, models)
        self.assertNotIn('secret', json.dumps(models))
        selected = llm.select_channel_task(config, 'creative_plan', 'fallback', 4000,
                                           {'llm_provider':'openrouter','llm_model':'remote/planner','llm_reasoning':'high'})
        self.assertEqual((selected['model'], selected['reasoning_effort']), ('remote/planner','high'))
        inherited = llm.select_channel_task(config, 'creative_plan', 'fallback', 4000,
                                            {'llm_provider':'openrouter','llm_model':'remote/planner'})
        self.assertEqual(inherited['reasoning_effort'], 'high')
        other_task = llm.select_channel_task(config, 'unrelated', 'fallback', 4000,
                                             {'llm_provider':'openrouter','llm_model':'remote/planner'})
        self.assertIsNone(other_task['reasoning_effort'])
        local_only = {**config,'mode':'local', 'tasks':{'bad_remote':{'provider':'openrouter','model':'remote/hidden'},
                                                        'local':{'model':'local/other'}}}
        self.assertTrue(all(item['provider']=='ollama' for item in llm.configured_channel_models(local_only)))
        with self.assertRaises(llm.ProviderError):
            llm.select_channel_task(local_only, 'creative_plan', 'fallback', 4000,
                                    {'llm_provider':'openrouter','llm_model':'remote/hidden'})

    def test_colombia_planner_preserves_specialized_prompt_and_uses_model_snapshot(self):
        snapshot = {'id':'colombia_antano','name':'Colombia de antaño','strategy':'direct_t2v','revision':4,
                    'llm_provider':'ollama','llm_model':'local/model','llm_reasoning':None,
                    'llm_max_tokens':512,'max_production_budget':0.1,'narrative_tone':'Cercano'}
        plan = {'hook':'a','setting':'Bogotá, 1920s','visual_style':'archival film','continuity':'same woman','closure':'e','uncertainties':[],
                'scenes':[{'id':1,'action':'Una mujer camina','narration_es':'Una mujer camina.'}]}
        prompts = {'scenes':[{'id':1,'prompt_en':'A woman in a long wool skirt and linen blouse carries a basket through a cobblestone street in Bogotá in the 1920s. Whitewashed adobe walls, carved wooden doors and clay roof tiles frame the shot in soft morning light.'}]}
        with tempfile.TemporaryDirectory() as temp, patch('project_manager.PROJECTS_DIR', Path(temp)), \
                patch('colombia_creative.generate_json', side_effect=[plan, prompts]) as generate:
            project = pipeline.produce('Bogotá', name='sample', count=1, duration=5, plan_only=True,
                                       research=False, channel_snapshot=snapshot)
            self.assertEqual(json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['channel_snapshot'], snapshot)
            self.assertEqual(generate.call_count, 2)
            for call in generate.call_args_list:
                self.assertEqual(call.kwargs['channel_llm']['llm_model'], 'local/model')
                self.assertEqual(call.kwargs['channel_llm']['llm_max_tokens'], 512)
                self.assertEqual(call.kwargs['project_budget'], 0.1)
            self.assertIn('Colombian historical', generate.call_args_list[0].args[0])
            self.assertEqual(generate.call_args_list[0].args[1]['channel_preferences']['narrative_tone'], 'Cercano')

    def test_reference_strategy_uses_approved_graph_and_resumes_without_replay(self):
        from contextlib import nullcontext
        snapshot = {'id':'reference_test', 'revision':1, 'name':'Reference', 'strategy':'reference_i2v',
                    'reference_image':'a'*64+'.png', 'input_type':'story'}
        plan = {'hook':'a','setting':'b','visual_style':'c','continuity':'d','closure':'e','uncertainties':[],
                'scenes':[{'id':1,'action':'A bird moves','narration_es':'Un ave se mueve.'}]}
        prompts = {'scenes':[{'id':1,'prompt_en':'A bird moves its wings.'}]}
        graph_record = {}
        def fixture(project, stage, instruction, data, schema):
            if stage == 'cinematic_prompt':
                self.assertIn('reference image', instruction)
                return prompts
            return plan
        def submit(graph):
            graph_record.update(graph)
            return 'fixture-job'
        def download(video, path):
            path.write_bytes(b'synthetic clip')
        expected_duration = pipeline.frame_count_for_duration(5) / 24
        probe = {'duration':expected_duration,'width':480,'height':864,'has_audio':False}
        with tempfile.TemporaryDirectory() as temp, patch('project_manager.PROJECTS_DIR', Path(temp)), \
                patch('colombia_creative.call', side_effect=fixture):
            project = pipeline.produce('A bird', name='sample', count=1, duration=5, plan_only=True, research=False, channel_snapshot=snapshot)
            self.assertEqual(json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['pipeline'], pipeline.REFERENCE_PIPELINE)
            with patch.object(pipeline,'gpu_lock',side_effect=nullcontext), patch.object(pipeline,'before_comfy'), \
                    patch('backend.channel_assets.reference_path', return_value=Path(temp)/'reference.png'), \
                    patch('workflow_selector.upload_reference_image', return_value='reference.png') as upload, \
                    patch.object(pipeline,'submit_workflow',side_effect=submit) as submit_call, \
                    patch.object(pipeline,'wait_for_completion',side_effect=lambda _: {'prompt':[None,None,graph_record]}), \
                    patch.object(pipeline,'get_video_result',return_value={'filename':'video.mp4'}), \
                    patch.object(pipeline,'_download_video',side_effect=download), patch.object(pipeline,'probe_video',return_value=probe), \
                    patch.object(pipeline,'_decode_video',return_value={'ffmpeg_decode':'passed'}):
                pipeline.generate_topic_project(project)
                pipeline.generate_topic_project(project)
                submit_call.assert_called_once()
                self.assertFalse(upload.call_args.kwargs['overwrite'])
            self.assertEqual(graph_record['105:104']['inputs']['first_frame'], ['114',0])
            self.assertEqual(graph_record['105:104']['inputs']['prompt'], 'A bird moves its wings.')
            self.assertNotIn('Timo', graph_record['105:104']['inputs']['prompt'])
            state = json.loads((project/'proyecto.json').read_text(encoding='utf-8'))['scenes'][0]
            tampered = json.loads(json.dumps(graph_record)); tampered['114']['inputs']['image'] = 'different.png'
            with self.assertRaisesRegex(ValueError, 'differs from submitted'):
                pipeline.verify_executed_graph({'prompt':[None,None,tampered]}, state)
            from workflow_selector import build_reference_i2v
            no_lora = build_reference_i2v({'id':1,'duration_seconds':5,'t2v_prompt_en':'A bird moves.'}, 'sample', 'reference.png', seed=5, lora='none', generation_format='square')
            self.assertEqual(no_lora['115']['inputs']['aspect_ratio'], '1:1 (Square)')
            self.assertFalse(any('lora' in node['class_type'].lower() for node in no_lora.values()))
            self.assertEqual(no_lora['105:9']['inputs']['model'], ['105:6',0])
            for graph in (graph_record, no_lora):
                for node in graph.values():
                    for value in node.get('inputs', {}).values():
                        if isinstance(value, list) and len(value)==2 and isinstance(value[0], str) and isinstance(value[1], int):
                            self.assertIn(value[0], graph, 'Dangling workflow link')
            with self.assertRaises(ValueError):
                build_reference_i2v({'id':1,'duration_seconds':5,'t2v_prompt_en':'A bird moves.'}, 'sample', 'reference.png', lora='unknown')
