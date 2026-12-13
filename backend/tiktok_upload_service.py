"""Guarded, explicit TikTok inbox draft uploads and status reconciliation."""
import hashlib
import json
import math
import secrets

from backend import credential_vault, notifications, publishing, publishing_policy, tiktok_auth
from backend import tiktok_upload_state, youtube_upload_state
from backend.adapters.projects import media_path, project_path
from backend.events import now
from backend.persistence import connect
from backend.publishing_adapters import OutcomeUnknown, PublishingError
from backend.tiktok_adapter import TikTokAdapter

CHUNK=10*1024*1024
MIN_FILE=5*1024*1024
REQUIRED_CHECKS=('decode','video_audio','api_container','api_codec','api_frame_rate','api_dimensions','api_duration','api_size')

_APPROVAL_MESSAGES={
    'Explicit approval is required':'Confirma expl\u00edcitamente el env\u00edo del borrador a TikTok.',
    'Publication or authorization requires review':'La cuenta, el video o la configuraci\u00f3n de TikTok cambiaron. Vincula la cuenta de nuevo y autoriza.',
    'TikTok destination is disabled':'Habilita TikTok y selecciona la cuenta de destino en Canales - Publicaci\u00f3n.',
    'TikTok destination is not enabled':'Habilita TikTok y selecciona la cuenta de destino en Canales - Publicaci\u00f3n.',
    'TikTok permissions changed':'Vuelve a conectar TikTok y concede video.upload.',
    'TikTok permissions are incomplete':'Vuelve a conectar TikTok y concede video.upload.',
    'TikTok media verification requires review':'La verificaci\u00f3n del video no est\u00e1 completa o fall\u00f3. Usa Verificar video antes de crear el borrador.',
    'Destination or authorization changed':'La configuraci\u00f3n de publicaci\u00f3n cambi\u00f3. Vuelve a autorizar este borrador con la cuenta actual.',
    'Approved media changed':'El archivo aprobado cambi\u00f3. Vuelve a preparar y autorizar el borrador.',
    'Metadata requires review':'El t\u00edtulo, la descripci\u00f3n o los hashtags necesitan revisi\u00f3n.',
    'TikTok writing is paused or requires review':'La escritura de TikTok est\u00e1 pausada o requiere revisi\u00f3n. Revisa Canales - Publicaci\u00f3n.',
}


def approval_error(exc):
    return _APPROVAL_MESSAGES.get(str(exc),'No se pudo crear el borrador de TikTok. Revisa la cuenta, los permisos y la verificaci\u00f3n del video.')


def _metadata(row):
    try:value=json.loads(row['metadata'] or '{}')
    except (TypeError,ValueError):raise tiktok_upload_state.TikTokUploadError('Metadata requires review') from None
    if (not isinstance(value,dict) or not isinstance(value.get('title'),str) or not value['title'].strip()
        or not isinstance(value.get('description',''),str) or not isinstance(value.get('hashtags',[]),list)):
        raise tiktok_upload_state.TikTokUploadError('Metadata requires review')
    return {'title':value['title'][:100],'description':value.get('description','')[:5000],
            'hashtags':[item for item in value.get('hashtags',[]) if isinstance(item,str)][:30]}


