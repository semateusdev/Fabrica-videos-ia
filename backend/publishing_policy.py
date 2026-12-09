"""Persistent publication pause and exact-user-approval policy primitives."""
import hashlib
import json
import threading
from datetime import datetime, timezone
from functools import wraps
from backend.events import now
from backend.persistence import connect

operation_lock = threading.RLock()


def serialize_operation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with operation_lock:
            return function(*args, **kwargs)
    return wrapped


class PolicyError(ValueError):
    pass


def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS publishing_control (
          singleton INTEGER PRIMARY KEY CHECK(singleton=1), paused INTEGER NOT NULL CHECK(paused IN (0,1)), updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS publishing_channel_control (
          channel_id TEXT PRIMARY KEY, paused INTEGER NOT NULL CHECK(paused IN (0,1)), updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_upload_approvals (
          attempt_id TEXT PRIMARY KEY, publication_id TEXT NOT NULL, account_id TEXT NOT NULL,
          artifact_hash TEXT NOT NULL, metadata_revision INTEGER NOT NULL,
          configuration_revision INTEGER NOT NULL, metadata_digest TEXT NOT NULL, approved_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_auto_authorizations (
          channel_id TEXT PRIMARY KEY,configuration_revision INTEGER NOT NULL,account_id TEXT NOT NULL,authorized_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_auto_authorization_history (
          id INTEGER PRIMARY KEY AUTOINCREMENT,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,
          account_id TEXT NOT NULL,action TEXT NOT NULL,settings_snapshot TEXT,occurred_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_auto_attempts (
          attempt_id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,account_id TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_auto_authorizations (
          channel_id TEXT PRIMARY KEY,configuration_revision INTEGER NOT NULL,account_id TEXT NOT NULL,authorized_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_auto_authorization_history (
          id INTEGER PRIMARY KEY AUTOINCREMENT,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,
          account_id TEXT NOT NULL,action TEXT NOT NULL,settings_snapshot TEXT,occurred_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_auto_attempts (
          attempt_id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,account_id TEXT NOT NULL);''')
        db.execute('INSERT OR IGNORE INTO publishing_control VALUES(1,1,?)',(now(),))


def pause_status(channel=None):
    initialize()
    with connect() as db:
        global_row=db.execute('SELECT paused FROM publishing_control WHERE singleton=1').fetchone()
        row=db.execute('SELECT paused FROM publishing_channel_control WHERE channel_id=?',(channel,)).fetchone() if channel else None
    return {'global_paused':bool(global_row['paused']), 'channel_paused':bool(row['paused']) if row else False}


def set_pause(paused, channel=None):
    if type(paused) is not bool: raise PolicyError('Invalid pause setting')
    initialize()
    with operation_lock, connect() as db:
        if channel:
            db.execute('''INSERT INTO publishing_channel_control VALUES(?,?,?) ON CONFLICT(channel_id)
                DO UPDATE SET paused=excluded.paused,updated_at=excluded.updated_at''',(channel,int(paused),now()))
        else:
            db.execute('UPDATE publishing_control SET paused=?,updated_at=? WHERE singleton=1',(int(paused),now()))
    return pause_status(channel)


def fingerprint(value):
    """Bind an approval to the exact frozen metadata, not to model output authority."""
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')).hexdigest()


def record_approval(attempt_id, confirmed):
    """Persist an exact approval only after an explicit user confirmation.

    Approval alone does not grant upload access or bypass the policy guard.
    """
    if confirmed is not True: raise PolicyError('Explicit approval is required')
    from backend import youtube_upload_state
    youtube_upload_state.initialize(); initialize()
    with operation_lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT a.*,p.configuration_revision,p.account_id AS destination,
            p.artifact_hash AS current_hash,p.metadata_revision AS current_metadata_revision,p.state AS publication_state
            FROM youtube_upload_attempts a JOIN publications p ON p.id=a.publication_id WHERE a.id=?''',(attempt_id,)).fetchone()
        if (not row or row['state']!='reserved' or row['publication_state'] not in ('awaiting_authorization','awaiting_user_approval')
            or row['account_id']!=row['destination'] or row['artifact_hash']!=row['current_hash']
            or row['metadata_revision']!=row['current_metadata_revision']):
            raise PolicyError('The publication changed before approval')
        digest=fingerprint(json.loads(row['metadata_snapshot']))
        inserted=db.execute('''INSERT OR IGNORE INTO youtube_upload_approvals VALUES(?,?,?,?,?,?,?,?)''',
                   (attempt_id,row['publication_id'],row['account_id'],row['artifact_hash'],row['metadata_revision'],
                    row['configuration_revision'],digest,now())).rowcount
        if not inserted: raise PolicyError('This attempt has already been approved')
    return {'approved':True,'attempt_id':attempt_id}


def verify_approval(row):
    """Check immutable approval against live publication and stored snapshot."""
    initialize()
    with connect() as db:
        result=db.execute('''SELECT a.*,p.account_id AS destination,p.artifact_hash AS current_hash,
          p.metadata_revision AS current_metadata_revision,p.configuration_revision AS current_configuration_revision,
          u.metadata_snapshot FROM youtube_upload_approvals a
          JOIN publications p ON p.id=a.publication_id JOIN youtube_upload_attempts u ON u.id=a.attempt_id
          WHERE a.attempt_id=?''',(row['id'],)).fetchone()
    if (not result or result['publication_id']!=row['publication_id'] or result['account_id']!=row['account_id']
        or result['account_id']!=result['destination'] or result['artifact_hash']!=row['artifact_hash']
        or result['artifact_hash']!=result['current_hash'] or result['metadata_revision']!=result['current_metadata_revision']
        or result['configuration_revision']!=result['current_configuration_revision']
        or result['metadata_digest']!=fingerprint(json.loads(result['metadata_snapshot']))):
        raise PolicyError('Approval is missing or no longer matches')
    return True


def youtube_guard(row, phase):
    """Check approval, pauses, configuration and the actual OAuth identity.

    Callers must hold operation_lock through the remote operation and serialize
    account/configuration changes with that same lock.
    """
    from backend import credential_vault, publishing, youtube_auth
    if phase not in ('start','upload','reconcile','status'): raise PolicyError('Unknown operation')
    publishing.initialize(); youtube_auth.initialize(); initialize()
    with operation_lock:
        verify_approval(row)
        with connect() as db:
            attempt=db.execute('''SELECT u.*,p.channel_id,p.project_id,p.account_id AS destination,
                p.artifact_hash AS current_hash,p.metadata_revision AS current_revision,p.media_report,
                p.configuration_revision AS publication_config_revision,p.state AS publication_state,
                s.revision AS config_revision,s.settings,c.archived,r.config AS channel_config,
                a.state AS account_state,a.refresh_token,a.scopes,a.app_revision,
                app.revision AS app_current_revision,app.client_id,app.client_secret
                FROM youtube_upload_attempts u JOIN publications p ON p.id=u.publication_id
                LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id
                LEFT JOIN channels c ON c.id=p.channel_id
                LEFT JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision
                LEFT JOIN youtube_accounts a ON a.channel_id=u.account_id
                LEFT JOIN youtube_app app ON app.singleton=1 WHERE u.id=?''',(row['id'],)).fetchone()
        expected={'start':('reserved',),'upload':('session_ready',),'reconcile':('outcome_unknown',),
                  'status':('processing','scheduled_remote','uploaded_private','uploaded_unlisted')}
        publication_states={'start':('awaiting_authorization','awaiting_user_approval'),
                            'upload':('uploading',), 'reconcile':('outcome_unknown',),
                            'status':('processing','scheduled_remote','uploaded_private','uploaded_unlisted')}
        if (not attempt or attempt['state'] not in expected[phase] or attempt['account_id']!=attempt['destination']
            or attempt['account_id']!=row['account_id'] or attempt['artifact_hash']!=attempt['current_hash']
            or attempt['metadata_revision']!=attempt['current_revision'] or attempt['account_state']!='connected'
            or attempt['publication_state'] not in publication_states[phase]
            or not attempt['refresh_token'] or attempt['app_revision']!=attempt['app_current_revision']):
            raise PolicyError('Destination or authorization is no longer valid')
        if phase in ('start','upload'):
            with connect() as db:
                automatic=db.execute('SELECT * FROM youtube_auto_attempts WHERE attempt_id=?',(row['id'],)).fetchone()
                authorization=db.execute('SELECT * FROM youtube_auto_authorizations WHERE channel_id=?',(attempt['channel_id'],)).fetchone() if automatic else None
            if automatic and (automatic['channel_id']!=attempt['channel_id'] or not authorization or authorization['configuration_revision']!=attempt['publication_config_revision']
                or authorization['account_id']!=attempt['account_id'] or automatic['configuration_revision']!=authorization['configuration_revision']
                or automatic['account_id']!=authorization['account_id']):
                raise PolicyError('Automatic channel authorization changed')
        try:
            scopes=set(json.loads(attempt['scopes']))
            metadata=json.loads(attempt['metadata_snapshot'])
            if youtube_auth.READ_SCOPE not in scopes or (phase in ('start','upload') and youtube_auth.UPLOAD_SCOPE not in scopes):
                raise PolicyError('Required YouTube permissions are missing')
            if phase in ('start','upload'):
                scheduled=metadata.get('publish_at')
                if scheduled:
                    instant=datetime.fromisoformat(scheduled.replace('Z','+00:00'))
                    if instant.utcoffset() is None or instant <= datetime.now(timezone.utc):
                        raise PolicyError('Scheduled time has passed; manual review is required')
                pauses=pause_status(attempt['channel_id'])
                if pauses['global_paused'] or pauses['channel_paused']: raise PolicyError('Publishing is paused')
                if attempt['archived'] is None or attempt['archived'] or attempt['config_revision']!=attempt['publication_config_revision']:
                    raise PolicyError('Channel configuration changed or is archived')
                settings=publishing.PublishingSettings.model_validate_json(attempt['settings'])
                destination=settings.platforms['youtube']
                if not settings.enabled or not destination.enabled or destination.account_id!=attempt['account_id']:
                    raise PolicyError('The destination is not enabled for this channel')
                classification=settings.audience_classification
                if classification=='unset' or metadata['made_for_kids'] != (classification=='made_for_kids'):
                    raise PolicyError('Audience classification requires review')
                from backend.channel_registry import normalized_config
                channel_config=normalized_config(attempt['channel_id'],json.loads(attempt['channel_config']))
                required=channel_config.get('publication_audience_required')
                if required and classification!=required:
                    raise PolicyError('Channel audience policy does not match')
                report=json.loads(attempt['media_report'] or '{}')
                checks={check['code']:check['status'] for check in report.get('checks',[])}
                if report.get('artifact_hash')!=attempt['artifact_hash'] or any(checks.get(key)!='pass' for key in ('decode','video_audio','upload_size','shorts_format')):
                    raise PolicyError('Media verification requires review')
            credentials={'client_id':credential_vault.unprotect(attempt['client_id']),
                         'client_secret':credential_vault.unprotect(attempt['client_secret']),
                         'refresh_token':credential_vault.unprotect(attempt['refresh_token']), 'grant_type':'refresh_token'}
            token=youtube_auth._post_token(credentials).get('access_token')
            if not isinstance(token,str) or not token: raise PolicyError('YouTube access could not be refreshed')
            channels=youtube_auth._channels(token)
            if len(channels)!=1 or channels[0][0]!=attempt['account_id']:
                raise PolicyError('YouTube returned a different destination')
            with connect() as db:
                current=db.execute('SELECT state,refresh_token,app_revision FROM youtube_accounts WHERE channel_id=?',(attempt['account_id'],)).fetchone()
            if not current or current['state']!='connected' or current['refresh_token']!=attempt['refresh_token'] or current['app_revision']!=attempt['app_revision']:
                raise PolicyError('YouTube authorization changed during verification')
            return token
        except PolicyError: raise
        except Exception: raise PolicyError('Publishing authorization could not be verified') from None
