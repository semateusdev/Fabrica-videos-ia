"""Local integration setup endpoints; credentials are write-only."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from backend import credential_vault, telegram_integration as telegram, youtube_auth, facebook_auth, tiktok_auth

router = APIRouter(prefix='/api/integrations', tags=['integrations'])


class BotCredential(BaseModel):
    model_config = ConfigDict(extra='forbid')
    token: str = Field(min_length=22, max_length=225)


class RecipientConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    chat_id: str = Field(pattern=r'^-?[0-9]{1,24}$')


class YouTubeCredentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_id: str = Field(min_length=20, max_length=300)
    client_secret: str = Field(min_length=6, max_length=512)


class YouTubeAuthorization(BaseModel):
    """Select the smallest OAuth scope set needed for a YouTube authorization."""
    model_config = ConfigDict(extra='forbid', strict=True)
    upload: bool = Field(default=False, description='Request the YouTube upload scope')
    manage: bool = Field(default=False, description='Request youtube.force-ssl for remote schedule management')

    @model_validator(mode='after')
    def management_requires_upload(self):
        if self.manage and not self.upload:
            raise ValueError('Manage authorization requires upload authorization')
        return self


class YouTubeMetricsConsent(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    enabled: bool


class FacebookCredentials(BaseModel):
    model_config=ConfigDict(extra='forbid')
    app_id:str=Field(min_length=5,max_length=32)
    app_secret:str=Field(min_length=12,max_length=256)
    redirect_uri:str=Field(min_length=10,max_length=2048)


class FacebookCallback(BaseModel):
    model_config=ConfigDict(extra='forbid')
    callback_url:str=Field(min_length=10,max_length=8192)


class FacebookPageToken(BaseModel):
    model_config=ConfigDict(extra='forbid')
    page_access_token:str=Field(min_length=12,max_length=4096)
    app_id:str|None=Field(default=None,min_length=5,max_length=32)
    app_secret:str|None=Field(default=None,min_length=12,max_length=256)
    expected_page_id:str|None=Field(default=None,pattern=r'^[0-9]{1,32}$')

    @model_validator(mode='after')
    def complete_app_credentials(self):
        if bool(self.app_id)!=bool(self.app_secret):
            raise ValueError('Provide both Meta App ID and App Secret or neither')
        return self


class TikTokCredentials(BaseModel):
    model_config=ConfigDict(extra='forbid')
    environment:Literal['sandbox','production']='sandbox'
    client_key:str=Field(min_length=8,max_length=128)
    client_secret:str=Field(min_length=8,max_length=256)
    redirect_uri:str=Field(default='',max_length=2048)
    scopes:list[str]|None=None

class TikTokAuthorization(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    environment:Literal['sandbox','production']='sandbox'


class TikTokCallback(BaseModel):
    model_config=ConfigDict(extra='forbid')
    callback_url:str=Field(min_length=10,max_length=8192)


def invoke(function, *args):
    try: return function(*args)
    except credential_vault.VaultError:
        raise HTTPException(503, 'El backend no puede descifrar las credenciales guardadas. Inícialo con la misma cuenta de Windows que autorizó las integraciones.') from None
    except (telegram.IntegrationError, youtube_auth.YouTubeError, facebook_auth.FacebookError, tiktok_auth.TikTokError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.get('/telegram')
def telegram_status(): return invoke(telegram.status)


@router.put('/telegram/credential')
def configure_telegram(request: BotCredential): return invoke(telegram.configure, request.token)


@router.post('/telegram/test-connection')
def test_telegram_connection(): return invoke(telegram.test_connection)


@router.post('/telegram/pairing')
def begin_pairing(): return invoke(telegram.begin_pairing)


@router.post('/telegram/discover')
def discover(): return invoke(telegram.discover)


@router.post('/telegram/confirm')
def confirm(request: RecipientConfirmation): return invoke(telegram.confirm, request.chat_id)


@router.post('/telegram/test-message')
def send_test(): return invoke(telegram.send_test)


@router.post('/telegram/disconnect')
def disconnect():
    invoke(telegram.disconnect)
    return {'configured': False, 'recipient_verified': False}


@router.get('/youtube')
def youtube_status(): return invoke(youtube_auth.status)


@router.put('/youtube/credentials')
def configure_youtube(request: YouTubeCredentials): return invoke(youtube_auth.configure, request.client_id, request.client_secret)


@router.post('/youtube/authorize')
def authorize_youtube(request: YouTubeAuthorization = YouTubeAuthorization()): return invoke(youtube_auth.start, request.upload, request.manage)


@router.post('/youtube/accounts/{channel_id}/validate')
def validate_youtube(channel_id: str): return invoke(youtube_auth.validate, channel_id)


@router.put('/youtube/accounts/{channel_id}/metrics-consent')
def youtube_metrics_consent(channel_id: str,request:YouTubeMetricsConsent):
    return invoke(youtube_auth.metrics_consent,channel_id,request.enabled)


@router.post('/youtube/accounts/{channel_id}/disconnect')
def disconnect_youtube(channel_id: str):
    invoke(youtube_auth.disconnect, channel_id)
    return {'disconnected': True}


@router.get('/facebook')
def facebook_status(): return invoke(facebook_auth.status)


@router.put('/facebook/credentials')
def configure_facebook(request:FacebookCredentials):
    return invoke(facebook_auth.configure,request.app_id,request.app_secret,request.redirect_uri)


@router.post('/facebook/authorize')
def authorize_facebook(): return invoke(facebook_auth.begin)


@router.post('/facebook/callback')
def callback_facebook(request:FacebookCallback): return invoke(facebook_auth.complete,request.callback_url)


@router.post('/facebook/page-token')
def connect_facebook_page_token(request:FacebookPageToken):
    return invoke(facebook_auth.connect_page_token,request.page_access_token,request.app_id,request.app_secret,request.expected_page_id)


@router.post('/facebook/pages/{page_id}/validate')
def validate_facebook(page_id:str): return invoke(facebook_auth.validate,page_id)


@router.post('/facebook/pages/{page_id}/disconnect')
def disconnect_facebook(page_id:str): return invoke(facebook_auth.disconnect,page_id)


@router.get('/tiktok')
def tiktok_status(): return invoke(tiktok_auth.status)


@router.put('/tiktok/credentials')
def configure_tiktok(request:TikTokCredentials):
    return invoke(tiktok_auth.configure,request.environment,request.client_key,request.client_secret,
                  request.redirect_uri or None,request.scopes)


@router.post('/tiktok/authorize')
def authorize_tiktok(request:TikTokAuthorization=TikTokAuthorization()):
    return invoke(tiktok_auth.begin,request.environment)


@router.post('/tiktok/callback')
def callback_tiktok(request:TikTokCallback): return invoke(tiktok_auth.complete,request.callback_url)


@router.post('/tiktok/accounts/{open_id}/validate')
def validate_tiktok(open_id:str,environment:Literal['sandbox','production']|None=Query(default=None)):
    return invoke(tiktok_auth.validate,open_id,environment)


@router.post('/tiktok/accounts/{open_id}/disconnect')
def disconnect_tiktok(open_id:str,environment:Literal['sandbox','production']|None=Query(default=None)):
    return invoke(tiktok_auth.disconnect,open_id,environment)


@router.get('/tiktok/accounts/{open_id}')
def tiktok_account_details(open_id:str,environment:Literal['sandbox','production']|None=Query(default=None)):
    return invoke(tiktok_auth.account_details,open_id,environment)


@router.get('/tiktok/accounts/{open_id}/videos')
def tiktok_videos(open_id:str,environment:Literal['sandbox','production']|None=Query(default=None),
                  cursor:int=Query(default=0,ge=0),max_count:int=Query(default=20,ge=1,le=20)):
    return invoke(tiktok_auth.videos,open_id,environment,cursor,max_count)