def _digest(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def _asset(row):
    from backend import manual_derivatives
    root=project_path(row['channel_id'],row['project_id']);derivative=manual_derivatives.get(row['id'])
    if derivative and derivative['state']=='ready':
        path=manual_derivatives.verified_path(row['id']);digest=derivative['artifact_hash']
        report=derivative['report'] or {};relative=derivative['relative_path']
    else:
        path=media_path(root,row['artifact_path'])
        if not secrets.compare_digest(_digest(path),row['artifact_hash']):raise ValueError('Source integrity changed')
        digest=row['artifact_hash'];relative=row['artifact_path'];report=json.loads(row['media_report'] or '{}')
    checks={item.get('code'):item.get('status') for item in report.get('checks',[]) if isinstance(item,dict)}
    if report.get('artifact_hash')!=digest or any(checks.get(code)!='pass' for code in REQUIRED_CHECKS):
        raise tiktok_upload_state.TikTokUploadError('TikTok media verification requires review')
    return path,digest,relative,report


def _publication(publication_id):
    publishing.initialize();tiktok_auth.initialize()
    with connect() as db:
        return db.execute('''SELECT p.*,s.revision AS settings_revision,s.settings,c.revision AS current_revision,
            c.archived,ta.revision AS app_revision,a.app_revision AS account_app_revision,a.scopes,a.state AS account_state
            FROM publications p LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id
            LEFT JOIN channels c ON c.id=p.channel_id
            LEFT JOIN tiktok_accounts a ON a.open_id=p.account_id
            LEFT JOIN tiktok_apps ta ON ta.environment=a.environment WHERE p.id=?''',(publication_id,)).fetchone()


def approve(publication_id,*,account_id,artifact_hash,metadata_revision,configuration_revision,confirmed):
    if confirmed is not True:raise tiktok_upload_state.TikTokUploadError('Explicit approval is required')
    with publishing_policy.operation_lock:
        row=_publication(publication_id)
        if (not row or row['platform']!='tiktok' or row['state']!='manual_action_required'
            or row['account_id']!=account_id or row['artifact_hash']!=artifact_hash
            or row['metadata_revision']!=metadata_revision or row['configuration_revision']!=configuration_revision
            or row['settings_revision']!=configuration_revision or row['account_state']!='connected'
            or row['app_revision']!=row['account_app_revision']):
            raise tiktok_upload_state.TikTokUploadError('Publication or authorization requires review')
        settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        destination=settings.platforms['tiktok']
        if not settings.enabled or not destination.enabled or destination.account_id!=account_id:
            raise tiktok_upload_state.TikTokUploadError('TikTok destination is not enabled')
        scopes=set(json.loads(row['scopes'] or '[]'))
        if tiktok_auth.UPLOAD_SCOPE not in scopes or 'user.info.basic' not in scopes:
            raise tiktok_upload_state.TikTokUploadError('TikTok permissions are incomplete')
        path,upload_hash,relative,report=_asset(row);size=path.stat().st_size
        metadata=_metadata(row)
        if size<MIN_FILE:chunk=size;chunks=1
        else:
            chunk=min(size,CHUNK);chunks=math.ceil(size/chunk)
        if chunks>1000:raise tiktok_upload_state.TikTokUploadError('TikTok chunk limit exceeded')
        return tiktok_upload_state.create(publication_id=publication_id,account_id=account_id,
            artifact_hash=artifact_hash,source_hash=row['artifact_hash'],upload_path=relative,upload_hash=upload_hash,
            metadata_revision=metadata_revision,metadata_snapshot=metadata,configuration_revision=configuration_revision,
            total_bytes=size,chunk_size=chunk,total_chunks=chunks)


def _guard(attempt,write):
    row=_publication(attempt['publication_id'])
    if (not row or row['channel_id'] is None or row['platform']!='tiktok' or row['artifact_hash']!=attempt['source_hash']
        or row['account_id']!=attempt['account_id'] or row['configuration_revision']!=attempt['configuration_revision']
        or row['settings_revision']!=attempt['configuration_revision'] or row['archived']
        or row['account_state']!='connected'
        or row['app_revision']!=row['account_app_revision']):
        raise tiktok_upload_state.TikTokUploadError('Destination or authorization changed')
    settings=publishing.PublishingSettings.model_validate_json(row['settings'])
    destination=settings.platforms['tiktok']
    if not settings.enabled or not destination.enabled or destination.account_id!=attempt['account_id']:
        raise tiktok_upload_state.TikTokUploadError('TikTok destination is disabled')
    if not {'user.info.basic',tiktok_auth.UPLOAD_SCOPE}.issubset(set(json.loads(row['scopes'] or '[]'))):
        raise tiktok_upload_state.TikTokUploadError('TikTok permissions changed')
    if write:
        pauses=publishing_policy.pause_status(row['channel_id'])
        if pauses['global_paused'] or pauses['channel_paused'] or row['state'] not in ('manual_action_required','processing'):
            raise tiktok_upload_state.TikTokUploadError('TikTok writing is paused or requires review')
    path,upload_hash,relative,report=_asset(row)
    raw=tiktok_upload_state.raw(attempt['id'])
    if not raw or raw['upload_path']!=relative or raw['upload_hash']!=upload_hash or path.stat().st_size!=raw['total_bytes']:
        raise tiktok_upload_state.TikTokUploadError('Approved media changed')
    return row,path


def _notify(publication_id,kind,message,suffix):
    notifications.initialize()
    with connect() as db:
        notifications.add_publication_event(db,publication_id,kind,message,f'tiktok-{suffix}:{publication_id}')


def start(attempt_id):
    with publishing_policy.operation_lock:
        attempt=tiktok_upload_state.internal(attempt_id)
        if not attempt:raise tiktok_upload_state.TikTokUploadError('TikTok attempt not found')
        row,path=_guard(attempt,True)
        tiktok_upload_state.transition(attempt_id,('reserved',), 'starting')
        adapter=TikTokAdapter()
        try:
            token=tiktok_auth.access_token(attempt['account_id'])
            session=adapter.initialize_upload(token,attempt['total_bytes'],attempt['chunk_size'],attempt['total_chunks'])
            return tiktok_upload_state.transition(attempt_id,('starting',),'session_ready',session=session.upload_url,
                publish_id=session.publish_id)
        except OutcomeUnknown as exc:
            tiktok_upload_state.transition(attempt_id,('starting',),'outcome_unknown',reason='start_unknown')
            _notify(attempt['publication_id'],'outcome_unknown','TikTok no confirmó el inicio de la carga. No se reintentará automáticamente.','start-unknown')
            raise tiktok_upload_state.TikTokUploadError('TikTok upload start is uncertain') from exc
        except Exception as exc:
            try:tiktok_upload_state.transition(attempt_id,('starting',),'failed',reason='start_failed')
            except tiktok_upload_state.TikTokUploadError:pass
            _notify(attempt['publication_id'],'failed','TikTok no inició el borrador. Revisa la cuenta, los permisos y el video.','start-failed')
            if isinstance(exc,(PublishingError,ValueError)):raise tiktok_upload_state.TikTokUploadError('TikTok upload start failed') from exc
            raise


def send_next(attempt_id):
    with publishing_policy.operation_lock:
        attempt=tiktok_upload_state.internal(attempt_id)
        if not attempt or attempt['state'] not in ('session_ready','transferring'):
            raise tiktok_upload_state.TikTokUploadError('TikTok upload is not ready for a chunk')
        row,path=_guard(attempt,True)
        if not secrets.compare_digest(_digest(path),attempt['upload_hash']):raise tiktok_upload_state.TikTokUploadError('Upload media changed')
        start_offset=attempt['offset'];end=min(start_offset+attempt['chunk_size'],attempt['total_bytes'])
        if end<=start_offset:raise tiktok_upload_state.TikTokUploadError('TikTok upload is already complete')
        tiktok_upload_state.transition(attempt_id,(attempt['state'],),'sending_chunk')
        adapter=TikTokAdapter()
        try:
            with path.open('rb') as source:
                source.seek(start_offset);data=source.read(end-start_offset)
            if len(data)!=end-start_offset:raise ValueError('Media changed during upload')
            adapter.transfer_chunk(tiktok_upload_state.session(attempt_id),data,start_offset,end,attempt['total_bytes'])
            state='awaiting_status' if end==attempt['total_bytes'] else 'transferring'
            return tiktok_upload_state.transition(attempt_id,('sending_chunk',),state,offset=end)
        except OutcomeUnknown as exc:
            tiktok_upload_state.transition(attempt_id,('sending_chunk',),'outcome_unknown',reason='chunk_unknown',offset=start_offset)
            _notify(attempt['publication_id'],'outcome_unknown','TikTok no confirmó un bloque de la carga. No se repetirá automáticamente.','chunk-unknown')
            raise tiktok_upload_state.TikTokUploadError('TikTok chunk outcome is uncertain') from exc
        except Exception as exc:
            try:tiktok_upload_state.transition(attempt_id,('sending_chunk',),'failed',reason='chunk_failed',offset=start_offset)
            except tiktok_upload_state.TikTokUploadError:pass
            _notify(attempt['publication_id'],'failed','TikTok rechazó la carga. Revisa el video y los permisos.','chunk-failed')
            raise tiktok_upload_state.TikTokUploadError('TikTok chunk failed') from exc


def check_status(attempt_id):
    with publishing_policy.operation_lock:
        attempt=tiktok_upload_state.internal(attempt_id)
        if not attempt or attempt['state'] not in ('awaiting_status','processing','awaiting_user'):
            raise tiktok_upload_state.TikTokUploadError('TikTok status is not available')
        row,_=_guard(attempt,False)
        previous=attempt['state'];tiktok_upload_state.transition(attempt_id,(previous,),'checking_status')
        try:
            result=TikTokAdapter().fetch_status(tiktok_auth.access_token(attempt['account_id']),attempt['publish_id'])
        except Exception as exc:
            tiktok_upload_state.transition(attempt_id,('checking_status',),previous,reason='status_retry')
            raise tiktok_upload_state.TikTokUploadError('TikTok status could not be checked') from exc
        status=result['status']
        if status=='PROCESSING_UPLOAD':
            next_state='processing';publication_state='processing'
        elif status=='SEND_TO_USER_INBOX':
            next_state='awaiting_user';publication_state='manual_action_required'
        elif status=='PUBLISH_COMPLETE':
            next_state='published';publication_state='published'
        else:
            next_state='failed';publication_state='failed'
        result_state=tiktok_upload_state.transition(attempt_id,('checking_status',),next_state,
            reason=(str(result.get('fail_reason') or 'tiktok_failed')[:300] if status=='FAILED' else None))
        with connect() as db:
            db.execute('''UPDATE publications SET state=?,remote_id=?,published_at=?,updated_at=? WHERE id=?''',
                (publication_state,attempt['publish_id'],now() if status=='PUBLISH_COMPLETE' else None,now(),attempt['publication_id']))
        if status=='SEND_TO_USER_INBOX':
            _notify(attempt['publication_id'],'awaiting_user','TikTok recibió el borrador. La publicación aún no está confirmada: complétala en TikTok.','inbox')
        elif status=='PUBLISH_COMPLETE':
            _notify(attempt['publication_id'],'published','TikTok confirmó la publicación completa.','published')
        elif status=='FAILED':
            _notify(attempt['publication_id'],'failed','TikTok informó que la carga del borrador falló.','status-failed')
        return result_state


def cancel(attempt_id):
    with publishing_policy.operation_lock:
        return tiktok_upload_state.transition(attempt_id,('reserved',),'cancelled',reason='cancelled_by_user')


def recover():
    tiktok_upload_state.recover()
