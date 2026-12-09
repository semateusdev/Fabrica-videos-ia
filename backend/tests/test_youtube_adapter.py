import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import requests
from backend.youtube_adapter import YouTubeAdapter
from backend.publishing_adapters import OutcomeUnknown, PublishingError


class YouTubeAdapterTest(unittest.TestCase):
    def setUp(self):
        self.session=Mock();self.adapter=YouTubeAdapter(self.session)
        self.meta={'title':'Un video','description':'Texto','tags':['historia'],'category_id':'22',
                   'privacy':'private','made_for_kids':True,'contains_synthetic_media':True}
        self.url='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=secret'

    def response(self, code, headers=None, body=None):
        result=Mock(status_code=code,headers=headers or {});result.json.return_value=body
        return result

    def test_session_verifies_destination_and_explicit_audience(self):
        self.session.post.return_value=self.response(200,{'Location':self.url})
        with patch('backend.youtube_auth._channels',return_value=[('UC1','Channel')]):
            self.assertEqual(self.adapter.start_upload('token','UC1',123,self.meta),self.url)
        sent=self.session.post.call_args.kwargs
        self.assertTrue(sent['json']['status']['selfDeclaredMadeForKids'])
        self.assertTrue(sent['json']['status']['containsSyntheticMedia'])
        self.assertEqual(sent['json']['status']['privacyStatus'],'private')
        self.assertFalse(sent['allow_redirects'])
        with patch('backend.youtube_auth._channels',return_value=[('UC2','Wrong')]):
            with self.assertRaises(PublishingError): self.adapter.start_upload('token','UC1',123,self.meta)
        self.assertEqual(self.session.post.call_count,1)

    def test_resumable_reconciliation_precedes_resume(self):
        self.session.put.return_value=self.response(308,{'Range':'bytes=0-262143'})
        progress=self.adapter.reconcile_upload('token',self.url,'UC1',300000)
        self.assertEqual(progress.next_offset,262144)
        self.assertEqual(self.session.put.call_args.kwargs['headers']['Content-Range'],'bytes */300000')
        self.session.put.return_value=self.response(201,body={'id':'video123','snippet':{'channelId':'UC1'}})
        progress=self.adapter.upload_chunk('token',self.url,'UC1',b'x'*(300000-262144),262144,300000)
        self.assertEqual((progress.state,progress.remote_id),('processing','video123'))
        self.assertEqual(self.session.put.call_args.kwargs['headers']['Content-Range'],'bytes 262144-299999/300000')

    def test_uncertain_outcomes_and_invalid_sessions_never_leak_secrets(self):
        self.session.put.side_effect=requests.Timeout('token and session secret')
        with self.assertRaises(OutcomeUnknown) as error: self.adapter.reconcile_upload('token',self.url,'UC1',100)
        self.assertNotIn('secret',str(error.exception))
        with self.assertRaises(PublishingError): self.adapter.reconcile_upload('token','https://evil.example/upload/youtube/v3/videos','UC1',100)
        self.session.put.side_effect=None;self.session.put.return_value=self.response(404)
        with self.assertRaises(OutcomeUnknown): self.adapter.reconcile_upload('token',self.url,'UC1',100)

    def test_schedule_validation_and_public_confirmation(self):
        future=datetime.now(timezone.utc)+timedelta(days=1)
        self.session.post.return_value=self.response(200,{'Location':self.url})
        with patch('backend.youtube_auth._channels',return_value=[('UC1','Channel')]):
            self.adapter.start_upload('token','UC1',123,{**self.meta,'publish_at':future})
            self.assertIn('publishAt',self.session.post.call_args.kwargs['json']['status'])
            with self.assertRaises(PublishingError): self.adapter.start_upload('token','UC1',123,{**self.meta,'publish_at':future,'privacy':'public'})
        self.session.get.return_value=self.response(200,body={'items':[{'id':'video123','snippet':{'channelId':'UC1'},'status':{'uploadStatus':'processed','privacyStatus':'public'}}]})
        self.assertEqual(self.adapter.reconcile_publication('token','UC1','video123')['state'],'published')
        self.session.get.return_value=self.response(200,body={'items':[{'id':'video123','snippet':{'channelId':'UC1'},'status':{'uploadStatus':'uploaded','privacyStatus':'public'}}]})
        self.assertEqual(self.adapter.reconcile_publication('token','UC1','video123')['state'],'processing')

    def test_statistics_are_only_observed_for_verified_public_video(self):
        item={'id':'video123','snippet':{'channelId':'UC1'},'status':{'uploadStatus':'processed','privacyStatus':'public'},
              'statistics':{'viewCount':'0','likeCount':'37','commentCount':'not-a-number','hiddenCount':'91'}}
        self.session.get.return_value=self.response(200,body={'items':[item]})
        result=self.adapter.reconcile_publication('token','UC1','video123',include_statistics=True)
        self.assertEqual(result['metrics'],{'viewCount':0,'likeCount':37})
        self.assertIn('statistics',self.session.get.call_args.kwargs['params']['part'])
        self.assertNotIn('metrics',self.adapter.reconcile_publication('token','UC1','video123'))
        self.assertNotIn('statistics',self.session.get.call_args.kwargs['params']['part'])
        item['snippet']['channelId']='other'
        with self.assertRaises(PublishingError):self.adapter.reconcile_publication('token','UC1','video123')
