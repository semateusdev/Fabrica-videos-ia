"""Process only new authorized completion events into guarded YouTube schedules."""
import json
import re
import threading
from datetime import datetime,timedelta,timezone

from backend import notifications,publishing,publishing_policy as policy
from backend.events import now
from backend.persistence import connect


class AutomaticError(ValueError): pass
class AutomaticStopped(Exception): pass


def initialize():
    publishing.initialize();policy.initialize();notifications.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS youtube_automatic_queue (
            publication_id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,
            account_id TEXT NOT NULL,job_id TEXT NOT NULL,state TEXT NOT NULL,attempt_id TEXT,
            publish_at TEXT,upload_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,reason TEXT,
            recommendation_basis TEXT,analytics_sample INTEGER,analytics_from TEXT,analytics_to TEXT)''')
        columns={row['name'] for row in db.execute('PRAGMA table_info(youtube_automatic_queue)')}
        for name,declaration in (('recommendation_basis','TEXT'),('analytics_sample','INTEGER'),
                                 ('analytics_from','TEXT'),('analytics_to','TEXT')):
            if name not in columns: db.execute(f'ALTER TABLE youtube_automatic_queue ADD COLUMN {name} {declaration}')


def enqueue(db,publication_id,channel_id,revision,account_id,job_id):
    """Only called in the transaction processing a newly completed production."""
    authorized=db.execute('''SELECT 1 FROM youtube_auto_authorizations WHERE channel_id=?
        AND configuration_revision=? AND account_id=?''',(channel_id,revision,account_id)).fetchone()
    if authorized:
        stamp=now()
        db.execute('''INSERT OR IGNORE INTO youtube_automatic_queue(publication_id,channel_id,configuration_revision,
            account_id,job_id,state,created_at,updated_at) VALUES(?,?,?,?,?,'pending',?,?)''',
            (publication_id,channel_id,revision,account_id,job_id,stamp,stamp))


def recover():
    initialize()
    with connect() as db:
        db.execute("UPDATE youtube_automatic_queue SET state='pending',updated_at=? WHERE state='working'",(now(),))


def _grounded(metadata,topic):
    if not isinstance(metadata,dict):return False
    title=metadata.get('title');description=metadata.get('description');tags=metadata.get('hashtags')
    source=topic.casefold()
    return (isinstance(title,str) and bool(title.strip()) and title.casefold() in source
        and isinstance(description,str) and (not description or description.casefold() in source)
        and isinstance(tags,list) and all(isinstance(tag,str) and tag.startswith('#')
            and re.search(r'(?<!\w)'+re.escape(tag[1:].casefold())+r'(?!\w)',source) for tag in tags))


def _claim():
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT q.*,p.analysis_state FROM youtube_automatic_queue q JOIN publications p ON p.id=q.publication_id
            WHERE q.state='pending' AND p.analysis_state NOT IN ('pending','running') ORDER BY q.created_at,q.publication_id LIMIT 1''').fetchone()
        if not row:return None
        db.execute("UPDATE youtube_automatic_queue SET state='working',updated_at=? WHERE publication_id=? AND state='pending'",(now(),row['publication_id']))
    return dict(row)


def _snapshot(queue):
    with connect() as db:
        row=db.execute('''SELECT p.*,s.settings,s.revision AS settings_revision,c.archived,j.parameters,
            a.configuration_revision AS auth_revision,a.account_id AS authorized_account
            FROM publications p JOIN youtube_automatic_queue q ON q.publication_id=p.id
            LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id LEFT JOIN channels c ON c.id=p.channel_id
            LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN youtube_auto_authorizations a ON a.channel_id=p.channel_id
            WHERE p.id=?''',(queue['publication_id'],)).fetchone()
    if (not row or row['platform']!='youtube' or row['state'] not in ('awaiting_authorization','awaiting_user_approval','scheduled_local')
        or row['archived'] is None or row['archived'] or row['account_id']!=queue['account_id']
        or row['configuration_revision']!=queue['configuration_revision'] or row['settings_revision']!=queue['configuration_revision']
        or row['auth_revision']!=queue['configuration_revision'] or row['authorized_account']!=queue['account_id']):
        raise AutomaticError('Channel authorization changed')
    settings=publishing.PublishingSettings.model_validate_json(row['settings'])
    if (not settings.enabled or not settings.platforms['youtube'].enabled or settings.platforms['youtube'].effective_mode() != 'AUTOMATIC'
        or settings.platforms['youtube'].account_id!=queue['account_id'] or settings.youtube_auto_synthetic is None):
        raise AutomaticError('Automatic publishing is disabled')
    return dict(row),settings


