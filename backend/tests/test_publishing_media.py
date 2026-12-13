import unittest
from backend.publishing_media import evaluate


class PublishingMediaTest(unittest.TestCase):
    def setUp(self):
        self.info = {'format':{'duration':'45', 'format_name':'mov,mp4'},
                     'streams':[{'codec_type':'video','codec_name':'h264','width':576,'height':1024,'avg_frame_rate':'24/1'},
                                {'codec_type':'audio','codec_name':'aac','sample_rate':'48000'}]}

    def statuses(self, report): return {check['code']:check['status'] for check in report['checks']}

    def test_youtube_short_is_expected_not_confirmed(self):
        report = evaluate('youtube', self.info, 1000, 'pass')
        self.assertEqual(self.statuses(report)['shorts_format'], 'pass')
        self.assertFalse(report['platform_confirmed'])
        self.assertEqual(self.statuses(report)['platform_acceptance'], 'unknown')
        self.info['format']['duration'] = '181'
        self.assertEqual(self.statuses(evaluate('youtube', self.info, 1000, 'pass'))['shorts_format'], 'fail')

    def test_tiktok_reports_observable_restrictions_and_unknown_policy(self):
        report = evaluate('tiktok', self.info, 1000, 'pass')
        self.assertEqual(self.statuses(report)['api_frame_rate'], 'pass')
        self.assertEqual(self.statuses(report)['api_dimensions'], 'pass')
        self.assertEqual(self.statuses(report)['policy'], 'unknown')
        self.info['streams'][0]['avg_frame_rate'] = '15/1'
        self.assertEqual(self.statuses(evaluate('tiktok', self.info, 1000, 'pass'))['api_frame_rate'], 'fail')
        self.info['streams'][0]['avg_frame_rate'] = '0/0'
        self.assertEqual(self.statuses(evaluate('tiktok', self.info, 1000, 'pass'))['api_frame_rate'], 'unknown')

    def test_rotation_and_facebook_uncertainty(self):
        self.info['streams'][0]['side_data_list'] = [{'rotation':90}]
        report = evaluate('youtube', self.info, 1000, 'pass')
        self.assertEqual(self.statuses(report)['shorts_format'], 'fail')
        self.assertEqual(self.statuses(evaluate('facebook', self.info, 1000, 'pass'))['platform_acceptance'], 'unknown')

    def test_facebook_reels_requirements_are_observed_not_platform_confirmation(self):
        report=evaluate('facebook',self.info,1000,'pass');checks=self.statuses(report)
        for code in ('reel_dimensions','reel_aspect','reel_duration','reel_frame_rate','reel_codec'):
            self.assertEqual(checks[code],'pass')
        self.assertFalse(report['platform_confirmed'])
        self.info['format']['duration']='75'
        self.assertEqual(self.statuses(evaluate('facebook',self.info,1000,'pass'))['reel_duration'],'pass')
        self.info['format']['duration']='2'
        self.assertEqual(self.statuses(evaluate('facebook',self.info,1000,'pass'))['reel_duration'],'fail')
        self.info['format']['duration']='91';self.info['streams'][0]['avg_frame_rate']='20/1'
        checks=self.statuses(evaluate('facebook',self.info,1000,'pass'))
        self.assertEqual(checks['reel_duration'],'fail');self.assertEqual(checks['reel_frame_rate'],'fail')
