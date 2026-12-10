import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import persistence
from backend.main import app


class ChannelRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = patch.object(persistence, 'DATABASE', Path(self.temp.name) / 'jobs.sqlite3')
        self.database.start()
        persistence.initialize()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.database.stop()
        self.temp.cleanup()

    def test_lifecycle_and_revision_conflict(self):
        self.assertEqual({c['id'] for c in self.client.get('/api/channels').json()}, {'timo', 'colombia_antano'})
        payload = {'id': 'misterios', 'name': 'Misterios', 'strategy': 'direct_t2v'}
        created = self.client.post('/api/channels', json=payload)
        self.assertEqual(created.status_code, 201)
        self.assertTrue(created.json()['production_available'])
        updated = self.client.put('/api/channels/misterios', json={'name': 'Universo', 'revision': 1})
        self.assertEqual(updated.json()['revision'], 2)
        self.assertEqual(self.client.put('/api/channels/misterios', json={'name': 'Viejo', 'revision': 1}).status_code, 409)
        self.assertEqual(self.client.post('/api/channels/misterios/archive', json={'revision': 2}).json()['archived'], True)
        self.assertEqual(self.client.post('/api/channels/misterios/restore', json={'revision': 3}).json()['revision'], 4)
        duplicate = self.client.post('/api/channels/misterios/duplicate', json={'id': 'misterios_copia', 'name': 'Copia'})
        self.assertEqual(duplicate.status_code, 201)
        self.assertEqual(self.client.post('/api/channels', json=payload).status_code, 409)
        with persistence.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM channel_revisions WHERE channel_id=?', ('misterios',)).fetchone()[0], 4)
        history = self.client.get('/api/channels/misterios/revisions').json()
        self.assertEqual([row['revision'] for row in history], [4,3,2,1])
        self.assertTrue(self.client.get('/api/channels/misterios/revisions/3').json()['configuration']['archived'])

    def test_validate_create_and_update_do_not_write_revisions(self):
        from backend.schemas import ChannelDraft
        existing = self.client.get('/api/channels/timo').json()
        draft = {key:existing[key] for key in ChannelDraft.model_fields}
        response = self.client.post('/api/channels/timo/validate', json={**draft,'revision':1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'valid':True})
        self.assertEqual(self.client.get('/api/channels/timo').json()['revision'], 1)
        self.assertEqual(len(self.client.get('/api/channels/timo/revisions').json()), 1)
        invalid = self.client.post('/api/channels/timo/validate', json={**draft,'revision':1,'research_strategy':'colombia_historical'})
        self.assertEqual(invalid.status_code, 422)
        self.assertIsInstance(invalid.json()['detail'], list)
        self.assertEqual(self.client.post('/api/channels/timo/validate', json={**draft,'revision':2}).status_code, 409)
        self.assertEqual(self.client.post('/api/channels/validate', json={'id':'timo','name':'Duplicado'}).status_code, 409)
        self.assertEqual(self.client.get('/api/channels/timo').json()['revision'], 1)

    def test_export_profiles_are_validated_and_versioned(self):
        created = self.client.post('/api/channels', json={'id':'formatos', 'name':'Formatos', 'export_profile':'square_720'})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['export_profile'], 'square_720')
        changed = self.client.put('/api/channels/formatos', json={'name':'Formatos', 'revision':1, 'export_profile':'horizontal_720'})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.client.get('/api/channels/formatos').json()['export_profile'], 'horizontal_720')
        self.assertEqual(self.client.get('/api/channels/formatos/revisions/1').json()['configuration']['export_profile'], 'square_720')
        self.assertEqual(self.client.put('/api/channels/formatos', json={'name':'Formatos', 'revision':2, 'export_profile':'unapproved'}).status_code, 422)

    def test_narration_language_and_voice_are_checked(self):
        data = {'id':'languages','name':'Idiomas','language':'es','narration_language':'en-US','audio_voice':'en-US-JennyNeural'}
        result = self.client.post('/api/channels', json=data)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()['narration_language'], 'en-US')
        mismatch = self.client.post('/api/channels', json={**data,'id':'mismatch','audio_voice':'es-MX-JorgeNeural'})
        self.assertEqual(mismatch.status_code, 422)
        self.assertIn('Narration voice', mismatch.text)

    def test_migration_backs_up_existing_job_history_once(self):
        import sqlite3
        from contextlib import closing
        from backend import jobs
        existing = jobs.create('audio', 'timo', 'sample')
        self.client.get('/api/channels')
        self.client.get('/api/channels')
        backups = list(Path(self.temp.name).glob('jobs.sqlite3.pre_channels_*.sqlite3'))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as db:
            self.assertEqual(db.execute('SELECT id FROM jobs').fetchone()[0], existing['id'])
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='channels'").fetchone())

    def test_legacy_migration_preserves_environment_audio_defaults_and_timo_policy(self):
        import os
        with patch.dict(os.environ, {'COLOMBIA_TTS_VOICE':'es-CO-SalomeNeural', 'COLOMBIA_AMBIENT_VOLUME':'0.3', 'COLOMBIA_DUCKING':'0'}):
            items = {item['id']:item for item in self.client.get('/api/channels').json()}
        self.assertEqual(items['colombia_antano']['audio_voice'], 'es-CO-SalomeNeural')
        self.assertFalse(items['colombia_antano']['original_audio_enabled'])
        self.assertEqual(items['colombia_antano']['audio_ambient_volume'], 0)
        self.assertEqual(items['colombia_antano']['ambience_category'], 'auto')
        self.assertTrue(items['colombia_antano']['sound_effects'])
        self.assertFalse(items['colombia_antano']['audio_ducking'])
        self.assertTrue(items['colombia_antano']['watermark_enabled'])
        self.assertEqual(items['colombia_antano']['research_strategy'], 'colombia_historical')
        self.assertEqual(items['timo']['research_strategy'], 'none')
        self.assertTrue(items['colombia_antano']['watermark'])
        duplicate = self.client.post('/api/channels/colombia_antano/duplicate', json={'id':'colombia_copy','name':'Copia'})
        self.assertEqual(duplicate.status_code, 201)
        self.assertEqual(duplicate.json()['watermark'], items['colombia_antano']['watermark'])
        self.assertFalse(items['timo']['narration_enabled'])
        self.assertFalse(items['timo']['original_audio_enabled'])
        self.assertFalse(items['timo']['subtitles'])
        response = self.client.put('/api/channels/timo', json={'name':'Timo','revision':1,'strategy':'reference_i2v',
                                  'input_type':'story','narration_enabled':True,'original_audio_enabled':False,'subtitles':False})
        self.assertEqual(response.status_code, 422)
        response = self.client.put('/api/channels/timo', json={'name':'Timo','revision':1,'strategy':'reference_i2v',
                                  'input_type':'story','narration_enabled':False,'original_audio_enabled':False,
                                  'subtitles':False,'research_strategy':'colombia_historical'})
        self.assertEqual(response.status_code, 422)

    def test_old_revision_defaults_preserve_legacy_profiles_without_rewrite(self):
        import os
        from backend.channel_registry import normalized_config
        old_timo = {'name':'Timo', 'strategy':'reference_i2v', 'input_type':'story'}
        timo = normalized_config('timo', old_timo)
        self.assertFalse(timo['narration_enabled']); self.assertFalse(timo['subtitles'])
        self.assertEqual(timo['default_scene_duration'], 10)
        self.assertNotIn('narration_enabled', old_timo)
        with patch.dict(os.environ, {'COLOMBIA_TTS_VOICE':'es-CO-SalomeNeural'}):
            colombia = normalized_config('colombia_antano', {'name':'Colombia'})
        self.assertEqual(colombia['audio_voice'], 'es-CO-SalomeNeural')
        self.assertFalse(colombia['original_audio_enabled'])
        self.assertEqual(colombia['audio_ambient_volume'], 0)
        self.assertEqual(colombia['ambience_category'], 'auto')
        self.assertTrue(colombia['sound_effects'])
        self.assertTrue(colombia['watermark_enabled'])

    def test_legacy_cli_defaults_follow_real_revision_history(self):
        import fabrica
        from backend import channel_registry
        from backend.schemas import ChannelDraft
        current = self.client.get('/api/channels/timo').json()
        self.assertEqual(fabrica.legacy_cli_defaults(current), (2,10))
        draft = {key:current[key] for key in ChannelDraft.model_fields}
        updated = self.client.put('/api/channels/timo', json={**draft,'revision':1,'default_scene_count':4})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(fabrica.legacy_cli_defaults(channel_registry.get('timo')), (4,10))
        restored = self.client.put('/api/channels/timo', json={**draft,'revision':2})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(fabrica.legacy_cli_defaults(channel_registry.get('timo')), (3,10))

    def test_concurrent_updates_and_validation(self):
        self.client.post('/api/channels', json={'id': 'test', 'name': 'Test'})
        def change(name):
            return self.client.put('/api/channels/test', json={'name': name, 'revision': 1}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(change, ['Uno', 'Dos'])), [200, 409])
        self.assertEqual(self.client.post('/api/channels', json={'id': '../escape', 'name': 'X'}).status_code, 422)
        response = self.client.post('/api/channels', json={'id': 'safe', 'name': 'X', 'api_key': 'secret'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('secret', response.text)

    def test_job_snapshot_isolated_from_later_channel_edit(self):
        import json
        from backend import jobs
        self.client.post('/api/channels', json={'id': 'misterios', 'name': 'Misterios', 'editorial_instructions': 'Primera versión'})
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            response = self.client.post('/api/jobs/new-video', json={'channel': 'misterios', 'project': 'ensayo', 'text': 'Un misterio', 'scenes': 1, 'duration': 5})
        self.assertEqual(response.status_code, 202)
        saved = json.loads(jobs.get(response.json()['id'])['parameters'])['channel_snapshot']
        self.assertEqual(saved['revision'], 1)
        self.client.put('/api/channels/misterios', json={'name': 'Misterios', 'editorial_instructions': 'Segunda versión', 'revision': 1})
        self.assertEqual(json.loads(jobs.get(response.json()['id'])['parameters'])['channel_snapshot'], saved)
        self.assertEqual(saved['editorial_instructions'], 'Primera versión')
        self.client.post('/api/channels/misterios/archive', json={'revision': 2})
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            self.assertEqual(self.client.post('/api/jobs/new-video', json={'channel': 'misterios', 'project': 'otro', 'text': 'Tema', 'scenes': 1, 'duration': 5}).status_code, 409)

    def test_enqueue_checks_strategy_duration_against_captured_channel(self):
        from copy import deepcopy
        from production_strategies import STRATEGIES
        self.client.post('/api/channels', json={'id':'limits','name':'Límites'})
        restricted = deepcopy(STRATEGIES['direct_t2v'])
        restricted['duration_seconds'] = {'min':3,'max':8}
        with patch.dict(STRATEGIES, {'direct_t2v':restricted}), patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            invalid = self.client.post('/api/jobs/new-video', json={'channel':'limits','project':'invalid','text':'Tema','scenes':1,'duration':9})
            self.assertEqual(invalid.status_code, 409)
            valid = self.client.post('/api/jobs/new-video', json={'channel':'limits','project':'valid','text':'Tema','scenes':1,'duration':8})
            self.assertEqual(valid.status_code, 202)

    def test_disabled_strategy_blocks_new_jobs_but_preserves_queued_snapshot(self):
        import json
        from copy import deepcopy
        from backend import jobs, worker
        from production_strategies import STRATEGIES
        self.client.post('/api/channels', json={'id':'cosmos','name':'Cosmos'})
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            first = self.client.post('/api/jobs/new-video', json={'channel':'cosmos','project':'first','text':'Tema','scenes':1,'duration':5})
            self.assertEqual(first.status_code, 202)
            before = json.loads(jobs.get(first.json()['id'])['parameters'])['channel_snapshot']
            disabled = deepcopy(STRATEGIES['direct_t2v']); disabled['available_for_new_channels'] = False
            with patch.dict(STRATEGIES, {'direct_t2v':disabled}):
                self.assertFalse(self.client.get('/api/channels/cosmos').json()['production_available'])
                rejected = self.client.post('/api/jobs/new-video', json={'channel':'cosmos','project':'second','text':'Tema','scenes':1,'duration':5})
                self.assertEqual(rejected.status_code, 409)
                self.assertEqual(json.loads(jobs.get(first.json()['id'])['parameters'])['channel_snapshot'], before)
                jobs.update(first.json()['id'], 'running')
                with patch('historical_topic_pipeline.produce') as produce, patch.object(worker, 'finish_colombia'):
                    worker.main(first.json()['id'])
                self.assertEqual(produce.call_args.kwargs['channel_snapshot'], before)
        self.assertTrue(self.client.get('/api/channels/cosmos').json()['production_available'])

    def test_channel_configuration_checks_advertised_capabilities(self):
        from copy import deepcopy
        from production_strategies import STRATEGIES
        restricted = deepcopy(STRATEGIES['direct_t2v'])
        restricted.update(input_types=['story'], duration_seconds={'min':3,'max':8})
        with patch.dict(STRATEGIES, {'direct_t2v':restricted}):
            base = {'id':'rules','name':'Rules','strategy':'direct_t2v'}
            self.assertEqual(self.client.post('/api/channels/validate', json=base).status_code, 422)
            self.assertEqual(self.client.post('/api/channels/validate', json={**base,'input_type':'story','default_scene_duration':9}).status_code, 422)
            self.assertEqual(self.client.post('/api/channels/validate', json={**base,'input_type':'story','default_scene_duration':8}).status_code, 200)
            restricted['available_for_new_channels'] = False
            self.assertEqual(self.client.post('/api/channels', json={**base,'input_type':'story','default_scene_duration':8}).status_code, 422)

    def test_strategy_resolutions_describe_generation_not_assembly(self):
        import json
        from workflow_selector import I2V_WORKFLOW
        from historical_t2v_workflow import build_t2v
        graph = json.loads(I2V_WORKFLOW.read_text(encoding='utf-8-sig'))
        self.assertEqual(graph['115']['inputs'], {'aspect_ratio':'9:16 (Portrait Widescreen)', 'megapixels':0.4, 'multiple':32})
        self.assertEqual(graph['105:104']['inputs']['width'], ['115',0])
        self.assertEqual(graph['105:104']['inputs']['height'], ['115',1])
        t2v = build_t2v({'id':1,'duration_seconds':5,'t2v_prompt_en':'A scene'}, 'test', seed=1)
        self.assertEqual(t2v['115']['inputs'], graph['115']['inputs'])
        self.assertEqual(t2v['140:131']['inputs']['width'], ['115',0])
        self.assertEqual(t2v['140:131']['inputs']['height'], ['115',1])
        capabilities = {item['id']:item for item in self.client.get('/api/production-strategies').json()}
        self.assertEqual(capabilities['direct_t2v']['resolution'], '480x864')
        self.assertEqual(capabilities['reference_i2v']['resolution'], '480x864')

    def test_format_capability_change_blocks_new_jobs_not_queued_snapshots(self):
        import json
        from copy import deepcopy
        from backend import jobs, worker
        from production_strategies import STRATEGIES
        self.assertEqual(self.client.post('/api/channels', json={'id':'formats','name':'Formats','generation_format':'square'}).status_code, 201)
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            first = self.client.post('/api/jobs/new-video', json={'channel':'formats','project':'first','text':'Tema','scenes':1,'duration':5})
            self.assertEqual(first.status_code, 202)
            snapshot = json.loads(jobs.get(first.json()['id'])['parameters'])['channel_snapshot']
            restricted = deepcopy(STRATEGIES['direct_t2v']); restricted['generation_format_ids'] = ['vertical']
            with patch.dict(STRATEGIES, {'direct_t2v':restricted}):
                formats = self.client.get('/api/production-strategies').json()[0]['generation_formats']
                self.assertEqual([item['id'] for item in formats], ['vertical'])
                self.assertFalse(self.client.get('/api/channels/formats').json()['production_available'])
                invalid = self.client.post('/api/channels/validate', json={'id':'other','name':'Other','generation_format':'square'})
                self.assertEqual(invalid.status_code, 422)
                self.assertEqual(invalid.json()['detail'][0]['loc'][-1], 'generation_format')
                rejected = self.client.post('/api/jobs/new-video', json={'channel':'formats','project':'second','text':'Tema','scenes':1,'duration':5})
                self.assertEqual(rejected.status_code, 409)
                jobs.update(first.json()['id'], 'running')
                with patch('historical_topic_pipeline.produce') as produce, patch.object(worker, 'finish_colombia'):
                    worker.main(first.json()['id'])
                self.assertEqual(produce.call_args.kwargs['channel_snapshot'], snapshot)

    def test_resume_does_not_validate_the_channels_new_strategy(self):
        import json
        from backend import jobs
        root = Path(self.temp.name)
        project = root/'cosmos'/'existing'; project.mkdir(parents=True)
        original = {'id':'cosmos','name':'Cosmos','revision':1,'strategy':'direct_t2v'}
        (project/'proyecto.json').write_text(json.dumps({'channel':'cosmos','channel_snapshot':original}), encoding='utf-8')
        self.client.post('/api/channels', json={'id':'cosmos','name':'Cosmos'})
        changed = self.client.put('/api/channels/cosmos', json={'name':'Cosmos','revision':1,'strategy':'reference_i2v'})
        self.assertFalse(changed.json()['production_available'])
        with patch('backend.adapters.projects.PROJECTS', root):
            queued = self.client.post('/api/jobs/video', json={'channel':'cosmos','project':'existing'})
        self.assertEqual(queued.status_code, 202)
        params = json.loads(jobs.get(queued.json()['id'])['parameters'])
        self.assertEqual(params['project_channel_snapshot'], original)
        self.assertEqual(params['channel_snapshot']['strategy'], 'reference_i2v')
        self.assertEqual(params['channel_snapshot']['revision'], 2)

    def test_new_i2v_without_reference_cannot_be_queued(self):
        response = self.client.post('/api/channels', json={'id': 'other', 'name': 'Other', 'strategy': 'reference_i2v'})
        self.assertFalse(response.json()['production_available'])
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            result = self.client.post('/api/jobs/new-video', json={'channel': 'other', 'project': 'ensayo', 'text': 'Tema', 'scenes': 1, 'duration': 5})
        self.assertEqual(result.status_code, 409)

    def test_i2v_reference_is_content_addressed_and_snapshotted(self):
        import io, json
        from PIL import Image
        from backend import channel_assets, jobs
        root = Path(self.temp.name)
        contents = io.BytesIO(); Image.new('RGB', (8, 8), color='blue').save(contents, format='PNG')
        with patch.object(channel_assets, 'ROOT', root), patch.object(channel_assets, 'REFERENCE_ROOT', root / 'references'):
            asset = self.client.post('/api/channel-assets/references', content=contents.getvalue(), headers={'Content-Type': 'image/png'})
            self.assertEqual(asset.status_code, 201)
            ident = asset.json()['id']
            self.assertEqual(self.client.get('/api/channel-assets/references/' + ident).content, contents.getvalue())
            channel = self.client.post('/api/channels', json={'id':'animated', 'name':'Animado', 'strategy':'reference_i2v', 'reference_image':ident})
            self.assertTrue(channel.json()['production_available'])
            with patch('backend.routes.api.PROJECTS', root):
                result = self.client.post('/api/jobs/new-video', json={'channel':'animated', 'project':'test', 'text':'A story', 'scenes':1, 'duration':5})
            self.assertEqual(result.status_code, 202)
            snapshot = json.loads(jobs.get(result.json()['id'])['parameters'])['channel_snapshot']
            self.assertEqual(snapshot['reference_image'], ident)

    def test_worker_uses_queued_snapshot_not_edited_registry(self):
        from backend import jobs, worker
        self.client.post('/api/channels', json={'id': 'cosmos', 'name': 'Cosmos', 'editorial_instructions': 'Original', 'generation_format':'square'})
        with patch('backend.routes.api.PROJECTS', Path(self.temp.name)):
            response = self.client.post('/api/jobs/new-video', json={'channel': 'cosmos', 'project': 'ensayo', 'text': 'Tema', 'scenes': 1, 'duration': 5})
        job = response.json()
        self.client.put('/api/channels/cosmos', json={'name': 'Cosmos', 'editorial_instructions': 'Cambiado', 'generation_format':'horizontal', 'revision': 1})
        jobs.update(job['id'], 'running')
        with patch('historical_topic_pipeline.produce') as produce, patch.object(worker, 'finish_colombia'):
            worker.main(job['id'])
        self.assertEqual(produce.call_args.kwargs['channel_snapshot']['editorial_instructions'], 'Original')
        self.assertEqual(produce.call_args.kwargs['channel_snapshot']['generation_format'], 'square')
        self.assertEqual(self.client.get('/api/channels/cosmos').json()['generation_format'], 'horizontal')
        self.assertEqual(produce.call_args.kwargs['channel_snapshot']['revision'], 1)

    def test_audio_and_export_use_submission_snapshot_for_existing_project(self):
        import json
        from backend import jobs, worker
        root = Path(self.temp.name)
        project = root / 'cosmos' / 'existing'; project.mkdir(parents=True)
        original = {'id':'cosmos', 'revision':1, 'strategy':'direct_t2v'}
        (project/'proyecto.json').write_text(json.dumps({'channel':'cosmos', 'channel_snapshot':original}), encoding='utf-8')
        (project/'source.mp4').write_bytes(b'fixture')
        self.client.post('/api/channels', json={'id':'cosmos','name':'Cosmos','audio_voice':'es-MX-FirstNeural','subtitle_font_size':12})
        with patch('backend.adapters.projects.PROJECTS', root):
            audio_job = self.client.post('/api/jobs/audio', json={'channel':'cosmos','project':'existing'}).json()
            self.client.put('/api/channels/cosmos', json={'name':'Cosmos','revision':1,'audio_voice':'es-MX-SecondNeural','subtitle_font_size':14})
            jobs.update(audio_job['id'], 'running')
            with patch('historical_topic_pipeline.deliver_topic_project') as deliver:
                worker.main(audio_job['id'])
            self.assertEqual(deliver.call_args.kwargs['audio_settings']['voice'], 'es-MX-FirstNeural')
            self.assertEqual(json.loads(jobs.get(audio_job['id'])['parameters'])['project_channel_snapshot'], original)
            jobs.update(audio_job['id'], 'completed')
            export_job = self.client.post('/api/jobs/postproduction', json={'channel':'cosmos','project':'existing','source':'source.mp4'}).json()
            self.client.put('/api/channels/cosmos', json={'name':'Cosmos','revision':2,'subtitle_font_size':18})
            jobs.update(export_job['id'], 'running')
            with patch('postproduction.export') as export:
                worker.main(export_job['id'])
            self.assertEqual(export.call_args.args[3]['subtitle_font_size'], 14)

    def test_archived_channel_rejects_all_new_production_jobs(self):
        import json
        root = Path(self.temp.name); project = root / 'archived' / 'existing'; project.mkdir(parents=True)
        (project/'proyecto.json').write_text(json.dumps({'channel':'archived'}), encoding='utf-8')
        (project/'source.mp4').write_bytes(b'fixture')
        self.client.post('/api/channels', json={'id':'archived','name':'Archivado'})
        self.client.post('/api/channels/archived/archive', json={'revision':1})
        with patch('backend.adapters.projects.PROJECTS', root), patch('backend.routes.api.PROJECTS', root):
            for kind in ('video','audio','recovery','postproduction'):
                body = {'channel':'archived','project':'existing'}
                if kind == 'postproduction': body['source'] = 'source.mp4'
                self.assertEqual(self.client.post('/api/jobs/'+kind, json=body).status_code, 409, kind)

    def test_timo_audio_delivery_snapshot_cannot_enable_voices_or_music(self):
        import json
        from backend import jobs, worker
        from backend.schemas import ChannelDraft
        root = Path(self.temp.name); project = root / 'timo' / 'existing'; project.mkdir(parents=True)
        (project/'proyecto.json').write_text(json.dumps({'channel':'timo'}), encoding='utf-8')
        original = self.client.get('/api/channels/timo').json()
        draft = {key:original[key] for key in ChannelDraft.model_fields}
        draft.update(revision=1, timo_effects_enabled=False, timo_ambience_volume=0.2)
        self.assertEqual(self.client.put('/api/channels/timo', json=draft).status_code, 200)
        with patch('backend.adapters.projects.PROJECTS', root):
            job = self.client.post('/api/jobs/audio', json={'channel':'timo','project':'existing'}).json()
            jobs.update(job['id'], 'running')
            with patch('audio_production.deliver_timo_audio') as deliver:
                worker.main(job['id'])
            options = deliver.call_args.args[1]
            self.assertFalse(options['effects']); self.assertEqual(options['ambience_volume'], 0.2)
            self.assertFalse(any(options[key] for key in ('narration','dialogue','human_voices','music','original_audio')))

    def test_cover_upload_is_bounded_verified_and_content_addressed(self):
        import io
        from PIL import Image
        from backend import channel_assets
        root = Path(self.temp.name)
        contents = io.BytesIO()
        Image.new('RGB', (8, 8), color='green').save(contents, format='PNG')
        with patch.object(channel_assets, 'ROOT', root), patch.object(channel_assets, 'ASSET_ROOT', root / 'covers'):
            response = self.client.post('/api/channel-assets/covers', content=contents.getvalue(), headers={'Content-Type': 'image/png'})
            self.assertEqual(response.status_code, 201)
            name = response.json()['id']
            self.assertEqual(self.client.get('/api/channel-assets/covers/' + name).content, contents.getvalue())
            self.assertEqual(self.client.post('/api/channel-assets/covers', content=b'not an image', headers={'Content-Type': 'image/png'}).status_code, 422)
            self.assertEqual(self.client.post('/api/channel-assets/covers', content=contents.getvalue(), headers={'Content-Type': 'image/svg+xml'}).status_code, 415)
            self.assertEqual(self.client.post('/api/channels', json={'id': 'with_cover', 'name': 'Portada', 'cover': name}).status_code, 201)
            self.assertEqual(self.client.post('/api/channels', json={'id': 'wrong', 'name': 'X', 'cover': '../secret.png'}).status_code, 422)
            self.assertEqual(self.client.post('/api/channels', json={'id': 'bad_audio', 'name': 'X', 'narration_enabled': False, 'subtitles': True}).status_code, 422)

    def test_asset_library_pages_only_verified_files_in_approved_directory(self):
        import io
        from PIL import Image
        from backend import channel_assets
        root = Path(self.temp.name)
        with patch.object(channel_assets, 'ROOT', root), patch.object(channel_assets, 'ASSET_ROOT', root/'covers'):
            names = []
            for color in ('red','green','blue'):
                data = io.BytesIO(); Image.new('RGB', (8,8), color=color).save(data, format='PNG')
                names.append(channel_assets.save_image(data.getvalue(), 'covers'))
            (root/'covers'/('0'*64+'.png')).write_bytes(b'corrupted')
            first = self.client.get('/api/channel-assets/covers?limit=2').json()
            self.assertEqual(len(first['items']), 2)
            self.assertTrue(first['next_cursor'])
            second = self.client.get('/api/channel-assets/covers', params={'limit':2,'after':first['next_cursor']}).json()
            self.assertEqual(set(first['items']+second['items']), set(names))
            self.assertIsNone(second['next_cursor'])
            self.assertEqual(self.client.get('/api/channel-assets/covers', params={'after':'../private'}).status_code, 422)
            self.assertEqual(self.client.get('/api/channel-assets/other').status_code, 404)

    def test_configured_llm_choices_are_validated_without_secrets(self):
        cfg = {'mode':'hybrid', 'local':{'model':'local/model'},
               'remote':{'model':'remote/model', 'reasoning_effort':'high', 'api_key':'secret-key'},
               'tasks':{'creative_plan':{'model':'remote/planner','reasoning_effort':'medium'}}}
        with patch('llm_provider.load_config', return_value=cfg):
            catalog = self.client.get('/api/llm-options')
            self.assertEqual(catalog.status_code, 200)
            self.assertNotIn('secret-key', catalog.text)
            self.assertIn({'provider':'openrouter','model':'remote/planner','reasoning_levels':['medium']}, catalog.json()['models'])
            data = {'id':'model_test','name':'Prueba','llm_provider':'openrouter',
                    'llm_model':'remote/model','llm_reasoning':'high','llm_max_tokens':512}
            self.assertEqual(self.client.post('/api/channels/validate', json=data).status_code, 200)
            self.assertEqual(self.client.post('/api/channels/validate', json={**data,'llm_model':'remote/planner','llm_reasoning':'medium'}).status_code, 200)
            self.assertEqual(self.client.post('/api/channels', json={**data, 'llm_model':'unapproved/model'}).status_code, 422)
            created = self.client.post('/api/channels', json=data)
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.json()['llm_model'], 'remote/model')

    def test_custom_sound_is_probed_and_scoped_to_approved_directory(self):
        import io, wave
        from backend import channel_assets
        root = Path(self.temp.name); contents = io.BytesIO()
        with wave.open(contents, 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x00' * 16000)
        with patch.object(channel_assets, 'ROOT', root), patch.object(channel_assets, 'SOUND_ROOT', root / 'sounds'):
            uploaded = self.client.post('/api/channel-assets/sounds', content=contents.getvalue(), headers={'Content-Type':'audio/wav'})
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            name = uploaded.json()['id']
            self.assertEqual(self.client.get('/api/channel-assets/sounds/'+name).content, contents.getvalue())
            self.assertEqual(self.client.get('/api/channel-assets/sounds').json()['items'], [name])
            self.assertEqual(self.client.post('/api/channel-assets/sounds', content=b'RIFFbad', headers={'Content-Type':'audio/wav'}).status_code, 422)
            self.assertEqual(self.client.post('/api/channels', json={'id':'audio_test','name':'Audio','ambience_category':'custom'}).status_code, 422)
            self.assertEqual(self.client.post('/api/channels', json={'id':'audio_test','name':'Audio','ambience_category':'custom','ambience_asset':name}).status_code, 201)
            saved = self.client.post('/api/channels', json={'id':'effect_test','name':'Efectos','sound_effects':True,'effect_assets':{'jump':name}})
            self.assertEqual(saved.status_code, 201)
            self.assertEqual(self.client.get('/api/channels/effect_test').json()['effect_assets']['jump'], name)
            self.assertEqual(self.client.post('/api/channels', json={'id':'effect_bad','name':'Efectos','effect_assets':{'jump':'../secret.wav'}}).status_code, 422)
            self.assertEqual(self.client.post('/api/channels', json={'id':'effect_bad','name':'Efectos','effect_assets':{'invalid':name}}).status_code, 422)
