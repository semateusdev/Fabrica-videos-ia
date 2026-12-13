"""Durable explicit Facebook Reel attempts; unknown writes are never replayed."""
import json
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from backend import credential_vault, facebook_auth, notifications, publishing, publishing_policy as policy
from backend.adapters.projects import media_path, project_path
from backend.events import now
from backend.facebook_reels_adapter import FacebookReelsAdapter
from backend.persistence import connect
from backend.publishing_adapters import PublishingError
from backend.publishing_media import digest_file, facebook_reels_ready


class ReelError(ValueError): pass


_APPROVAL_MESSAGES = (
    ('Scheduled time is outside Meta limits',
     'La fecha debe estar entre 10 minutos y 29 dias en el futuro.'),
    ('Scheduled time conflicts with channel restrictions',
     'La fecha debe estar dentro de las ventanas horarias y el intervalo permitido del canal.'),
    ('Media requires review',
     'La verificacion del video no esta completa o el archivo no cumple los requisitos de Facebook Reels.'),
    ('Video integrity changed', 'El archivo exportado cambio o no coincide con la verificacion.'),
    ('Metadata requires review', 'Revisa el titulo, la descripcion y los hashtags antes de autorizar.'),
    ('Caption is too long', 'La descripcion con hashtags supera el limite de Facebook.'),
    ('Publication changed', 'La publicacion cambio; actualiza la vista y autoriza de nuevo.'),
    ('Publication or destination changed', 'El destino o el video cambiaron; actualiza la vista.'),
    ('Page requires authorization', 'La pagina requiere autorizacion; vuelve a conectar Facebook.'),
    ('Page is not enabled', 'La pagina no esta habilitada como destino en la configuracion del canal.'),
    ('Attempt already exists', 'Ya existe un intento para esta publicacion.'),
    ('Explicit approval is required', 'Confirma explicitamente la autorizacion.'),
    ('Publishing is paused', 'Las publicaciones estan en pausa.'),
    ('Channel configuration changed', 'La configuracion del canal cambio; actualiza la vista y autoriza de nuevo.'),
    ('Destination is disabled', 'Facebook no esta habilitado como destino en la configuracion del canal.'),
    ('Automatic Page authorization changed', 'La autorizacion automatica de la pagina cambio; revisa la configuracion del canal.'),
    ('Stored publication time requires review', 'Hay una publicacion anterior con una fecha invalida; revisa las programadas.'),
    ('Invalid publication state', 'El estado de publicacion no permite programar en Facebook.'),
    ('Page permissions changed', 'Meta retiro permisos de la pagina; vuelve a conectar Facebook.'),
    ('Page access changed', 'El acceso a la pagina cambio; vuelve a conectar Facebook.'),
    ('Page task or identity changed', 'La identidad o las tareas de la pagina cambiaron; vuelve a conectar Facebook.'),
    ('Meta Page identity did not match', 'Meta no pudo confirmar la identidad de la pagina; vuelve a conectar Facebook.'),
    ('Page authorization is unavailable', 'La autorizacion de la pagina no esta disponible; vuelve a conectar Facebook.'),
    ('Meta App credentials are unavailable', 'Faltan las credenciales de la aplicacion de Meta para esta pagina.'),
    ('The Page access token has expired', 'El token de la pagina expiro; vuelve a conectar Facebook.'),
    ('Meta data access has expired', 'El acceso a datos de Meta expiro; vuelve a conectar Facebook.'),
    ('Meta request failed', 'Meta no respondio; reintenta en unos minutos.'),
    ('Meta could not verify this request', 'Meta no pudo verificar la solicitud; reintenta en unos minutos.'),
    ('Meta outcome is uncertain', 'Meta no confirmo el resultado; revisa el intento antes de reintentar.'),
)

APPROVAL_FALLBACK = 'Revisa la pagina, sus permisos, la fecha y la verificacion del video.'


def approval_error(exc):
    text = str(exc)
    for prefix, message in _APPROVAL_MESSAGES:
        if text.startswith(prefix):
            return message
    return APPROVAL_FALLBACK


