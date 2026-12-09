"""Bounded official TikTok Content Posting API calls for draft inbox uploads."""
from dataclasses import dataclass

import requests

from backend.publishing_adapters import OutcomeUnknown, PublishingError

INIT_URL='https://open.tiktokapis.com/v2/post/publish/inbox/video/init/'
STATUS_URL='https://open.tiktokapis.com/v2/post/publish/status/fetch/'


@dataclass(frozen=True)
class TikTokSession:
    publish_id: str
    upload_url: str


class TikTokAdapter:
    def _json(self,response):
        try:value=response.json()
        except ValueError:raise PublishingError('TikTok returned an invalid response') from None
        error=value.get('error') if isinstance(value,dict) else None
        if not isinstance(value,dict) or (error and error.get('code') not in (None,'ok')):
            raise PublishingError('TikTok rejected the request')
        return value

    def initialize_upload(self,access_token,size,chunk_size,total_chunks):
        payload={'source_info':{'source':'FILE_UPLOAD','video_size':size,'chunk_size':chunk_size,
                                'total_chunk_count':total_chunks}}
        try:
            response=requests.post(INIT_URL,json=payload,headers={'Authorization':'Bearer '+access_token,
                'Content-Type':'application/json; charset=UTF-8'},timeout=(5,30),allow_redirects=False)
        except requests.RequestException as exc:raise OutcomeUnknown('TikTok upload start is uncertain') from exc
        if response.status_code not in (200,201):raise PublishingError('TikTok rejected the draft upload')
        value=self._json(response);data=value.get('data')
        if (not isinstance(data,dict) or not isinstance(data.get('publish_id'),str)
            or not data['publish_id'] or not isinstance(data.get('upload_url'),str)
            or not data['upload_url'].startswith('https://')):
            raise OutcomeUnknown('TikTok upload start did not return a complete session')
        return TikTokSession(data['publish_id'],data['upload_url'])

    def transfer_chunk(self,upload_url,data,start,end,total):
        headers={'Content-Type':'video/mp4','Content-Length':str(len(data)),
                 'Content-Range':f'bytes {start}-{end-1}/{total}'}
        try:
            response=requests.put(upload_url,data=data,headers=headers,timeout=(10,120),allow_redirects=False)
        except requests.RequestException as exc:raise OutcomeUnknown('TikTok chunk outcome is uncertain') from exc
        if response.status_code not in (200,201,206):raise PublishingError('TikTok rejected an upload chunk')
        return {'offset':end}

    def fetch_status(self,access_token,publish_id):
        try:
            response=requests.post(STATUS_URL,json={'publish_id':publish_id},
                headers={'Authorization':'Bearer '+access_token,'Content-Type':'application/json; charset=UTF-8'},
                timeout=(5,30),allow_redirects=False)
        except requests.RequestException as exc:raise OutcomeUnknown('TikTok status is temporarily unavailable') from exc
        if response.status_code not in (200,201):raise PublishingError('TikTok status is unavailable')
        value=self._json(response);data=value.get('data')
        if not isinstance(data,dict) or data.get('status') not in ('PROCESSING_UPLOAD','SEND_TO_USER_INBOX','PUBLISH_COMPLETE','FAILED'):
            raise PublishingError('TikTok returned an incomplete upload status')
        return {'status':data['status'],'fail_reason':data.get('fail_reason')}
