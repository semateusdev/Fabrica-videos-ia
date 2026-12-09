import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import delivery_events,jobs,manual_reminders,persistence,publishing
from backend.main import app


class ManualReminderTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.previous=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize();publishing.initialize()
        with persistence.connect() as db:
            db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
            db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
            db.execute('INSERT INTO channels VALUES(?,?,?)',('dynamic',1,0))
            db.execute('INSERT INTO channel_revisions VALUES(?,?,?)',('dynamic',1,json.dumps({'name':'Canal'})))
        settings=publishing.PublishingSettings(enabled=True,window_start=0,window_end=24,minimum_interval_hours=0,maximum_daily_posts=100,agent_mode='off')
        settings.platforms['tiktok'].enabled=True;publishing.save_settings('dynamic',settings,0)
        self.client=TestClient(app)

    def tearDown(self):
        self.client.close();persistence.DATABASE=self.previous;self.temp.cleanup()

    def _completed(self,name='video'):
        job=jobs.create('new_video','dynamic',name,parameters={'text':'Tema'});jobs.update(job['id'],'running')
        self.assertTrue(delivery_events.complete(job,('final/video.mp4','a'*64)))
        self.assertTrue(publishing.process_delivery())
        with persistence.connect() as db:return db.execute('SELECT * FROM publications WHERE project_id=?',(name,)).fetchone()['id']

    def test_new_completion_schedules_once_and_never_marks_published(self):
        ident=self._completed();self.assertFalse(publishing.process_delivery())
        record=self.client.get('/api/publishing/publications/'+ident).json();self.assertEqual(record['state'],'manual_action_required')
        self.assertIsNotNone(record['manual_reminder_at']);due=datetime.fromisoformat(record['manual_reminder_at'])
        self.assertTrue(manual_reminders.process_one(due+timedelta(seconds=5)))
        self.assertFalse(manual_reminders.process_one(due+timedelta(seconds=6)))
        result=self.client.get('/api/publishing/publications/'+ident).json()
        self.assertEqual(result['state'],'manual_action_required');self.assertIsNone(result['manual_reminder_at'])
        with persistence.connect() as db:
            events=db.execute("SELECT message FROM notifications WHERE kind='manual_reminder'").fetchall()
            self.assertEqual(len(events),1);self.assertIn('no se ha publicado automáticamente',events[0]['message'])

    def test_reschedule_cancel_and_missed_recovery(self):
        ident=self._completed();url='/api/publishing/publications/'+ident+'/manual-reminder'
        future=datetime.now(timezone.utc)+timedelta(hours=1)
        self.assertEqual(self.client.put(url,json={'due_at':future.isoformat()}).status_code,200)
        self.assertEqual(self.client.post(url+'/cancel').json()['state'],'cancelled')
        self.assertFalse(manual_reminders.process_one(future+timedelta(minutes=1)))
        self.assertEqual(self.client.put(url,json={'due_at':future.isoformat()}).json()['revision'],3)
        self.assertTrue(manual_reminders.process_one(future+timedelta(hours=3)))
        self.assertEqual(manual_reminders.get(ident)['state'],'missed')
        with persistence.connect() as db:self.assertIn('ya pasó',db.execute("SELECT message FROM notifications WHERE kind='manual_reminder'").fetchone()[0])

    def test_incomplete_and_historical_records_do_not_get_reminders(self):
        job=jobs.create('new_video','dynamic','incomplete');jobs.update(job['id'],'running')
        self.assertFalse(publishing.process_delivery())
        with persistence.connect() as db:
            manual_reminders.initialize()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM manual_publication_reminders').fetchone()[0],0)

    def test_waits_for_metadata_analysis_without_blocking_others(self):
        ident=self._completed();due=datetime.fromisoformat(manual_reminders.get(ident)['due_at'])
        with persistence.connect() as db:db.execute("UPDATE publications SET analysis_state='running' WHERE id=?",(ident,))
        self.assertFalse(manual_reminders.process_one(due+timedelta(minutes=1)))
        with persistence.connect() as db:db.execute("UPDATE publications SET analysis_state='fallback' WHERE id=?",(ident,))
        self.assertTrue(manual_reminders.process_one(due+timedelta(minutes=2)))

    def test_opt_out_cancels_pending_even_if_analysis_has_not_finished(self):
        ident=self._completed();due=datetime.fromisoformat(manual_reminders.get(ident)['due_at'])
        with persistence.connect() as db:db.execute("UPDATE publications SET analysis_state='pending' WHERE id=?",(ident,))
        saved=publishing.settings_for('dynamic');revision=saved.pop('revision');saved['manual_reminders']=False
        publishing.save_settings('dynamic',publishing.PublishingSettings.model_validate(saved),revision)
        self.assertEqual(manual_reminders.get(ident)['state'],'cancelled')
        saved['manual_reminders']=True;publishing.save_settings('dynamic',publishing.PublishingSettings.model_validate(saved),revision+1)
        with persistence.connect() as db:db.execute("UPDATE publications SET analysis_state='fallback' WHERE id=?",(ident,))
        self.assertFalse(manual_reminders.process_one(due+timedelta(minutes=1)))
