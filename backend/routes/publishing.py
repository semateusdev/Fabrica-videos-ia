"""Local configuration and deterministic scheduling preview."""
from datetime import datetime
import hashlib
import json
import secrets
import subprocess
from typing import Annotated, Literal
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from backend import channel_registry, publishing, notifications
from backend.persistence import connect

router = APIRouter(prefix='/api/publishing', tags=['publishing'])


@router.websocket('/events')
async def publication_events(ws:WebSocket,after_id:int|None=Query(default=None,ge=0)):
    import asyncio
    from backend.config import ORIGINS
    if (not ws.client or ws.client.host not in ('127.0.0.1','::1','testclient')
        or ws.headers.get('origin') not in ORIGINS
        or ws.headers.get('host','').split(':')[0] not in ('localhost','127.0.0.1','testserver')):
        await ws.close(code=1008);return
    publishing.initialize();cursor=publishing.event_cursor() if after_id is None else after_id
    await ws.accept();await ws.send_json({'type':'snapshot','id':cursor})
    try:
        while True:
            for event in publishing.events_after(cursor):
                await ws.send_json({'type':'publication_state',**event});cursor=event['id']
            try:
                message=await asyncio.wait_for(ws.receive(),timeout=0.4)
                if message['type']=='websocket.disconnect':break
            except asyncio.TimeoutError:pass
    except WebSocketDisconnect:pass


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=0)
    settings: publishing.PublishingSettings
    automatic_consent: StrictBool = False
    facebook_automatic_consent: StrictBool = False
    remote_fallback_consent: StrictBool = False


class SchedulePreview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current: datetime
    occupied: list[datetime] = Field(default_factory=list, max_length=1000)


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    telegram_enabled: bool


class PauseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    paused: bool


class MetricObservation(BaseModel):
    platform: Literal['youtube']
    account_id: str
    remote_id: str
    metric: str
    definition: str
    value: int
    measured_at: datetime


class MetadataUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    expected_revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=100, pattern=r'^[^<>]+$')
    description: str = Field(default='', max_length=5000)
    hashtags: list[Annotated[str, Field(pattern=r'^#[^\s#]{1,99}$')]] = Field(default_factory=list, max_length=30)


