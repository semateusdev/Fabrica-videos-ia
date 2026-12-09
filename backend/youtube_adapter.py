"""Official YouTube resumable upload protocol; orchestration must persist its state."""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from backend.publishing_adapters import OutcomeUnknown, PublishingError, UploadProgress
from backend import youtube_auth

UPLOAD_URL = 'https://www.googleapis.com/upload/youtube/v3/videos'
VIDEO_URL = 'https://www.googleapis.com/youtube/v3/videos'


class YouTubeMetadata(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100, pattern=r'^[^<>]+$')
    description: str = Field(default='', max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=100)
    category_id: str = Field(pattern=r'^[0-9]{1,5}$')
    privacy: str = Field(pattern=r'^(private|unlisted|public)$')
    made_for_kids: bool
    contains_synthetic_media: bool
    publish_at: datetime | None = None

    @field_validator('tags')
    @classmethod
    def valid_tags(cls, tags):
        if any(not tag.strip() or '<' in tag or '>' in tag for tag in tags) or sum(len(x)+1 for x in tags) > 500:
            raise ValueError('Invalid tags')
        return tags

    @model_validator(mode='after')
    def valid_schedule(self):
        if self.publish_at is not None and (self.privacy != 'private' or self.publish_at.utcoffset() is None or self.publish_at <= datetime.now(timezone.utc)):
            raise ValueError('A scheduled video must be private with a future timestamp')
        return self


def _session_url(value):
    if not isinstance(value, str) or len(value) > 8192: raise PublishingError('Invalid upload session')
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError: raise PublishingError('Invalid upload session') from None
    host = parsed.hostname or ''
    if (parsed.scheme != 'https' or not (host == 'googleapis.com' or host.endswith('.googleapis.com'))
            or parsed.username or parsed.password or port not in (None,443) or parsed.fragment
            or not parsed.path.startswith('/upload/youtube/')):
        raise PublishingError('Invalid upload session')
    return value


