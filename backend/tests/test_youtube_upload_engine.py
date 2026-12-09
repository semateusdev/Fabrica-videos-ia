import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from backend import persistence, publishing, youtube_upload_engine as engine, youtube_upload_state as state
from backend.publishing_adapters import OutcomeUnknown, PublishingError, UploadProgress


class YouTubeUploadEngineTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.original=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize()
        self.project=Path(self.temp.name)/'project';(self.project/'final').mkdir(parents=True)
        self.video=self.project/'final'/'video.mp4';self.video.write_bytes(b'content')
        self.digest=hashlib.sha256(b'content').hexdigest()
        with persistence.connect() as db:
            db.execute('''INSERT INTO publications(id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,
                configuration_revision,state,created_at,updated_at,metadata,metadata_revision)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',('p','example','project','youtube','UC1',self.digest,'final/video.mp4',1,
                  'awaiting_authorization','2026','2026',json.dumps({'title':'Tema','description':'','hashtags':[]}),1))
        self.patches=[patch('backend.youtube_upload_engine.project_path',return_value=self.project),
                      patch('backend.credential_vault.protect',side_effect=lambda v:v[::-1].encode()),
                      patch('backend.credential_vault.unprotect',side_effect=lambda v:bytes(v).decode()[::-1])]
        for p in self.patches:p.start()
        metadata={'title':'Tema','description':'','tags':[],'category_id':'22','privacy':'private',
                  'made_for_kids':True,'contains_synthetic_media':True}
        self.ident=state.reserve('p','UC1',self.digest,1,metadata,7)['id']
        self.adapter=Mock();self.adapter.start_upload.return_value='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=secret'

    def tearDown(self):
        for p in self.patches:p.stop()
        persistence.DATABASE=self.original;self.temp.cleanup()

    def test_guard_is_mandatory_and_successful_flow_is_persistent(self):
        with self.assertRaises(PublishingError):engine.start(self.ident,None,self.adapter)
        self.adapter.start_upload.assert_not_called()
        guard=Mock(return_value='token')
        self.assertEqual(engine.start(self.ident,guard,self.adapter)['state'],'session_ready')
        self.adapter.upload_chunk.return_value=UploadProgress('processing',remote_id='video123')
        result=engine.send_next(self.ident,guard,self.adapter)
        self.assertEqual(result['state'],'processing');self.assertEqual(result['remote_id'],'video123')
        self.assertEqual(self.adapter.upload_chunk.call_args.args[3],b'content')
        self.assertNotIn('secret',str(result))

    def test_timeout_cannot_resume_until_reconciled(self):
        guard=lambda row,phase:'token'
        engine.start(self.ident,guard,self.adapter)
        self.adapter.upload_chunk.side_effect=OutcomeUnknown('network timeout')
        with self.assertRaises(PublishingError):engine.send_next(self.ident,guard,self.adapter)
        self.assertEqual(state.get(self.ident)['state'],'outcome_unknown')
        with self.assertRaises(state.AttemptConflict):engine.send_next(self.ident,guard,self.adapter)
        self.adapter.reconcile_upload.return_value=UploadProgress('incomplete',next_offset=0)
        self.assertEqual(engine.reconcile(self.ident,guard,self.adapter)['state'],'session_ready')
        self.assertEqual(self.adapter.upload_chunk.call_count,1)

    def test_changed_artifact_never_starts_request(self):
        self.video.write_bytes(b'changed')
        with self.assertRaises(PublishingError):engine.start(self.ident,lambda row,phase:'token',self.adapter)
        self.adapter.start_upload.assert_not_called()
        self.assertEqual(state.get(self.ident)['state'],'reserved')
