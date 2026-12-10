"""Event-driven Facebook Reel processing under explicit Page authorization."""
import json
import threading
from datetime import datetime,timedelta,timezone

from backend import facebook_reels,notifications,publishing,publishing_policy as policy
from backend.events import now
from backend.persistence import connect


class AutomaticError(ValueError):pass
class AutomaticStopped(Exception):pass


def _occupied(db,account_id,publication_id,attempt_id=None):
    occupied=facebook_reels._occupied(db,account_id,attempt_id)
    rows=db.execute("""SELECT next_at FROM facebook_automatic_queue WHERE account_id=?
        AND publication_id!=? AND mode='PUBLISHED' AND state IN ('working','waiting','ready')
        AND next_at IS NOT NULL""",(account_id,publication_id)).fetchall()
    occupied.extend(datetime.fromisoformat(row['next_at']) for row in rows)
    return occupied


def initialize():
    facebook_reels.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS facebook_automatic_queue (
            publication_id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,configuration_revision INTEGER NOT NULL,
            account_id TEXT NOT NULL,job_id TEXT NOT NULL,state TEXT NOT NULL,attempt_id TEXT,
            mode TEXT,publish_at TEXT,next_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,reason TEXT)''')


def enqueue(db,publication_id,channel_id,revision,account_id,job_id):
    authorized=db.execute('''SELECT 1 FROM facebook_auto_authorizations WHERE channel_id=?
        AND configuration_revision=? AND account_id=?''',(channel_id,revision,account_id)).fetchone()
    if authorized:
        stamp=now()
        db.execute('''INSERT OR IGNORE INTO facebook_automatic_queue(publication_id,channel_id,configuration_revision,
            account_id,job_id,state,created_at,updated_at) VALUES(?,?,?,?,?,'pending',?,?)''',
            (publication_id,channel_id,revision,account_id,job_id,stamp,stamp))


def recover():
    initialize()
    with connect() as db:db.execute("UPDATE facebook_automatic_queue SET state='pending',updated_at=? WHERE state='working'",(now(),))


def _snapshot(queue):
    with connect() as db:
        row=db.execute('''SELECT p.*,s.settings,s.revision AS settings_revision,c.archived,j.parameters,
            a.configuration_revision AS auth_revision,a.account_id AS authorized_account FROM publications p
            JOIN facebook_automatic_queue q ON q.publication_id=p.id
            LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id LEFT JOIN channels c ON c.id=p.channel_id
            LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN facebook_auto_authorizations a ON a.channel_id=p.channel_id
            WHERE p.id=?''',(queue['publication_id'],)).fetchone()
    if (not row or row['platform']!='facebook' or row['state'] not in ('awaiting_authorization','awaiting_user_approval')
        or row['archived'] is None or row['archived'] or row['account_id']!=queue['account_id']
        or row['configuration_revision']!=queue['configuration_revision'] or row['settings_revision']!=queue['configuration_revision']
        or row['auth_revision']!=queue['configuration_revision'] or row['authorized_account']!=queue['account_id']):
        raise AutomaticError('Page authorization changed')
    settings=publishing.PublishingSettings.model_validate_json(row['settings']);target=settings.platforms['facebook']
    if not settings.enabled or not target.enabled or target.effective_mode() != 'AUTOMATIC' or target.account_id!=queue['account_id'] or settings.facebook_auto_synthetic is None:
        raise AutomaticError('Automatic Page publishing is disabled')
    return dict(row),settings


def _mark_ready(queue,attempt_id,mode,publish_at,next_at):
    target=publish_at or next_at;state='waiting' if mode=='PUBLISHED' else 'ready'
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        changed=db.execute('''UPDATE facebook_automatic_queue SET state=?,attempt_id=?,mode=?,publish_at=?,next_at=?,updated_at=?
            WHERE publication_id=? AND state='working' ''',(state,attempt_id,mode,publish_at,next_at,now(),queue['publication_id'])).rowcount
        if not changed:raise AutomaticError('Automatic preparation changed')
        notifications.add_publication_event(db,queue['publication_id'],'automatic_schedule',
            f'Horario propuesto para Facebook: {target} UTC. Ventanas configuradas; sin estadísticas de audiencia. Meta aún debe confirmarlo.',
            f'facebook-auto-plan:{queue["publication_id"]}')


def _prepare(queue,stopping=None):
    from backend import publishing_media,youtube_automatic
    row,settings=_snapshot(queue)
    existing=facebook_reels.for_publication(row['id'])
    if existing:
        with connect() as db:marker=db.execute('SELECT * FROM facebook_auto_attempts WHERE attempt_id=?',(existing['id'],)).fetchone()
        if (not marker or marker['channel_id']!=queue['channel_id'] or marker['configuration_revision']!=queue['configuration_revision']
            or marker['account_id']!=queue['account_id'] or existing['state']!='reserved' or not queue['mode'] or not queue['next_at']):
            raise AutomaticError('Existing attempt requires review')
        _mark_ready(queue,existing['id'],queue['mode'],queue['publish_at'],queue['next_at']);return
    publishing_media.inspect(row['id'])
    if stopping and stopping.is_set():raise AutomaticStopped()
    with policy.operation_lock:
        row,settings=_snapshot(queue)
        proposed,source=youtube_automatic._metadata(row)
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            changed=db.execute('''UPDATE publications SET metadata=?,metadata_revision=metadata_revision+1,metadata_source=?,updated_at=?
                WHERE id=? AND metadata_revision=? AND state IN ('awaiting_authorization','awaiting_user_approval')
                AND analysis_state NOT IN ('pending','running')''',
                (json.dumps(proposed,ensure_ascii=False),source,now(),row['id'],row['metadata_revision'])).rowcount
            if not changed:raise AutomaticError('Metadata changed')
        row,settings=_snapshot(queue);current=datetime.now(timezone.utc)
        with connect() as db:occupied=_occupied(db,queue['account_id'],queue['publication_id'])
        slot=publishing.choose_time(settings,current+timedelta(seconds=20),occupied)
        if not slot or slot>=current+timedelta(days=29):raise AutomaticError('No supported time is available')
        native=slot>current+timedelta(minutes=30)
        mode='SCHEDULED' if native else 'PUBLISHED'
        publish_at=slot.isoformat() if native else None
        next_at=(current+timedelta(seconds=20) if native else slot).isoformat()
        with connect() as db:
            db.execute("UPDATE facebook_automatic_queue SET mode=?,publish_at=?,next_at=?,updated_at=? WHERE publication_id=? AND state='working'",
                       (mode,publish_at,next_at,now(),row['id']))
        attempt=facebook_reels.approve(row['id'],account_id=queue['account_id'],artifact_hash=row['artifact_hash'],
            metadata_revision=row['metadata_revision'],configuration_revision=queue['configuration_revision'],
            is_ai_generated=settings.facebook_auto_synthetic,video_state=mode,scheduled_publish_time=slot if native else None,
            confirmed=True,automatic_channel=queue['channel_id'])
        if stopping and stopping.is_set():raise AutomaticStopped()
        _mark_ready(queue,attempt['id'],mode,publish_at,next_at)


def _attention(queue,reason):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE facebook_automatic_queue SET state='manual_action_required',reason=?,updated_at=? WHERE publication_id=?",(reason,now(),queue['publication_id']))
        db.execute("UPDATE publications SET state='manual_action_required',updated_at=? WHERE id=? AND state IN ('awaiting_authorization','awaiting_user_approval')",(now(),queue['publication_id']))
        notifications.add_publication_event(db,queue['publication_id'],'manual_action_required',
            'La preparación automática de Facebook requiere revisión; no repitas solicitudes inciertas.',f'facebook-auto-review:{queue["publication_id"]}')


def process_one(current=None,stopping=None):
    initialize();current=current or datetime.now(timezone.utc)
    if current.utcoffset() is None:raise ValueError('A timezone-aware timestamp is required')
    current=current.astimezone(timezone.utc)
    with policy.operation_lock,connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT q.* FROM facebook_automatic_queue q JOIN publications p ON p.id=q.publication_id
            JOIN publishing_control g ON g.singleton=1 LEFT JOIN publishing_channel_control c ON c.channel_id=q.channel_id
            WHERE ((q.state='pending' AND p.analysis_state NOT IN ('pending','running'))
                OR (q.state='ready' AND q.next_at<=? AND g.paused=0 AND COALESCE(c.paused,0)=0)
                OR (q.state='waiting' AND q.next_at<=? AND g.paused=0 AND COALESCE(c.paused,0)=0))
            ORDER BY q.created_at,q.publication_id LIMIT 1''',(current.isoformat(),current.isoformat())).fetchone()
        if not row:return False
        queue=dict(row)
        if queue['state']=='pending':
            db.execute("UPDATE facebook_automatic_queue SET state='working',updated_at=? WHERE publication_id=? AND state='pending'",(now(),queue['publication_id']))
    if queue['state']=='pending':
        try:_prepare(queue,stopping)
        except AutomaticStopped:
            with connect() as db:db.execute("UPDATE facebook_automatic_queue SET state='pending',updated_at=? WHERE publication_id=? AND state='working'",(now(),queue['publication_id']))
        except Exception:_attention(queue,'preparation_requires_review')
        return True
    if stopping and stopping.is_set():return False
    try:
        with policy.operation_lock:
            pauses=policy.pause_status(queue['channel_id'])
            if pauses['global_paused'] or pauses['channel_paused']:return False
            # The selection lock was released before reacquiring it here. A user
            # may have cancelled or rescheduled the task in that interval.
            with connect() as db:
                current_queue=db.execute('SELECT * FROM facebook_automatic_queue WHERE publication_id=?',
                    (queue['publication_id'],)).fetchone()
            if (not current_queue or current_queue['state']!=queue['state']
                or current_queue['attempt_id']!=queue['attempt_id'] or current_queue['next_at']!=queue['next_at']):
                return False
            if queue['state']=='waiting':
                due=datetime.fromisoformat(queue['next_at']);settings=publishing.PublishingSettings.model_validate({k:v for k,v in publishing.settings_for(queue['channel_id']).items() if k!='revision'})
                if current>due+timedelta(seconds=30):
                    if settings.missed_policy=='recalculate':
                        with connect() as db:occupied=_occupied(db,queue['account_id'],queue['publication_id'],queue['attempt_id'])
                        next_slot=publishing.choose_time(settings,current+timedelta(minutes=1),occupied)
                        if next_slot:
                            with connect() as db:db.execute("UPDATE facebook_automatic_queue SET next_at=?,updated_at=?,reason='missed_recalculated' WHERE publication_id=? AND state='waiting'",(next_slot.isoformat(),now(),queue['publication_id']))
                            return True
                    if settings.missed_policy!='grace' or current>due+timedelta(minutes=settings.grace_minutes):
                        raise AutomaticError('Missed upload requires review')
                with connect() as db:db.execute("UPDATE facebook_automatic_queue SET state='ready',updated_at=? WHERE publication_id=? AND state='waiting'",(now(),queue['publication_id']))
            attempt=facebook_reels.get(queue['attempt_id'])
            if not attempt:raise AutomaticError('Attempt is unavailable')
            if attempt['state'] in ('processing','scheduled_remote','published','draft'):
                with connect() as db:db.execute("UPDATE facebook_automatic_queue SET state='done',updated_at=? WHERE publication_id=?",(now(),queue['publication_id']))
                return True
            action={'reserved':'start','session_ready':'upload','uploaded':'finish'}.get(attempt['state'])
            if not action:raise AutomaticError('Attempt requires review')
            facebook_reels.action(attempt['id'],action,automatic=True)
    except Exception:_attention(queue,'operation_requires_review')
    return True


@policy.serialize_operation
def cancel(publication_id):
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT q.*,a.state AS attempt_state FROM facebook_automatic_queue q
            LEFT JOIN facebook_reel_attempts a ON a.id=q.attempt_id WHERE q.publication_id=?''',(publication_id,)).fetchone()
        if not row or row['state'] not in ('pending','ready','waiting') or (row['attempt_id'] and row['attempt_state']!='reserved'):
            raise AutomaticError('Automatic operation has already started')
        db.execute("UPDATE facebook_automatic_queue SET state='cancelled',updated_at=? WHERE publication_id=?",(now(),publication_id))
    return {'cancelled':True}


class FacebookAutomaticManager:
    def __init__(self):self.stop=threading.Event()
    def start(self):recover();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(3):
            try:process_one(stopping=self.stop)
            except Exception:self.stop.wait(30)
    def close(self):self.stop.set();self.thread.join(timeout=10)