def _metadata(row):
    try:
        params=json.loads(row['parameters'] or '{}');topic=params.get('text')
        if not isinstance(topic,str):raise ValueError()
        topic=topic.replace('<','').replace('>','').strip()[:100]
        metadata=json.loads(row['metadata'] or '{}')
    except (TypeError,ValueError,AttributeError): raise AutomaticError('Topic requires review') from None
    if not topic:raise AutomaticError('Topic requires review')
    if row['metadata_source']=='user':return metadata,'user'
    if _grounded(metadata,topic):return metadata,'automatic_grounded'
    return {'title':topic,'description':'','hashtags':[]},'automatic_fallback'


def _choose(settings,account_id):
    from backend import analytics_schedule,publishing_scheduler
    with connect() as db:
        occupied=publishing_scheduler.occupied_times(db,account_id)
    current=datetime.now(timezone.utc);upload=current+timedelta(seconds=20)
    analytics=analytics_schedule.recommend(settings,account_id,current,occupied)
    if analytics:
        slot=analytics['slot'];plan=analytics
    else:
        slot=publishing.choose_time(settings,upload,occupied);plan={'basis':'cold_start_heuristic'}
    if not slot:raise AutomaticError('No suitable time is available')
    plan['rationale']=analytics_schedule.rationale(plan)
    if slot<=current+timedelta(minutes=5):return None,slot,plan
    return slot,upload,plan