def initialize():
    publishing.initialize();facebook_auth.initialize();policy.initialize();notifications.initialize()
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS facebook_reel_attempts (
          id TEXT PRIMARY KEY,publication_id TEXT NOT NULL UNIQUE,account_id TEXT NOT NULL,artifact_hash TEXT NOT NULL,
          metadata_revision INTEGER NOT NULL,configuration_revision INTEGER NOT NULL,metadata_snapshot TEXT NOT NULL,
          total_bytes INTEGER NOT NULL,offset INTEGER NOT NULL DEFAULT 0,video_id TEXT,upload_cipher BLOB,
          state TEXT NOT NULL,unknown_phase TEXT,finish_started_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_reel_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,attempt_id TEXT NOT NULL,from_state TEXT,to_state TEXT NOT NULL,occurred_at TEXT NOT NULL);
          CREATE TRIGGER IF NOT EXISTS facebook_reel_created AFTER INSERT ON facebook_reel_attempts BEGIN
          INSERT INTO facebook_reel_events(attempt_id,from_state,to_state,occurred_at) VALUES(NEW.id,NULL,NEW.state,NEW.updated_at); END;
          CREATE TRIGGER IF NOT EXISTS facebook_reel_changed AFTER UPDATE OF state ON facebook_reel_attempts WHEN OLD.state!=NEW.state BEGIN
          INSERT INTO facebook_reel_events(attempt_id,from_state,to_state,occurred_at) VALUES(NEW.id,OLD.state,NEW.state,NEW.updated_at); END;''')


def get(attempt_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT id,publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,
            total_bytes,offset,video_id,state,unknown_phase,created_at,updated_at FROM facebook_reel_attempts WHERE id=?''',(attempt_id,)).fetchone()
    return dict(row) if row else None


def for_publication(publication_id):
    initialize()
    with connect() as db: row=db.execute('SELECT id FROM facebook_reel_attempts WHERE publication_id=?',(publication_id,)).fetchone()
    return get(row['id']) if row else None


def _snapshot(attempt_id):
    with connect() as db:
        row=db.execute('''SELECT a.*,p.channel_id,p.project_id,p.artifact_path,p.state AS publication_state,
            p.account_id AS destination,p.artifact_hash AS current_hash,p.metadata_revision AS current_revision,
            p.configuration_revision AS current_config,p.media_report,s.settings,s.revision AS settings_revision,c.archived
            FROM facebook_reel_attempts a JOIN publications p ON p.id=a.publication_id
            LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id LEFT JOIN channels c ON c.id=p.channel_id WHERE a.id=?''',(attempt_id,)).fetchone()
    if not row: raise ReelError('Attempt not found')
    return dict(row)


def _path(row):
    path=media_path(project_path(row['channel_id'],row['project_id']),row['artifact_path'])
    if path.stat().st_size!=row['total_bytes'] or not secrets.compare_digest(digest_file(path),row['artifact_hash']):
        raise ReelError('Video integrity changed')
    return path


def _occupied(db,account_id,exclude=None):
    rows=db.execute('''SELECT a.state,a.video_id,a.offset,a.upload_cipher,a.metadata_snapshot,
        a.finish_started_at,p.state AS publication_state,p.published_at,p.updated_at AS publication_updated_at
        FROM facebook_reel_attempts a
        LEFT JOIN publications p ON p.id=a.publication_id
        WHERE a.account_id=? AND a.id!=? AND a.state NOT IN ('failed','cancelled')''',(account_id,exclude or '')).fetchall()
    result=[]
    for row in rows:
        # A reservation that never contacted Meta occupies no real slot. It is
        # released automatically when its publication is reprogrammed.
        if (row['state']=='reserved' and not row['video_id'] and not row['offset']
                and not row['upload_cipher'] and row['publication_state']=='scheduled_local'):
            continue
        metadata=json.loads(row['metadata_snapshot'])
        if row['publication_state']=='published':
            value=row['published_at'] or row['publication_updated_at']
            instant=datetime.fromisoformat(value.replace('Z','+00:00'))
            if instant.utcoffset() is None:raise ReelError('Stored publication time requires review')
            result.append(instant.astimezone(timezone.utc))
        elif metadata['video_state']=='SCHEDULED' and metadata.get('scheduled_publish_time') is not None:
            result.append(datetime.fromtimestamp(metadata['scheduled_publish_time'],timezone.utc))
        elif metadata['video_state']=='PUBLISHED' and row['finish_started_at']:
            result.append(datetime.fromisoformat(row['finish_started_at']))
    return result


