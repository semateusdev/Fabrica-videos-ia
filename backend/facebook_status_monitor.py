"""Bounded, read-only reconciliation of known Facebook Reel identifiers."""
import json
import threading
from datetime import datetime,timedelta,timezone

from backend import facebook_reels,notifications,publishing_policy as policy
from backend.events import now
from backend.persistence import connect

INITIAL_DELAY=timedelta(minutes=1)
INTERVAL=timedelta(minutes=5)
MAX_CHECKS=12
MAX_FAILURES=3


def initialize():
    facebook_reels.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS facebook_status_monitor (
            attempt_id TEXT PRIMARY KEY,state TEXT NOT NULL,next_check_at TEXT NOT NULL,
            checks INTEGER NOT NULL DEFAULT 0,failures INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,reason TEXT)''')


def recover():
    initialize()
    with connect() as db:
        db.execute("""UPDATE facebook_status_monitor SET state='pending',next_check_at=?,updated_at=?,
            reason='interrupted_status_read' WHERE state='checking'""",
            ((datetime.now(timezone.utc)+INTERVAL).isoformat(),now()))


def get(attempt_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT state,next_check_at,checks,failures,reason,updated_at FROM facebook_status_monitor
            WHERE attempt_id=?''',(attempt_id,)).fetchone()
    return dict(row) if row else None


def _seed(current):
    with connect() as db:
        db.execute('''INSERT INTO facebook_status_monitor(attempt_id,state,next_check_at,checks,failures,updated_at)
            SELECT id,'pending',?,0,0,? FROM facebook_reel_attempts
            WHERE state IN ('processing','scheduled_remote','outcome_unknown') AND video_id IS NOT NULL
            ON CONFLICT(attempt_id) DO UPDATE SET state='pending',next_check_at=excluded.next_check_at,
            checks=0,failures=0,updated_at=excluded.updated_at,reason=NULL
            WHERE facebook_status_monitor.state='done' AND facebook_status_monitor.reason='reconciled_upload' ''',
            ((current+INITIAL_DELAY).isoformat(),now()))


def _attention(db,row,reason,message):
    db.execute("UPDATE facebook_status_monitor SET state='manual_action_required',reason=?,updated_at=? WHERE attempt_id=?",
               (reason,now(),row['attempt_id']))
    notifications.add_publication_event(db,row['publication_id'],'manual_action_required',message,
                                        f'facebook-monitor:{reason}:{row["attempt_id"]}')


@policy.serialize_operation
def process_one(current=None):
    initialize();current=current or datetime.now(timezone.utc)
    if current.utcoffset() is None: raise ValueError('A timezone-aware timestamp is required')
    current=current.astimezone(timezone.utc);_seed(current)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT m.*,a.state AS attempt_state,a.publication_id,a.metadata_snapshot
            FROM facebook_status_monitor m JOIN facebook_reel_attempts a ON a.id=m.attempt_id
            WHERE m.state='pending' AND m.next_check_at<=? ORDER BY m.next_check_at,m.attempt_id LIMIT 1''',
            (current.isoformat(),)).fetchone()
        if not row:return False
        if row['attempt_state'] not in ('processing','scheduled_remote','outcome_unknown'):
            reason='reconciled_upload' if row['attempt_state'] in ('session_ready','uploaded') else None
            db.execute("UPDATE facebook_status_monitor SET state='done',reason=?,updated_at=? WHERE attempt_id=?",(reason,now(),row['attempt_id']))
            return True
        if row['checks']>=MAX_CHECKS:
            _attention(db,row,'check_limit','El estado del Reel sigue sin confirmarse; revisa Facebook.')
            return True
        db.execute("UPDATE facebook_status_monitor SET state='checking',checks=checks+1,updated_at=? WHERE attempt_id=?",(now(),row['attempt_id']))
    try:
        result=facebook_reels.action(row['attempt_id'],'reconcile')
    except Exception:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');failures=row['failures']+1
            db.execute('UPDATE facebook_status_monitor SET failures=? WHERE attempt_id=?',(failures,row['attempt_id']))
            if failures>=MAX_FAILURES or row['checks']+1>=MAX_CHECKS:
                _attention(db,row,'status_unavailable','No se pudo verificar el Reel; revisa la página y sus permisos.')
            else:
                retry=current+INTERVAL*(2**(failures-1))
                db.execute("UPDATE facebook_status_monitor SET state='pending',next_check_at=?,reason='status_unavailable',updated_at=? WHERE attempt_id=?",
                           (retry.isoformat(),now(),row['attempt_id']))
        return True
    state=result['state']
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if state in ('published','failed','draft','manual_action_required','session_ready','uploaded'):
            reason='reconciled_upload' if state in ('session_ready','uploaded') else None
            db.execute("UPDATE facebook_status_monitor SET state='done',failures=0,reason=?,updated_at=? WHERE attempt_id=?",(reason,now(),row['attempt_id']))
            if state in ('session_ready','uploaded'):
                notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                    'Meta confirmó el avance de la carga; revisa el intento antes de continuar.',f'facebook-upload-reconciled:{row["attempt_id"]}')
        elif row['checks']+1>=MAX_CHECKS:
            _attention(db,row,'check_limit','El estado del Reel sigue sin confirmarse; revisa Facebook.')
        else:
            next_check=current+INTERVAL
            if state=='scheduled_remote':
                try:
                    stamp=json.loads(row['metadata_snapshot'])['scheduled_publish_time']
                    if type(stamp) is int: next_check=max(next_check,datetime.fromtimestamp(stamp,timezone.utc)+INITIAL_DELAY)
                except (ValueError,KeyError,TypeError,OverflowError,OSError): pass
            db.execute("UPDATE facebook_status_monitor SET state='pending',failures=0,next_check_at=?,reason=NULL,updated_at=? WHERE attempt_id=?",
                       (next_check.isoformat(),now(),row['attempt_id']))
    return True


class FacebookStatusMonitor:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        recover();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(5):
            try:process_one()
            except Exception:self.stop.wait(30)
    def close(self):
        self.stop.set();self.thread.join(timeout=45)
