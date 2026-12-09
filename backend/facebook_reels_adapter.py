"""Meta Graph API Page Reels protocol; caller owns durable authorization/state."""
import re
from urllib.parse import urlsplit
from urllib.parse import urlsplit
import requests
from backend.facebook_auth import GRAPH, VERSION
from backend.publishing_adapters import OutcomeUnknown, PublishingError


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,32}',value):
        raise PublishingError('Invalid Meta identifier')
    return value


def _upload_url(url,video_id):
    try:
        parsed=urlsplit(url)
        if (parsed.scheme!='https' or parsed.hostname!='rupload.facebook.com' or parsed.port not in (None,443)
            or parsed.username or parsed.password or parsed.fragment or parsed.query
            or parsed.path not in (f'/video-upload/{_id(video_id)}',f'/video-upload/{VERSION}/{_id(video_id)}')):
            raise ValueError()
    except (ValueError,TypeError): raise PublishingError('Invalid Meta upload destination') from None
    return url


class FacebookReelsAdapter:
    def __init__(self,session=requests): self.session=session

    def _write(self,url,*,headers,data=None,json=None):
        try:
            response=self.session.post(url,headers=headers,data=data,json=json,timeout=(5,120),allow_redirects=False)
            if response.status_code!=200: raise OutcomeUnknown('Meta request outcome requires review')
            result=response.json()
            if not isinstance(result,dict): raise OutcomeUnknown('Meta response requires review')
            return result
        except (requests.RequestException,ValueError): raise OutcomeUnknown('Meta request outcome requires review') from None

    def start(self,token,page_id):
        result=self._write(f'{GRAPH}/{_id(page_id)}/video_reels',headers={'Authorization':'Bearer '+token},json={'upload_phase':'start'})
        try: ident=_id(str(result['video_id']));url=_upload_url(result['upload_url'],ident)
        except (KeyError,PublishingError): raise OutcomeUnknown('Meta session identity requires review') from None
        return {'video_id':ident,'upload_url':url}

    def upload(self,token,url,video_id,path,offset,total):
        url=_upload_url(url,video_id)
        if type(offset) is not int or type(total) is not int or not 0<=offset<total: raise PublishingError('Invalid upload offset')
        with path.open('rb') as source:
            source.seek(offset)
            result=self._write(url,headers={'Authorization':'OAuth '+token,'offset':str(offset),'file_size':str(total),
                'Content-Type':'application/octet-stream','Content-Length':str(total-offset)},data=source)
        if result.get('success') is not True: raise OutcomeUnknown('Meta transfer outcome requires review')
        return True

    def finish(self,token,page_id,video_id,metadata):
        data={'upload_phase':'finish','video_id':_id(video_id),'video_state':metadata['video_state'],
              'description':metadata['description'],'title':metadata['title'],'is_ai_generated':metadata['is_ai_generated']}
        if metadata.get('scheduled_publish_time') is not None: data['scheduled_publish_time']=metadata['scheduled_publish_time']
        result=self._write(f'{GRAPH}/{_id(page_id)}/video_reels',headers={'Authorization':'Bearer '+token},json=data)
        if result.get('success') is not True: raise OutcomeUnknown('Meta publishing outcome requires review')
        return True

    def status(self,token,video_id):
        ident=_id(video_id)
        try:
            response=self.session.get(f'{GRAPH}/{ident}',params={'fields':'status,permalink_url'},headers={'Authorization':'Bearer '+token},timeout=(5,30),allow_redirects=False)
            if response.status_code!=200: raise PublishingError('Meta status is unavailable')
            data=response.json()
            if not isinstance(data,dict) or str(data.get('id'))!=ident or not isinstance(data.get('status'),dict): raise ValueError()
            status=data['status'];upload=status.get('uploading_phase') or {};publish=status.get('publishing_phase') or {}
            if not isinstance(upload,dict) or not isinstance(publish,dict): raise ValueError()
            phase=publish.get('status');publication=publish.get('publish_status')
            if status.get('video_status') in ('error','expired','upload_failed') or phase=='error': return {'state':'failed'}
            public_url=None
            candidate=data.get('permalink_url')
            if isinstance(candidate,str) and len(candidate)<=2048:
                try:
                    parsed=urlsplit(candidate)
                    if (parsed.scheme=='https' and parsed.hostname in ('facebook.com','www.facebook.com','m.facebook.com','fb.watch')
                        and not parsed.username and not parsed.password and not parsed.fragment):
                        public_url=candidate
                except ValueError:pass
            if phase in ('complete','completed') and publication=='published':
                return {'state':'published','publish_time':publish.get('publish_time'),'public_url':public_url}
            if phase in ('complete','completed') and publication=='scheduled': return {'state':'scheduled_remote','publish_time':publish.get('publish_time')}
            if phase in ('complete','completed') and publication=='draft': return {'state':'draft'}
            offset=upload.get('bytes_transfered')
            if type(offset) is not int or offset<0: offset=None
            return {'state':'processing','offset':offset,'upload_state':upload.get('status'),'publishing_state':phase}
        except (requests.RequestException,ValueError,TypeError): raise PublishingError('Meta status is unavailable') from None