def _page_token(row,write):
    if (row['account_id']!=row['destination'] or row['artifact_hash']!=row['current_hash']
        or row['metadata_revision']!=row['current_revision'] or row['configuration_revision']!=row['current_config']):
        raise ReelError('Publication or destination changed')
    if write:
        pause=policy.pause_status(row['channel_id'])
        if pause['global_paused'] or pause['channel_paused']: raise ReelError('Publishing is paused')
        if row['archived'] is None or row['archived'] or row['settings_revision']!=row['configuration_revision']:
            raise ReelError('Channel configuration changed')
        settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        target=settings.platforms['facebook']
        if not settings.enabled or not target.enabled or target.account_id!=row['account_id']: raise ReelError('Destination is disabled')
        with connect() as db:
            marker=db.execute('SELECT * FROM facebook_auto_attempts WHERE attempt_id=?',(row['id'],)).fetchone()
            authorization=db.execute('SELECT * FROM facebook_auto_authorizations WHERE channel_id=?',(row['channel_id'],)).fetchone() if marker else None
        if marker and (marker['channel_id']!=row['channel_id'] or not authorization
            or marker['configuration_revision']!=row['configuration_revision'] or authorization['configuration_revision']!=row['configuration_revision']
            or marker['account_id']!=row['account_id'] or authorization['account_id']!=row['account_id']):
            raise ReelError('Automatic Page authorization changed')
        report=json.loads(row['media_report'] or '{}');checks={c['code']:c['status'] for c in report.get('checks',[])}
        if not facebook_reels_ready(report,row['artifact_hash']):
            raise ReelError('Media requires review')
    facebook_auth.validate(row['account_id'])
    with connect() as db:
        page=db.execute('SELECT state,token_cipher FROM facebook_pages WHERE page_id=?',(row['account_id'],)).fetchone()
    if not page or page['state']!='connected' or not page['token_cipher']: raise ReelError('Page requires authorization')
    return credential_vault.unprotect(page['token_cipher'])


