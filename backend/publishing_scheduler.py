"""Durable, explicitly authorized local YouTube upload scheduling.

The database is authoritative. Only acknowledged chunks may be continued;
interrupted or ambiguous remote operations always require reconciliation.
"""
import json
import threading
from datetime import datetime, timedelta, timezone

from backend import publishing, publishing_policy as policy, youtube_upload_engine as engine
from backend.events import now
from backend.persistence import connect


class ScheduleError(ValueError):
    pass


def initialize():
    from backend import youtube_upload_state, notifications
    youtube_upload_state.initialize()
    policy.initialize()
    notifications.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS publishing_schedules (
            attempt_id TEXT PRIMARY KEY, publication_id TEXT NOT NULL UNIQUE,
            scheduled_at TEXT NOT NULL, state TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, reason TEXT)''')
        db.execute('CREATE INDEX IF NOT EXISTS publishing_schedules_due ON publishing_schedules(state,scheduled_at)')


def _instant(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ScheduleError('An aware timestamp is required')
    return value.astimezone(timezone.utc)


def get(attempt_id):
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM publishing_schedules WHERE attempt_id=?', (attempt_id,)).fetchone()
    return dict(row) if row else None


def require_manual_control(attempt_id):
    schedule = get(attempt_id)
    if schedule and schedule['state'] in ('scheduled', 'running'):
        raise ScheduleError('Cancel the local schedule before manual upload')


REMOTE_ACTIVE_STATES={'processing','scheduled_remote','uploaded_private','uploaded_unlisted','published'}


def occupied_times(db, account_id, exclude_attempt=None, exclude_publication=None):
    """Return one known or conservatively observed public time per attempt.

    Cancelled or failed publications release their slot. The exception is an
    ambiguous remote outcome or a YouTube video that may still be scheduled,
    because that can still become public and must keep blocking duplicates.
    """
    rows=db.execute('''SELECT a.state,a.remote_id,a.offset,a.session_cipher,a.metadata_snapshot,
        s.scheduled_at,s.state AS schedule_state,
        p.state AS publication_state,p.published_at,p.updated_at AS publication_updated_at
        FROM youtube_upload_attempts a JOIN publications p ON p.id=a.publication_id
        LEFT JOIN publishing_schedules s ON s.attempt_id=a.id
        WHERE a.account_id=? AND a.id!=? AND p.id!=?''',(account_id,exclude_attempt or '',exclude_publication or '')).fetchall()
    occupied=[]
    for row in rows:
        # A reservation that never contacted YouTube and has no local schedule
        # is inert. It must not block the channel interval or daily limit.
        if (row['state']=='reserved' and not row['remote_id'] and not row['offset']
                and not row['session_cipher'] and row['publication_state']=='scheduled_local'
                and row['schedule_state'] not in ('scheduled','running','uploaded')):
            continue
        metadata=json.loads(row['metadata_snapshot'])
        if row['publication_state']=='published':
            # If YouTube omits the publication time, confirmation is the latest
            # known observation and is a conservative scheduling boundary.
            value=row['published_at'] or row['publication_updated_at']
        elif row['publication_state'] in ('cancelled','failed'):
            ambiguous=row['state']=='outcome_unknown'
            remote_active=bool(row['remote_id']) and row['state'] in REMOTE_ACTIVE_STATES
            value=metadata.get('publish_at') if ambiguous or remote_active else None
        elif row['schedule_state'] in ('scheduled','running','uploaded'):
            value=metadata.get('publish_at') or row['scheduled_at']
        elif row['state'] not in ('failed','cancelled','published'):
            value=metadata.get('publish_at')
        else:
            value=None
        if value:
            instant=datetime.fromisoformat(value.replace('Z','+00:00'))
            if instant.utcoffset() is None:raise ScheduleError('Stored publication time requires review')
            occupied.append(instant.astimezone(timezone.utc))
    return occupied


@policy.serialize_operation
def schedule(attempt_id, scheduled_at, confirmed):
    """Authorize one local upload of the exact previously approved attempt."""
    if confirmed is not True: raise ScheduleError('Explicit schedule confirmation is required')
    instant = _instant(scheduled_at)
    current = datetime.now(timezone.utc)
    if instant <= current + timedelta(seconds=10): raise ScheduleError('Choose a future time')
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('''SELECT a.*,p.channel_id,p.state AS publication_state,p.configuration_revision,
            s.revision AS settings_revision,s.settings FROM youtube_upload_attempts a
            JOIN publications p ON p.id=a.publication_id
            JOIN publishing_settings s ON s.channel_id=p.channel_id WHERE a.id=?''', (attempt_id,)).fetchone()
        if not row or row['state'] != 'reserved' or row['publication_state'] not in ('awaiting_authorization','awaiting_user_approval','scheduled_local','manual_action_required'):
            raise ScheduleError('Attempt is not available for scheduling')
        if row['configuration_revision'] != row['settings_revision']:
            raise ScheduleError('Channel settings changed')
        native_value=json.loads(row['metadata_snapshot']).get('publish_at')
        try:
            native_due=datetime.fromisoformat(native_value.replace('Z','+00:00')).astimezone(timezone.utc) if native_value else None
        except (ValueError,TypeError,AttributeError): raise ScheduleError('Native time requires review') from None
        if native_due and instant + timedelta(minutes=5) >= native_due:
            raise ScheduleError('Upload must start well before native publication')
        if not db.execute('SELECT 1 FROM youtube_upload_approvals WHERE attempt_id=?', (attempt_id,)).fetchone():
            raise ScheduleError('Attempt approval is required')
        settings = publishing.PublishingSettings.model_validate_json(row['settings'])
        occupied = occupied_times(db,row['account_id'],attempt_id)
        target=native_due or instant
        if target > current + timedelta(days=settings.horizon_days) or publishing.choose_time(settings,target,occupied) != target:
            raise ScheduleError('Time conflicts with the configured window or another publication')
        previous = db.execute('SELECT state FROM publishing_schedules WHERE attempt_id=?', (attempt_id,)).fetchone()
        if previous and previous['state'] not in ('scheduled','cancelled','manual_action_required'):
            raise ScheduleError('Schedule cannot be changed after execution started')
        stamp=now()
        db.execute('''INSERT INTO publishing_schedules VALUES(?,?,?,'scheduled',?,?,NULL)
            ON CONFLICT(attempt_id) DO UPDATE SET scheduled_at=excluded.scheduled_at,state='scheduled',
            updated_at=excluded.updated_at,reason=NULL''', (attempt_id,row['publication_id'],instant.isoformat(),stamp,stamp))
        db.execute("UPDATE publications SET state='scheduled_local',updated_at=? WHERE id=?", (stamp,row['publication_id']))
        from backend import notifications
        notifications.add_publication_event(db,row['publication_id'],'scheduled_local',
            f'Carga local programada para {instant.isoformat()} UTC.',f'schedule:{attempt_id}:{instant.isoformat()}')
    return get(attempt_id)


@policy.serialize_operation
def cancel(attempt_id):
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT * FROM publishing_schedules WHERE attempt_id=? AND state='scheduled'",(attempt_id,)).fetchone()
        if not row: raise ScheduleError('Only a pending schedule can be cancelled')
        stamp=now()
        db.execute("UPDATE publishing_schedules SET state='cancelled',updated_at=? WHERE attempt_id=?",(stamp,attempt_id))
        db.execute("UPDATE publications SET state='awaiting_user_approval',updated_at=? WHERE id=? AND state='scheduled_local'",(stamp,row['publication_id']))
    return get(attempt_id)


@policy.serialize_operation
def process_one(current=None):
    """Execute at most one remote operation, never automatically retry ambiguity."""
    initialize()
    current = _instant(current or datetime.now(timezone.utc))
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT s.*,a.state AS attempt_state,a.account_id,a.metadata_snapshot,p.channel_id,
            cfg.settings,c.paused AS channel_paused,g.paused AS global_paused
            FROM publishing_schedules s JOIN youtube_upload_attempts a ON a.id=s.attempt_id
            JOIN publications p ON p.id=s.publication_id
            LEFT JOIN publishing_settings cfg ON cfg.channel_id=p.channel_id
            LEFT JOIN publishing_channel_control c ON c.channel_id=p.channel_id
            JOIN publishing_control g ON g.singleton=1
            WHERE s.state IN ('scheduled','running') AND s.scheduled_at<=?
            AND g.paused=0 AND COALESCE(c.paused,0)=0
            ORDER BY s.scheduled_at,s.attempt_id LIMIT 1''',(current.isoformat(),)).fetchone()
        if not row: return False
        stamp=now()
        if not row['settings']:
            db.execute("UPDATE publishing_schedules SET state='manual_action_required',reason='configuration_missing',updated_at=? WHERE attempt_id=?",(stamp,row['attempt_id']))
            return True
        settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        due=datetime.fromisoformat(row['scheduled_at'])
        # A running upload has already begun; only resume acknowledged states.
        late = current > due + timedelta(seconds=30)
        expired = current > due + timedelta(minutes=settings.grace_minutes)
        if row['state']=='scheduled' and late and (settings.missed_policy != 'grace' or expired):
            if settings.missed_policy == 'recalculate' and not json.loads(row['metadata_snapshot']).get('publish_at'):
                occupied=occupied_times(db,row['account_id'],row['attempt_id'])
                next_slot=publishing.choose_time(settings,current + timedelta(minutes=1),occupied)
                if next_slot:
                    db.execute("UPDATE publishing_schedules SET scheduled_at=?,reason='missed_recalculated',updated_at=? WHERE attempt_id=?",(next_slot.isoformat(),stamp,row['attempt_id']))
                    from backend import notifications
                    notifications.add_publication_event(db,row['publication_id'],'missed_schedule',
                        f'La hora se perdió; carga recalculada para {next_slot.isoformat()} UTC.',f'missed:{row["attempt_id"]}:{row["scheduled_at"]}')
                    return True
            db.execute("UPDATE publishing_schedules SET state='manual_action_required',reason='missed_schedule',updated_at=? WHERE attempt_id=?",(stamp,row['attempt_id']))
            db.execute("UPDATE publications SET state='manual_action_required',updated_at=? WHERE id=?",(stamp,row['publication_id']))
            from backend import notifications
            notifications.add_publication_event(db,row['publication_id'],'missed_schedule',
                'Se perdió la hora programada; requiere revisión.',f'missed:{row["attempt_id"]}:{row["scheduled_at"]}')
            return True
        if row['attempt_state'] not in ('reserved','session_ready'):
            db.execute("UPDATE publishing_schedules SET state='manual_action_required',reason='attempt_requires_review',updated_at=? WHERE attempt_id=?",(stamp,row['attempt_id']))
            return True
        if row['state']=='scheduled':
            db.execute("UPDATE publishing_schedules SET state='running',updated_at=? WHERE attempt_id=?",(stamp,row['attempt_id']))
            db.execute("UPDATE publications SET state='awaiting_user_approval',updated_at=? WHERE id=? AND state='scheduled_local'",(stamp,row['publication_id']))
    try:
        if row['attempt_state']=='reserved': result=engine.start(row['attempt_id'],policy.youtube_guard)
        else: result=engine.send_next(row['attempt_id'],policy.youtube_guard)
    except Exception:
        with connect() as db:
            db.execute("UPDATE publishing_schedules SET state='manual_action_required',reason='operation_requires_review',updated_at=? WHERE attempt_id=? AND state='running'",(now(),row['attempt_id']))
            from backend import notifications
            notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                'La carga requiere revisión; comprueba si el resultado es incierto antes de continuar.',f'upload-review:{row["attempt_id"]}')
        return True
    if result['state']=='processing':
        with connect() as db:
            db.execute("UPDATE publishing_schedules SET state='uploaded',updated_at=? WHERE attempt_id=? AND state='running'",(now(),row['attempt_id']))
    return True


class SchedulerManager:
    def __init__(self): self.stop=threading.Event()
    def start(self):
        initialize()
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()
    def run(self):
        while not self.stop.wait(1):
            try: process_one()
            except Exception: self.stop.wait(5)
    def close(self):
        self.stop.set()
        self.thread.join(timeout=25)