class YouTubeAdapter:
    def __init__(self, session=requests): self.session = session

    def start_upload(self, access_token, account_id, size, metadata):
        try: data = YouTubeMetadata.model_validate(metadata)
        except ValueError: raise PublishingError('Invalid YouTube metadata') from None
        if type(size) is not int or size <= 0 or size > 256 * 1024**3:
            raise PublishingError('Invalid video size')
        # Regular YouTube OAuth tokens operate on the selected channel. Refuse ambiguity.
        try: channels = youtube_auth._channels(access_token)
        except Exception: raise PublishingError('Could not verify YouTube destination') from None
        if len(channels) != 1 or channels[0][0] != account_id:
            raise PublishingError('YouTube destination does not match the authorized channel')
        status = {'privacyStatus':data.privacy, 'selfDeclaredMadeForKids':data.made_for_kids,
                  'containsSyntheticMedia':data.contains_synthetic_media}
        if data.publish_at:
            status['publishAt'] = data.publish_at.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
        body = {'snippet':{'title':data.title, 'description':data.description, 'tags':data.tags,
                           'categoryId':data.category_id}, 'status':status}
        try:
            response = self.session.post(UPLOAD_URL, params={'uploadType':'resumable','part':'snippet,status'},
                headers={'Authorization':'Bearer '+access_token, 'X-Upload-Content-Length':str(size),
                         'X-Upload-Content-Type':'video/mp4'}, json=body, timeout=(5,30), allow_redirects=False)
        except requests.RequestException: raise OutcomeUnknown('YouTube upload session outcome is unknown') from None
        if response.status_code >= 500: raise OutcomeUnknown('YouTube upload session outcome is unknown')
        if response.status_code != 200: raise PublishingError('YouTube rejected the upload session')
        location = response.headers.get('Location')
        if not location: raise OutcomeUnknown('YouTube did not return an upload session')
        return _session_url(location)

    def _progress(self, response, account_id, total):
        if response.status_code == 308:
            value = response.headers.get('Range')
            if value is None: return UploadProgress('incomplete', 0)
            match = re.fullmatch(r'bytes=0-([0-9]+)',value)
            if not match or int(match.group(1)) >= total: raise OutcomeUnknown('Invalid YouTube upload progress')
            return UploadProgress('incomplete', int(match.group(1))+1)
        if response.status_code in (200,201):
            try:
                body = response.json(); ident = body['id']; channel = body['snippet']['channelId']
                if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',ident) or channel != account_id: raise ValueError()
            except (ValueError, KeyError, TypeError): raise OutcomeUnknown('YouTube upload identity could not be verified') from None
            return UploadProgress('processing', remote_id=ident)
        # Session expiry or authorization errors cannot prove that a preceding
        # interrupted upload did not complete; retain uncertainty.
        raise OutcomeUnknown('YouTube upload outcome is unknown')

    def upload_chunk(self, access_token, session_url, account_id, data, offset, total):
        url = _session_url(session_url)
        if (not isinstance(data,bytes) or not data or len(data) > 16 * 1024**2
                or type(offset) is not int or type(total) is not int or total > 256 * 1024**3
                or offset < 0 or offset+len(data) > total):
            raise PublishingError('Invalid upload chunk')
        if offset+len(data) < total and len(data) % (256*1024): raise PublishingError('Invalid upload chunk size')
        try:
            response = self.session.put(url, data=data, headers={'Authorization':'Bearer '+access_token,
                'Content-Type':'video/mp4', 'Content-Length':str(len(data)),
                'Content-Range':f'bytes {offset}-{offset+len(data)-1}/{total}'}, timeout=(5,90), allow_redirects=False)
        except requests.RequestException: raise OutcomeUnknown('YouTube upload outcome is unknown') from None
        return self._progress(response, account_id, total)

    def reconcile_upload(self, access_token, session_url, account_id, total):
        url = _session_url(session_url)
        if type(total) is not int or total <= 0: raise PublishingError('Invalid video size')
        try:
            response = self.session.put(url, data=b'', headers={'Authorization':'Bearer '+access_token,
                'Content-Length':'0','Content-Range':f'bytes */{total}'}, timeout=(5,30), allow_redirects=False)
        except requests.RequestException: raise OutcomeUnknown('YouTube upload status is unknown') from None
        return self._progress(response, account_id, total)

    def reconcile_publication(self, access_token, account_id, remote_id, *, include_statistics=False):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',remote_id): raise PublishingError('Invalid video identifier')
        try:
            parts='snippet,status,statistics' if include_statistics else 'snippet,status'
            response = self.session.get(VIDEO_URL, params={'part':parts,'id':remote_id},
                headers={'Authorization':'Bearer '+access_token}, timeout=(5,30), allow_redirects=False)
            if response.status_code != 200: raise PublishingError('YouTube could not verify the video')
            body = response.json(); items = body['items']
            if len(items) != 1 or items[0]['id'] != remote_id or items[0]['snippet']['channelId'] != account_id:
                raise PublishingError('YouTube video identity does not match')
            status = items[0]['status']; upload = status.get('uploadStatus'); privacy = status.get('privacyStatus')
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise PublishingError('YouTube status could not be verified') from None
        if upload in ('failed','rejected','deleted'): return {'state':'failed', 'remote_id':remote_id, 'url':None}
        if upload == 'processed' and privacy == 'public':
            published_at = items[0]['snippet'].get('publishedAt')
            try:
                timestamp = datetime.fromisoformat(published_at.replace('Z','+00:00'))
                published_at = timestamp.astimezone(timezone.utc).isoformat() if timestamp.utcoffset() is not None else None
            except (TypeError, ValueError, AttributeError): published_at = None
            result={'state':'published','remote_id':remote_id,'url':'https://www.youtube.com/watch?v='+remote_id,
                    'published_at':published_at}
            stats=items[0].get('statistics') if include_statistics else None
            if isinstance(stats,dict):
                metrics={}
                for key in ('viewCount','likeCount','commentCount'):
                    value=stats.get(key)
                    if isinstance(value,str) and re.fullmatch(r'[0-9]{1,19}',value) and int(value)<=2**63-1:
                        metrics[key]=int(value)
                if metrics:result['metrics']=metrics
            return result
        if upload == 'processed' and privacy == 'private' and status.get('publishAt'):
            return {'state':'scheduled_remote','remote_id':remote_id,'url':None,'publish_at':status['publishAt']}
        if upload == 'processed' and privacy in ('private','unlisted'):
            return {'state':'uploaded_'+privacy,'remote_id':remote_id,'url':None}
        return {'state':'processing','remote_id':remote_id,'url':None}