@policy.serialize_operation
def approve(publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,is_ai_generated,video_state,scheduled_publish_time,confirmed,automatic_channel=None):
    if confirmed is not True or type(is_ai_generated) is not bool: raise ReelError('Explicit approval is required')
    if video_state not in ('PUBLISHED','SCHEDULED','DRAFT'): raise ReelError('Invalid publication state')
    current=datetime.now(timezone.utc)
    if video_state=='SCHEDULED':
        if (scheduled_publish_time is None or scheduled_publish_time.utcoffset() is None
            or not current+timedelta(minutes=10)<scheduled_publish_time.astimezone(timezone.utc)<current+timedelta(days=29)):
            raise ReelError('Scheduled time is outside Meta limits')
        scheduled=int(scheduled_publish_time.timestamp())
    else:
        if scheduled_publish_time is not None: raise ReelError('Unexpected schedule')
        scheduled=None
    initialize()
    with connect() as db:
        p=db.execute('''SELECT p.*,s.revision AS settings_revision,s.settings,c.archived FROM publications p
            LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id LEFT JOIN channels c ON c.id=p.channel_id WHERE p.id=?''',(publication_id,)).fetchone()
    if (not p or p['platform']!='facebook' or p['state'] not in ('awaiting_authorization','awaiting_user_approval')
        or p['account_id']!=account_id or p['artifact_hash']!=artifact_hash or p['metadata_revision']!=metadata_revision
        or p['configuration_revision']!=configuration_revision or p['settings_revision']!=configuration_revision
        or p['archived'] is None or p['archived'] or p['analysis_state'] in ('pending','running')):
        raise ReelError('Publication changed')
    settings=publishing.PublishingSettings.model_validate_json(p['settings']);target=settings.platforms['facebook']
    if not settings.enabled or not target.enabled or target.account_id!=account_id: raise ReelError('Page is not enabled')
    if scheduled is not None:
        slot=datetime.fromtimestamp(scheduled,timezone.utc)
        with connect() as db: occupied=_occupied(db,account_id)
        if slot>current+timedelta(days=settings.horizon_days) or publishing.choose_time(settings,slot,occupied)!=slot:
            raise ReelError('Scheduled time conflicts with channel restrictions')
    report=json.loads(p['media_report'] or '{}');checks={c['code']:c['status'] for c in report.get('checks',[])}
    if not facebook_reels_ready(report,artifact_hash):
        raise ReelError('Media requires review')
    metadata=json.loads(p['metadata'] or '{}');title=metadata.get('title');description=metadata.get('description');tags=metadata.get('hashtags')
    if (not isinstance(title,str) or not title.strip() or len(title)>100 or not isinstance(description,str) or len(description)>5000
        or not isinstance(tags,list) or len(tags)>30 or any(not isinstance(t,str) or not re.fullmatch(r'#[^\s#]{1,99}',t) for t in tags)):
        raise ReelError('Metadata requires review')
    facebook_auth.validate(account_id)
    with connect() as db: page=db.execute('SELECT state FROM facebook_pages WHERE page_id=?',(account_id,)).fetchone()
    if not page or page['state']!='connected': raise ReelError('Page requires authorization')
    path=media_path(project_path(p['channel_id'],p['project_id']),p['artifact_path']);size=path.stat().st_size
    if size<=0 or not secrets.compare_digest(digest_file(path),artifact_hash): raise ReelError('Video integrity changed')
    snapshot={'title':title,'description':description+(' '+ ' '.join(tags) if tags else ''),'is_ai_generated':is_ai_generated,
              'video_state':video_state,'scheduled_publish_time':scheduled,'source_metadata':metadata}
    if len(snapshot['description'])>5000: raise ReelError('Caption is too long')
    ident=uuid.uuid4().hex;stamp=now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current_row=db.execute('SELECT state,account_id,artifact_hash,metadata_revision,configuration_revision,analysis_state FROM publications WHERE id=?',(publication_id,)).fetchone()
        if (not current_row or current_row['state'] not in ('awaiting_authorization','awaiting_user_approval')
            or current_row['account_id']!=account_id or current_row['artifact_hash']!=artifact_hash
            or current_row['metadata_revision']!=metadata_revision or current_row['configuration_revision']!=configuration_revision
            or current_row['analysis_state'] in ('pending','running')): raise ReelError('Publication changed')
        if db.execute('SELECT 1 FROM facebook_reel_attempts WHERE publication_id=?',(publication_id,)).fetchone(): raise ReelError('Attempt already exists')
        if automatic_channel is not None:
            authorization=db.execute('''SELECT 1 FROM facebook_auto_authorizations WHERE channel_id=?
                AND configuration_revision=? AND account_id=?''',(automatic_channel,configuration_revision,account_id)).fetchone()
            if not authorization or p['channel_id']!=automatic_channel: raise ReelError('Automatic Page authorization changed')
        db.execute('''INSERT INTO facebook_reel_attempts(id,publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,
            metadata_snapshot,total_bytes,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,'reserved',?,?)''',
            (ident,publication_id,account_id,artifact_hash,metadata_revision,configuration_revision,json.dumps(snapshot,ensure_ascii=False),size,stamp,stamp))
        if automatic_channel is not None:
            db.execute('INSERT INTO facebook_auto_attempts VALUES(?,?,?,?)',(ident,automatic_channel,configuration_revision,account_id))
    return get(ident)