class YouTubeApproval(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account_id: str = Field(min_length=1, max_length=128)
    artifact_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    metadata_revision: int = Field(ge=1)
    configuration_revision: int = Field(ge=1)
    category_id: str = Field(pattern=r'^[0-9]{1,5}$')
    privacy: Literal['private','unlisted','public']
    made_for_kids: StrictBool
    contains_synthetic_media: StrictBool
    publish_at: datetime | None = None
    confirmed: StrictBool


class LocalScheduleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scheduled_at: datetime
    confirmed: StrictBool


class RemoteScheduleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_at: datetime
    new_at: datetime | None = None
    confirmed: StrictBool


class ManualReminderRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    due_at:datetime


@router.put('/publications/{publication_id}/manual-reminder')
def set_manual_reminder(publication_id:str,request:ManualReminderRequest):
    from backend import manual_reminders
    try:return manual_reminders.schedule(publication_id,request.due_at)
    except (manual_reminders.ReminderError,ValueError):raise HTTPException(409,'Reminder requires review') from None


@router.post('/publications/{publication_id}/manual-reminder/cancel')
def cancel_manual_reminder(publication_id:str):
    from backend import manual_reminders
    try:return manual_reminders.cancel(publication_id)
    except manual_reminders.ReminderError:raise HTTPException(409,'Reminder cannot be cancelled') from None


class TikTokDraftApproval(BaseModel):
    model_config=ConfigDict(extra='forbid')
    account_id:str=Field(pattern=r'^[A-Za-z0-9._-]{1,128}$')
    artifact_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    metadata_revision:int=Field(ge=1)
    configuration_revision:int=Field(ge=1)
    confirmed:StrictBool


@router.get('/publications/{publication_id}/tiktok-attempt')
def tiktok_attempt(publication_id:str):
    from backend import tiktok_upload_state
    attempt=tiktok_upload_state.for_publication(publication_id)
    return {'attempt':attempt,'history':tiktok_upload_state.history(attempt['id']) if attempt else []}


@router.post('/publications/{publication_id}/tiktok-approval',status_code=201)
def approve_tiktok_draft(publication_id:str,request:TikTokDraftApproval):
    from backend import tiktok_upload_service,tiktok_upload_state,tiktok_auth,credential_vault
    try:return tiktok_upload_service.approve(publication_id,**request.model_dump())
    except (tiktok_upload_state.TikTokUploadError,tiktok_auth.TikTokError,credential_vault.VaultError,OSError,ValueError):
        raise HTTPException(409,'Publication, media or authorization requires review') from None


@router.post('/tiktok-attempts/{attempt_id}/{action}')
def tiktok_upload_action(attempt_id:str,action:Literal['start','send-next','check-status','cancel']):
    from backend import tiktok_upload_service,tiktok_upload_state,tiktok_auth,credential_vault
    from backend.publishing_adapters import PublishingError
    actions={'start':tiktok_upload_service.start,'send-next':tiktok_upload_service.send_next,
             'check-status':tiktok_upload_service.check_status,'cancel':tiktok_upload_service.cancel}
    try:return actions[action](attempt_id)
    except (tiktok_upload_state.TikTokUploadError,tiktok_auth.TikTokError,credential_vault.VaultError,PublishingError):
        raise HTTPException(409,'TikTok action requires review; check its current state') from None


class FacebookReelApproval(BaseModel):
    model_config=ConfigDict(extra='forbid')
    account_id:str=Field(pattern=r'^[0-9]{1,32}$')
    artifact_hash:str=Field(pattern=r'^[a-f0-9]{64}$')
    metadata_revision:int=Field(ge=1)
    configuration_revision:int=Field(ge=1)
    is_ai_generated:StrictBool
    video_state:Literal['PUBLISHED','SCHEDULED','DRAFT']
    scheduled_publish_time:datetime|None=None
    confirmed:StrictBool


@router.get('/publications/{publication_id}/facebook-attempt')
def facebook_attempt(publication_id:str):
    from backend import facebook_reels,facebook_status_monitor,facebook_automatic
    facebook_automatic.initialize()
    attempt=facebook_reels.for_publication(publication_id)
    with connect() as db:
        queue=db.execute('''SELECT state,mode,publish_at,next_at,reason FROM facebook_automatic_queue WHERE publication_id=?''',(publication_id,)).fetchone()
    return {'attempt':attempt,'monitor':facebook_status_monitor.get(attempt['id']) if attempt else None,'automatic':dict(queue) if queue else None}


@router.post('/publications/{publication_id}/facebook-automatic/cancel')
def cancel_facebook_automatic(publication_id:str):
    from backend import facebook_automatic
    try:return facebook_automatic.cancel(publication_id)
    except facebook_automatic.AutomaticError:raise HTTPException(409,'Automatic Reel cannot be cancelled') from None


@router.post('/publications/{publication_id}/facebook-approval',status_code=201)
def approve_facebook_reel(publication_id:str,request:FacebookReelApproval):
    from backend import facebook_reels, facebook_auth, credential_vault
    try: return facebook_reels.approve(publication_id,**request.model_dump())
    except (facebook_reels.ReelError,facebook_auth.FacebookError,credential_vault.VaultError,OSError,ValueError):
        raise HTTPException(409,'Publication or authorization requires review') from None


@router.post('/facebook-attempts/{attempt_id}/{action}')
def facebook_reel_action(attempt_id:str,action:Literal['start','upload','finish','reconcile']):
    from backend import facebook_reels, facebook_auth, credential_vault
    from backend.publishing_adapters import PublishingError
    try: return facebook_reels.action(attempt_id,action)
    except (facebook_reels.ReelError,facebook_auth.FacebookError,credential_vault.VaultError,PublishingError,OSError,ValueError):
        raise HTTPException(409,'Reel action requires review; check its current state') from None


@router.get('/youtube-attempts/{attempt_id}/schedule')
def get_youtube_schedule(attempt_id: str):
    from backend import publishing_scheduler
    return {'schedule': publishing_scheduler.get(attempt_id)}


@router.put('/youtube-attempts/{attempt_id}/schedule')
def put_youtube_schedule(attempt_id: str, request: LocalScheduleRequest):
    from backend import publishing_scheduler
    try: return publishing_scheduler.schedule(attempt_id,request.scheduled_at,request.confirmed)
    except (publishing_scheduler.ScheduleError, ValueError):
        raise HTTPException(409, 'Schedule could not be authorized') from None


@router.post('/youtube-attempts/{attempt_id}/schedule/cancel')
def cancel_youtube_schedule(attempt_id: str):
    from backend import publishing_scheduler
    try: return publishing_scheduler.cancel(attempt_id)
    except publishing_scheduler.ScheduleError: raise HTTPException(409, 'Schedule cannot be cancelled') from None


def channel_or_404(channel):
    result = channel_registry.get(channel)
    if result is None: raise HTTPException(404, 'Channel not found')
    return result


@router.get('/pause')
def global_pause():
    from backend.publishing_policy import pause_status
    return pause_status()


@router.put('/pause')
def set_global_pause(request: PauseRequest):
    from backend.publishing_policy import set_pause
    return set_pause(request.paused)


@router.get('/channels/{channel}/pause')
def channel_pause(channel: str):
    from backend.publishing_policy import pause_status
    channel_or_404(channel)
    return pause_status(channel)


@router.put('/channels/{channel}/pause')
def set_channel_pause(channel: str, request: PauseRequest):
    from backend.publishing_policy import set_pause
    channel_or_404(channel)
    return set_pause(request.paused,channel)


@router.get('/channels/{channel}/settings')
def get_settings(channel: str):
    channel_or_404(channel)
    return publishing.settings_for(channel)


@router.put('/channels/{channel}/settings')
def put_settings(channel: str, request: SettingsUpdate):
    current = channel_or_404(channel)
    required = current.get('publication_audience_required')
    if required and request.settings.audience_classification not in ('unset', required):
        raise HTTPException(422, 'Channel audience policy does not match')
    try: return publishing.save_settings(channel, request.settings, request.expected_revision, request.automatic_consent,request.facebook_automatic_consent,request.remote_fallback_consent)
    except publishing.RevisionConflict: raise HTTPException(409, 'Settings revision conflict') from None
    except publishing.ConfigurationError as exc: raise HTTPException(422, str(exc)) from None


@router.post('/channels/{channel}/schedule-preview')
def schedule_preview(channel: str, request: SchedulePreview):
    channel_or_404(channel)
    if request.current.utcoffset() is None or any(value.utcoffset() is None for value in request.occupied):
        raise HTTPException(422, 'Timestamps require a time zone')
    config = publishing.settings_for(channel)
    slot = publishing.choose_time(publishing.PublishingSettings.model_validate({k: v for k, v in config.items() if k != 'revision'}), request.current, request.occupied)
    return {'scheduled_at': slot.isoformat() if slot else None, 'basis': 'cold_start_heuristic', 'measured_data': False}


@router.get('/publications')
def publications():
    from backend import publishing_scheduler,manual_reminders
    publishing.initialize()
    publishing_scheduler.initialize()
    manual_reminders.initialize()
    with connect() as db:
        rows = db.execute('''SELECT id,channel_id,project_id,platform,account_id,artifact_hash,
            configuration_revision,publication_revision,state,created_at,updated_at,metadata,metadata_revision,
            recommended_at,recommendation_timezone,rationale,media_report,analysis_state,metadata_source,published_at,public_url,remote_id,remote_scheduled_at,
            (SELECT s.scheduled_at FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_scheduled_at,
            (SELECT s.state FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_schedule_state,
            (SELECT r.due_at FROM manual_publication_reminders r WHERE r.publication_id=publications.id AND r.state='pending') AS manual_reminder_at
            FROM publications ORDER BY created_at DESC,id''').fetchall()
    return [publication_view(row) for row in rows]


def publication_view(row):
    result = dict(row)
    result['metadata'] = json.loads(result['metadata']) if result['metadata'] else None
    result['media_report'] = json.loads(result['media_report']) if result['media_report'] else None
    return result


@router.get('/publications/{publication_id}')
def publication_details(publication_id: str):
    from backend import publishing_scheduler,manual_reminders
    publishing.initialize()
    publishing_scheduler.initialize()
    manual_reminders.initialize()
    with connect() as db:
        row = db.execute('''SELECT id,channel_id,project_id,platform,account_id,artifact_hash,
            configuration_revision,publication_revision,state,created_at,updated_at,metadata,metadata_revision,
            recommended_at,recommendation_timezone,rationale,media_report,analysis_state,metadata_source,published_at,public_url,remote_id,remote_scheduled_at,
            (SELECT s.scheduled_at FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_scheduled_at,
            (SELECT s.state FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_schedule_state,
            (SELECT r.due_at FROM manual_publication_reminders r WHERE r.publication_id=publications.id AND r.state='pending') AS manual_reminder_at
            FROM publications WHERE id=?''', (publication_id,)).fetchone()
    if not row: raise HTTPException(404, 'Publication not found')
    return publication_view(row)


@router.get('/publications/{publication_id}/youtube-attempt')
def youtube_attempt(publication_id: str):
    from backend import youtube_upload_state, youtube_status_monitor, youtube_automatic
    youtube_automatic.initialize()
    attempt = youtube_upload_state.for_publication(publication_id)
    with connect() as db:
        plan=db.execute('''SELECT recommendation_basis AS basis,analytics_sample AS sample_size,
            analytics_from AS measured_from,analytics_to AS measured_to FROM youtube_automatic_queue
            WHERE publication_id=?''',(publication_id,)).fetchone()
    return {'attempt':attempt, 'history':youtube_upload_state.history(attempt['id']) if attempt else [],
            'monitor':youtube_status_monitor.get(attempt['id']) if attempt else None,
            'automatic':dict(plan) if plan else None}


@router.put('/youtube-attempts/{attempt_id}/remote-schedule')
def change_youtube_remote_schedule(attempt_id: str, request: RemoteScheduleRequest):
    from backend import youtube_remote_schedule
    try:
        return youtube_remote_schedule.change(attempt_id, request.expected_at, request.new_at, request.confirmed)
    except (ValueError, LookupError):
        raise HTTPException(409, 'Remote schedule requires review; verify YouTube Studio') from None


@router.post('/publications/{publication_id}/youtube-approval', status_code=201)
def approve_youtube(publication_id: str, request: YouTubeApproval):
    from backend import youtube_upload_service, youtube_upload_state, publishing_policy
    try: return youtube_upload_service.approve(publication_id,**request.model_dump())
    except (youtube_upload_state.AttemptConflict,publishing_policy.PolicyError):
        raise HTTPException(409, 'Publication or authorization requires review') from None


@router.post('/youtube-attempts/{attempt_id}/{action}')
def youtube_attempt_action(attempt_id: str, action: Literal['start','send-next','reconcile','check-publication']):
    from backend import youtube_upload_service, youtube_upload_state, publishing_policy, credential_vault, publishing_scheduler
    from backend.publishing_adapters import PublishingError
    actions={'start':youtube_upload_service.start,'send-next':youtube_upload_service.send_next,'reconcile':youtube_upload_service.reconcile,'check-publication':youtube_upload_service.check_publication}
    try: return actions[action](attempt_id)
    except (youtube_upload_state.AttemptConflict,publishing_policy.PolicyError,publishing_scheduler.ScheduleError,credential_vault.VaultError,PublishingError):
        raise HTTPException(409, 'Upload action requires review; check its current state') from None


@router.put('/publications/{publication_id}/metadata')
def update_metadata(publication_id: str, request: MetadataUpdate):
    publishing.initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT state,metadata_revision FROM publications WHERE id=?', (publication_id,)).fetchone()
        if not row: raise HTTPException(404, 'Publication not found')
        if row['metadata_revision'] != request.expected_revision: raise HTTPException(409, 'Metadata revision conflict')
        if row['state'] not in ('pending_analysis', 'preparing', 'awaiting_authorization', 'awaiting_user_approval', 'manual_action_required'):
            raise HTTPException(409, 'Metadata cannot be edited in this state')
        metadata = request.model_dump(exclude={'expected_revision'})
        db.execute("UPDATE publications SET metadata=?,metadata_revision=metadata_revision+1,updated_at=?,metadata_source='user',analysis_state='skipped' WHERE id=?",
                   (json.dumps(metadata, ensure_ascii=False), publishing.now(), publication_id))
    return publication_details(publication_id)


@router.get('/publications/{publication_id}/media')
def publication_media(publication_id: str):
    path=_verified_media_path(publication_id)
    return FileResponse(path, media_type='video/mp4', filename=path.name, content_disposition_type='inline')


@router.get('/publications/{publication_id}/download')
def publication_download(publication_id:str):
    path=_verified_media_path(publication_id)
    return FileResponse(path,media_type='video/mp4',filename=path.name,content_disposition_type='attachment')


@router.get('/publications/{publication_id}/download-derivative')
def publication_derivative_download(publication_id:str):
    from backend import manual_derivatives
    try:path=manual_derivatives.verified_path(publication_id)
    except (ValueError,OSError):raise HTTPException(409,'Derivative unavailable or integrity changed') from None
    return FileResponse(path,media_type='video/mp4',filename=path.name,content_disposition_type='attachment')


def _verified_media_path(publication_id):
    from backend.adapters.projects import project_path, media_path
    publishing.initialize()
    with connect() as db:
        row = db.execute('SELECT channel_id,project_id,artifact_path,artifact_hash FROM publications WHERE id=?', (publication_id,)).fetchone()
    if not row: raise HTTPException(404, 'Publication not found')
    path = media_path(project_path(row['channel_id'], row['project_id']), row['artifact_path'])
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''): digest.update(chunk)
    if not secrets.compare_digest(digest.hexdigest(), row['artifact_hash']):
        raise HTTPException(409, 'Artifact integrity verification failed')
    return path


