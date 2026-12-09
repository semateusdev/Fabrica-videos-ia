import json
from unittest.mock import patch

from backend import manual_media,persistence,publishing
from backend.tests.test_manual_reminders import ManualReminderTest


class ManualMediaTest(ManualReminderTest):
    def inspect(self,ident):
        report={'platform':'tiktok','artifact_hash':'a'*64,'checks':[{'code':'decode','status':'pass'}]}
        with persistence.connect() as db:
            db.execute('UPDATE publications SET media_report=? WHERE id=?',(json.dumps(report),ident))
        return report

    def test_new_deliveries_are_inspected_once_without_publication(self):
        ident=self._completed();self.assertFalse(publishing.process_delivery())
        self.assertEqual(manual_media.get(ident)['state'],'pending')
        with patch('backend.publishing_media.inspect',side_effect=self.inspect) as inspect:
            self.assertTrue(manual_media.process_one());self.assertFalse(manual_media.process_one())
        inspect.assert_called_once_with(ident)
        self.assertEqual(manual_media.get(ident)['state'],'done')
        response=self.client.get('/api/publishing/publications/'+ident+'/manual-media')
        self.assertEqual(response.status_code,200);self.assertEqual(response.json()['inspection']['state'],'done')
        result=self.client.get('/api/publishing/publications/'+ident).json()
        self.assertEqual(result['state'],'manual_action_required');self.assertFalse(result['media_report'].get('platform_confirmed',False))

    def test_interrupted_and_failed_inspections_require_no_platform_calls(self):
        ident=self._completed()
        with persistence.connect() as db:db.execute("UPDATE manual_media_inspections SET state='working',attempts=1 WHERE publication_id=?",(ident,))
        manual_media.recover();self.assertEqual(manual_media.get(ident)['state'],'pending')
        with patch('backend.publishing_media.inspect',side_effect=ValueError('sensitive path')):
            self.assertTrue(manual_media.process_one())
        status=manual_media.get(ident);self.assertEqual(status['state'],'failed');self.assertEqual(status['attempts'],2)
        self.assertNotIn('sensitive',str(status))
        with persistence.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='media_review'").fetchone()[0],1)
        self.assertFalse(manual_media.process_one())

    def test_repeated_interruption_is_bounded(self):
        ident=self._completed()
        with persistence.connect() as db:db.execute("UPDATE manual_media_inspections SET state='working',attempts=2 WHERE publication_id=?",(ident,))
        manual_media.recover();manual_media.recover()
        self.assertEqual(manual_media.get(ident)['state'],'failed')
        with persistence.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE kind='media_review'").fetchone()[0],1)