def _begin(row,expected,phase,publication_state):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current=db.execute('''SELECT state,account_id,artifact_hash,metadata_revision,configuration_revision FROM publications WHERE id=?''',(row['publication_id'],)).fetchone()
        valid_states=('awaiting_authorization','awaiting_user_approval') if expected=='reserved' else ('uploading',)
        if (not current or current['state'] not in valid_states or current['account_id']!=row['account_id']
            or current['artifact_hash']!=row['artifact_hash'] or current['metadata_revision']!=row['metadata_revision']
            or current['configuration_revision']!=row['configuration_revision']): raise ReelError('Publication changed')
        if phase=='finishing':
            cutoff=(datetime.now(timezone.utc)-timedelta(hours=24)).isoformat()
            count=db.execute('SELECT COUNT(*) FROM facebook_reel_attempts WHERE account_id=? AND finish_started_at>=?',(row['account_id'],cutoff)).fetchone()[0]
            if count>=30: raise ReelError('Meta Page publishing limit reached')
        changed=db.execute('''UPDATE facebook_reel_attempts SET state=?,unknown_phase=NULL,updated_at=?,
            finish_started_at=CASE WHEN ?='finishing' THEN ? ELSE finish_started_at END WHERE id=? AND state=?''',
            (phase,now(),phase,now(),row['id'],expected)).rowcount
        if not changed: raise ReelError('Attempt state changed')
        db.execute('UPDATE publications SET state=?,updated_at=? WHERE id=?',(publication_state,now(),row['publication_id']))


def _unknown(row,phase):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE facebook_reel_attempts SET state='outcome_unknown',unknown_phase=?,updated_at=? WHERE id=? AND state=?",(phase,now(),row['id'],phase))
        db.execute("UPDATE publications SET state='outcome_unknown',updated_at=? WHERE id=?",(now(),row['publication_id']))
        notifications.add_publication_event(db,row['publication_id'],'outcome_unknown',
            'No se confirmó la operación de Meta; revisa el intento antes de continuar.',f'facebook-unknown:{row["id"]}:{phase}')


