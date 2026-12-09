import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from backend import facebook_auth,facebook_connection_monitor,notifications,persistence


class FacebookConnectionMonitorTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.previous=persistence.DATABASE
        persistence.DATABASE=Path(self.temp.name)/'jobs.sqlite3';persistence.initialize()
        self.protect=patch('backend.credential_vault.protect',side_effect=lambda value:value[::-1].encode())
        self.unprotect=patch('backend.credential_vault.unprotect',side_effect=lambda value:bytes(value).decode()[::-1])
        self.protect.start();self.unprotect.start();notifications.initialize()
        self.now=int(datetime.now(timezone.utc).timestamp())
        self.data_access=self.now+86400
        self.token='page-token-123456';self.page_id='1301603913044510'
        self.get=patch('backend.facebook_auth._get',side_effect=self.graph)
        self.get.start()
        facebook_auth.connect_page_token(self.token,'123456789','secret-123456789')

    def tearDown(self):
        self.get.stop();self.protect.stop();self.unprotect.stop();persistence.DATABASE=self.previous;self.temp.cleanup()

    def graph(self,path,params=None,token=None):
        if path=='/me':return {'id':self.page_id,'name':'Colombia de Antaño'}
        if path=='/debug_token':return {'data':{'is_valid':True,'app_id':'123456789','type':'PAGE',
            'profile_id':self.page_id,'scopes':list(facebook_auth.SCOPES),'expires_at':self.now+3600,
            'data_access_expires_at':self.data_access,'application':{'name':'VideoFactory'}}}
        raise AssertionError(path)

    def due(self):
        with persistence.connect() as db:
            db.execute("UPDATE facebook_pages SET next_check_at=? WHERE page_id=?",
                       ((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),self.page_id))

    def alerts(self):
        return [item for item in notifications.history() if item['kind']=='connection_attention']

    def test_invalid_token_creates_deduplicated_alert(self):
        def invalid(path,params=None,token=None):
            if path=='/debug_token':return {'data':{'is_valid':False,'error':{'code':190,'error_subcode':463}}}
            return self.graph(path,params,token)
        self.get.stop();self.get=patch('backend.facebook_auth._get',side_effect=invalid);self.get.start()
        self.due();self.assertTrue(facebook_connection_monitor.process_one())
        page=next(item for item in facebook_auth.status()['pages'] if item['page_id']==self.page_id)
        self.assertEqual((page['state'],page['publishing_ready']),('expired',False))
        self.assertEqual(len(self.alerts()),1)
        self.due();facebook_connection_monitor.process_one()
        self.assertEqual(len(self.alerts()),1)

    def test_expiring_data_access_creates_alert(self):
        self.data_access=self.now+2*86400;self.due()
        self.assertTrue(facebook_connection_monitor.process_one())
        page=next(item for item in facebook_auth.status()['pages'] if item['page_id']==self.page_id)
        self.assertEqual((page['state'],page['data_access_expiration'],page['publishing_ready']),('connected','expiring',True))
        self.assertEqual(len(self.alerts()),1)
        self.assertIn('vence pronto',self.alerts()[0]['message'])

    def test_temporary_errors_do_not_invalidate_but_alert_after_three_failures(self):
        with persistence.connect() as db:
            db.execute('UPDATE facebook_pages SET data_access_expires_at=? WHERE page_id=?',
                       (self.now+30*86400,self.page_id))
            db.execute('UPDATE facebook_pages SET token_expires_at=? WHERE page_id=?',
                       (self.now+30*86400,self.page_id))
        self.get.stop();self.get=patch('backend.facebook_auth._get',side_effect=facebook_auth.FacebookError(
            'temporary','temporary_api_error',True));self.get.start()
        for _ in range(3):
            self.due();facebook_connection_monitor.process_one()
        page=next(item for item in facebook_auth.status()['pages'] if item['page_id']==self.page_id)
        self.assertEqual((page['state'],page['last_check_error'],page['check_failures']),('connected','temporary_api_error',3))
        self.assertEqual(len(self.alerts()),1)
        self.assertIn('no respondió',self.alerts()[0]['message'])
