import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

from backend import persistence, publishing, youtube_upload_state as state
from backend.publishing_adapters import UploadProgress
from backend.main import app


class YouTubeUploadStateTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.original=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize()
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','example','project','youtube','UC1','a'*64,'final/video.mp4',1,
                  'awaiting_authorization','2026','2026',json.dumps({'title':'Tema','description':'Texto','hashtags':[]}),1))
        self.meta={'title':'Tema','description':'Texto','tags':[],'category_id':'22','privacy':'private',
                   'made_for_kids':True,'contains_synthetic_media':True}
        self.url='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=secret'
        self.protect=patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode())
        self.unprotect=patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1])
        self.protect.start();self.unprotect.start()

    def tearDown(self):
        self.protect.stop();self.unprotect.stop();persistence.DATABASE=self.original;self.temp.cleanup()

    def reserve(self): return state.reserve('p','UC1','a'*64,1,self.meta,1000)['id']

    def test_single_reservation_and_encrypted_session(self):
        ident=self.reserve()
        with self.assertRaises(state.AttemptConflict): self.reserve()
        state.begin_session(ident);state.save_session(ident,self.url)
        self.assertEqual(state.private_session(ident),self.url)
        self.assertNotIn('secret',str(state.get(ident)))
        response=TestClient(app).get('/api/publishing/publications/p/youtube-attempt')
        self.assertEqual(response.json()['attempt']['id'],ident)
        self.assertNotIn('secret',response.text)
        with persistence.connect() as db:
            cipher=bytes(db.execute('SELECT session_cipher FROM youtube_upload_attempts WHERE id=?',(ident,)).fetchone()[0])
        self.assertNotIn(self.url.encode(),cipher)

    def test_interrupted_chunk_requires_reconciliation_before_resume(self):
        ident=self.reserve();state.begin_session(ident);state.save_session(ident,self.url);state.begin_chunk(ident)
        state.recover()
        self.assertEqual(state.get(ident)['state'],'outcome_unknown')
        with self.assertRaises(state.AttemptConflict): state.begin_chunk(ident)
        state.begin_reconciliation(ident);state.record_progress(ident,UploadProgress('incomplete',next_offset=300),'reconciling')
        self.assertEqual(state.get(ident)['offset'],300)
        state.begin_chunk(ident);state.record_progress(ident,UploadProgress('processing',remote_id='video123'),'sending')
        self.assertEqual(state.get(ident)['state'],'processing')
        self.assertEqual([event['to_state'] for event in state.history(ident)],
            ['reserved','starting','session_ready','sending','outcome_unknown','reconciling','session_ready','sending','processing'])
        with persistence.connect() as db: self.assertEqual(db.execute('SELECT state FROM publications WHERE id=?',('p',)).fetchone()[0],'processing')

    def test_lost_session_is_not_replayed_or_assumed_absent(self):
        ident=self.reserve();state.begin_session(ident);state.recover()
        self.assertEqual(state.get(ident)['state'],'outcome_unknown')
        with self.assertRaises(state.AttemptConflict): state.begin_session(ident)
        with self.assertRaises(state.AttemptConflict): state.begin_reconciliation(ident)

    def test_changed_metadata_and_offset_regression_are_rejected(self):
        ident=self.reserve()
        with persistence.connect() as db: db.execute('UPDATE publications SET metadata_revision=2 WHERE id=?',('p',))
        with self.assertRaises(state.AttemptConflict): state.begin_session(ident)
        with persistence.connect() as db: db.execute('UPDATE publications SET metadata_revision=1 WHERE id=?',('p',))
        state.begin_session(ident);state.save_session(ident,self.url);state.begin_chunk(ident)
        state.record_progress(ident,UploadProgress('incomplete',next_offset=300),'sending');state.begin_chunk(ident)
        with self.assertRaises(state.AttemptConflict): state.record_progress(ident,UploadProgress('incomplete',next_offset=200),'sending')
        state.recover();self.assertEqual(state.get(ident)['state'],'outcome_unknown')