@router.post('/publications/{publication_id}/validate-media')
def validate_media(publication_id: str):
    from backend import publishing_media
    publishing.initialize()
    try: return publishing_media.inspect(publication_id)
    except LookupError: raise HTTPException(404, 'Publication not found') from None
    except publishing_media.MediaValidationError: raise HTTPException(409, 'Artifact integrity verification failed') from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(422, 'Media inspection could not be completed') from None


@router.get('/publications/{publication_id}/manual-media')
def manual_media_status(publication_id: str):
    from backend import manual_media
    publishing.initialize()
    with connect() as db:
        row=db.execute('SELECT platform FROM publications WHERE id=?',(publication_id,)).fetchone()
    if not row:raise HTTPException(404,'Publication not found')
    if row['platform']!='tiktok':raise HTTPException(409,'Not a manual TikTok preparation')
    return {'inspection':manual_media.get(publication_id)}


@router.get('/publications/{publication_id}/metrics',response_model=list[MetricObservation])
def publication_metrics(publication_id: str):
    from backend import publishing_metrics
    publishing_metrics.purge()
    with connect() as db:
        if not db.execute('SELECT 1 FROM publications WHERE id=?',(publication_id,)).fetchone():
            raise HTTPException(404,'Publication not found')
        rows=db.execute('''SELECT platform,account_id,remote_id,metric,definition,value,measured_at
            FROM publication_metric_observations WHERE publication_id=? ORDER BY measured_at DESC,metric LIMIT 300''',
            (publication_id,)).fetchall()
    return [dict(row) for row in rows]


@router.get('/notifications')
def notification_history(limit: int = 100):
    if limit < 1 or limit > 500: raise HTTPException(422, 'Invalid limit')
    return notifications.history(limit)


@router.get('/notification-preferences')
def notification_preferences(): return notifications.preferences()


@router.put('/notification-preferences')
def update_notification_preferences(request: NotificationPreferences):
    try: return notifications.set_telegram_enabled(request.telegram_enabled)
    except ValueError: raise HTTPException(409, 'A verified Telegram recipient is required') from None