@policy.serialize_operation
def action(attempt_id,kind,adapter=None,automatic=False):
    initialize();row=_snapshot(attempt_id);adapter=adapter or FacebookReelsAdapter()
    expected={'start':'reserved','upload':'session_ready','finish':'uploaded'}
    if kind in expected:
        if not automatic:
            with connect() as db:
                marker=db.execute('SELECT 1 FROM facebook_auto_attempts WHERE attempt_id=?',(attempt_id,)).fetchone()
                if marker:
                    queue=db.execute("SELECT state FROM facebook_automatic_queue WHERE publication_id=?",(row['publication_id'],)).fetchone()
                    if queue and queue['state'] in ('pending','working','ready','waiting'):
                        raise ReelError('Automatic Reel processing is active')
        if row['state']!=expected[kind]: raise ReelError('Attempt state changed')
        token=_page_token(row,True)
        if kind in ('start','upload'): path=_path(row)
        meta=json.loads(row['metadata_snapshot'])
        if kind=='finish' and meta['video_state']=='SCHEDULED':
            if not datetime.now(timezone.utc)+timedelta(minutes=10)<datetime.fromtimestamp(meta['scheduled_publish_time'],timezone.utc)<datetime.now(timezone.utc)+timedelta(days=29):
                raise ReelError('Scheduled time requires review')
        if kind=='finish' and meta['video_state'] in ('PUBLISHED','SCHEDULED'):
            settings=publishing.PublishingSettings.model_validate_json(row['settings'])
            candidate=datetime.fromtimestamp(meta['scheduled_publish_time'],timezone.utc) if meta['video_state']=='SCHEDULED' else datetime.now(timezone.utc)
            with connect() as db: occupied=_occupied(db,row['account_id'],row['id'])
            if publishing.choose_time(settings,candidate,occupied)!=candidate: raise ReelError('Channel timing restrictions require review')
        phase={'start':'starting','upload':'uploading','finish':'finishing'}[kind]
        _begin(row,expected[kind],phase,'uploading' if kind!='finish' else 'processing')
        try:
            if kind=='start':
                result=adapter.start(token,row['account_id']);cipher=credential_vault.protect(result['upload_url'])
                with connect() as db: db.execute("UPDATE facebook_reel_attempts SET video_id=?,upload_cipher=?,state='session_ready',updated_at=? WHERE id=? AND state='starting'",(result['video_id'],cipher,now(),attempt_id))
            elif kind=='upload':
                adapter.upload(token,credential_vault.unprotect(row['upload_cipher']),row['video_id'],path,row['offset'],row['total_bytes'])
                with connect() as db: db.execute("UPDATE facebook_reel_attempts SET offset=total_bytes,state='uploaded',updated_at=? WHERE id=? AND state='uploading'",(now(),attempt_id))
            else:
                adapter.finish(token,row['account_id'],row['video_id'],meta)
                with connect() as db: db.execute("UPDATE facebook_reel_attempts SET state='processing',updated_at=? WHERE id=? AND state='finishing'",(now(),attempt_id))
        except Exception:
            _unknown(row,phase);raise ReelError('Meta outcome is uncertain; reconcile before continuing') from None
        return get(attempt_id)
    if kind!='reconcile' or row['state'] not in ('outcome_unknown','processing','scheduled_remote') or not row['video_id']:
        raise ReelError('No status reconciliation is available')
    token=_page_token(row,False);result=adapter.status(token,row['video_id']);state=result['state']
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        meta=json.loads(row['metadata_snapshot'])
        if state=='scheduled_remote' and (meta['video_state']!='SCHEDULED' or type(result.get('publish_time')) is not int
                                          or result['publish_time']!=meta['scheduled_publish_time']): state='manual_action_required'
        if row['state']=='outcome_unknown' and row['unknown_phase']=='uploading' and state=='processing':
            offset=result.get('offset')
            if result.get('upload_state') in ('complete','completed'): offset=row['total_bytes']
            if type(offset) is int and row['offset']<=offset<=row['total_bytes']:
                state='uploaded' if offset==row['total_bytes'] else 'session_ready'
                db.execute('UPDATE facebook_reel_attempts SET offset=? WHERE id=?',(offset,attempt_id))
            else: state='outcome_unknown'
        elif row['state']=='outcome_unknown' and row['unknown_phase']=='finishing' and state=='processing': state='outcome_unknown'
        elif state=='processing' and row['state']=='outcome_unknown': state='outcome_unknown'
        db.execute('UPDATE facebook_reel_attempts SET state=?,updated_at=? WHERE id=?',(state,now(),attempt_id))
        pubstate={'session_ready':'uploading','uploaded':'uploading','draft':'awaiting_user_approval'}.get(state,state)
        remote_time=None
        if state in ('published','scheduled_remote') and type(result.get('publish_time')) is int:
            try: remote_time=datetime.fromtimestamp(result['publish_time'],timezone.utc).isoformat()
            except (OSError,OverflowError,ValueError): pass
        public_url=result.get('public_url') if state=='published' else None
        db.execute('UPDATE publications SET state=?,remote_id=?,updated_at=?,published_at=?,remote_scheduled_at=?,public_url=? WHERE id=?',
                   (pubstate,row['video_id'],now(),remote_time if state=='published' else None,
                    remote_time if state=='scheduled_remote' else None,public_url,row['publication_id']))
        if state=='published':
            notifications.add_publication_event(db,row['publication_id'],'published','Meta confirmó la publicación del Reel.',f'facebook-published:{attempt_id}')
        elif state=='failed':
            notifications.add_publication_event(db,row['publication_id'],'failed','Meta informó un fallo; revisa la página.',f'facebook-failed:{attempt_id}')
        elif state=='scheduled_remote':
            notifications.add_publication_event(db,row['publication_id'],'scheduled_remote',f'Meta confirmó el horario {remote_time}.',f'facebook-scheduled:{attempt_id}')
        elif state=='manual_action_required':
            notifications.add_publication_event(db,row['publication_id'],'manual_action_required','La hora de Meta no coincide con la aprobada; revisa la página.',f'facebook-schedule-mismatch:{attempt_id}')
    return get(attempt_id)


def recover():
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        interrupted=db.execute("SELECT id,publication_id,state FROM facebook_reel_attempts WHERE state IN ('starting','uploading','finishing')").fetchall()
        db.execute("""UPDATE publications SET state='outcome_unknown',updated_at=? WHERE id IN
            (SELECT publication_id FROM facebook_reel_attempts WHERE state IN ('starting','uploading','finishing'))""",(now(),))
        db.execute("UPDATE facebook_reel_attempts SET unknown_phase=state,state='outcome_unknown',updated_at=? WHERE state IN ('starting','uploading','finishing')",(now(),))
        for row in interrupted:
            notifications.add_publication_event(db,row['publication_id'],'outcome_unknown',
                'La operación de Meta se interrumpió; revisa el intento antes de continuar.',f'facebook-unknown:{row["id"]}:{row["state"]}')