def _mark_scheduled(publication_id,attempt_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT publish_at,upload_at,recommendation_basis,analytics_sample,
                       analytics_from,analytics_to FROM youtube_automatic_queue WHERE publication_id=? AND state=?''',
                       (publication_id,'working')).fetchone()
        if not row:raise AutomaticError('Automatic preparation changed')
        changed=db.execute("UPDATE youtube_automatic_queue SET state='scheduled',attempt_id=?,updated_at=? WHERE publication_id=? AND state='working'",
                           (attempt_id,now(),publication_id)).rowcount
        if changed:
            instant=row['publish_at'] or row['upload_at']
            kind='Publicación solicitada' if row['publish_at'] else 'Carga prevista'
            notifications.add_publication_event(db,publication_id,'automatic_schedule',
                f'{kind}: {instant} UTC. Ventanas configuradas; sin estadísticas de audiencia.',f'youtube-auto-plan:{publication_id}')


def _prepare(queue,stopping=None):
    from backend import publishing_media,publishing_scheduler,youtube_upload_service,youtube_upload_state
    youtube_upload_state.initialize();publishing_scheduler.initialize()
    with policy.operation_lock:
        existing=youtube_upload_state.for_publication(queue['publication_id'])
        if existing:
            schedule=publishing_scheduler.get(existing['id'])
            with connect() as db:
                marker=db.execute('SELECT * FROM youtube_auto_attempts WHERE attempt_id=?',(existing['id'],)).fetchone()
            if (schedule and schedule['state'] in ('scheduled','running','uploaded') and marker
                and marker['channel_id']==queue['channel_id'] and marker['configuration_revision']==queue['configuration_revision']
                and marker['account_id']==queue['account_id']):
                _mark_scheduled(queue['publication_id'],existing['id'])
                return
    row,settings=_snapshot(queue)
    # Read-only, bounded FFmpeg verification; execution rechecks the hash and report again.
    publishing_media.inspect(row['id'])
    if stopping and stopping.is_set():raise AutomaticStopped()
    with policy.operation_lock:
        row,settings=_snapshot(queue)
        attempt=youtube_upload_state.for_publication(row['id'])
        if attempt:
            with connect() as db:
                marker=db.execute('SELECT * FROM youtube_auto_attempts WHERE attempt_id=?',(attempt['id'],)).fetchone()
            if not marker or attempt['state']!='reserved':raise AutomaticError('Existing attempt requires review')
            existing_schedule=publishing_scheduler.get(attempt['id'])
            if existing_schedule and existing_schedule['state'] in ('scheduled','running','uploaded'):
                _mark_scheduled(row['id'],attempt['id'])
                return
            upload_at=datetime.fromisoformat(queue['upload_at']) if queue['upload_at'] else None
            if not upload_at or upload_at<=datetime.now(timezone.utc)+timedelta(seconds=10):
                raise AutomaticError('Interrupted scheduling requires review')
        else:
            proposed,source=_metadata(row)
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                changed=db.execute('''UPDATE publications SET metadata=?,metadata_revision=metadata_revision+1,metadata_source=?,updated_at=?
                    WHERE id=? AND metadata_revision=? AND state IN ('awaiting_authorization','awaiting_user_approval')
                    AND analysis_state NOT IN ('pending','running')''',
                    (json.dumps(proposed,ensure_ascii=False),source,now(),row['id'],row['metadata_revision'])).rowcount
                if not changed:raise AutomaticError('Metadata changed')
            row,settings=_snapshot(queue)
            publish_at,upload_at,plan=_choose(settings,queue['account_id'])
            with connect() as db:
                db.execute('''UPDATE youtube_automatic_queue SET publish_at=?,upload_at=?,recommendation_basis=?,analytics_sample=?,
                    analytics_from=?,analytics_to=?,updated_at=? WHERE publication_id=? AND state='working' ''',
                    (publish_at.isoformat() if publish_at else None,upload_at.isoformat(),plan['basis'],plan.get('sample_size'),
                     plan.get('measured_from'),plan.get('measured_to'),now(),row['id']))
                db.execute('''UPDATE publications SET rationale=?,updated_at=? WHERE id=? AND state IN ('awaiting_authorization','awaiting_user_approval')''',
                           (plan['rationale'],now(),row['id']))
            attempt=youtube_upload_service.approve(row['id'],account_id=queue['account_id'],artifact_hash=row['artifact_hash'],
                metadata_revision=row['metadata_revision'],configuration_revision=queue['configuration_revision'],
                category_id=settings.youtube_auto_category,privacy='private' if publish_at else 'public',
                made_for_kids=settings.audience_classification=='made_for_kids',contains_synthetic_media=settings.youtube_auto_synthetic,
                publish_at=publish_at,confirmed=True,automatic_channel=queue['channel_id'])
        if stopping and stopping.is_set():raise AutomaticStopped()
        schedule=publishing_scheduler.get(attempt['id'])
        if not schedule:
            publishing_scheduler.schedule(attempt['id'],upload_at,True)
        _mark_scheduled(row['id'],attempt['id'])


def process_one(stopping=None):
    initialize();queue=_claim()
    if not queue:return False
    try:_prepare(queue,stopping)
    except AutomaticStopped:
        with connect() as db:
            db.execute("UPDATE youtube_automatic_queue SET state='pending',updated_at=? WHERE publication_id=? AND state='working'",(now(),queue['publication_id']))
    except Exception:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE youtube_automatic_queue SET state='manual_action_required',reason='preparation_requires_review',updated_at=? WHERE publication_id=? AND state='working'",(now(),queue['publication_id']))
            db.execute("UPDATE publications SET state='manual_action_required',updated_at=? WHERE id=? AND state IN ('awaiting_authorization','awaiting_user_approval')",(now(),queue['publication_id']))
            notifications.add_publication_event(db,queue['publication_id'],'manual_action_required',
                'La preparación automática requiere revisión antes de publicar.',f'youtube-auto-review:{queue["publication_id"]}')
    return True


class AutomaticManager:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        recover();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(3):
            try:process_one(self.stop)
            except Exception:self.stop.wait(30)
    def close(self):
        self.stop.set();self.thread.join(timeout=10)
