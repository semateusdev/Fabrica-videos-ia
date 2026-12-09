"""Bounded durable, read-only reconciliation of known YouTube video IDs."""
import json
import threading
from datetime import datetime, timedelta, timezone

from backend import notifications, publishing_policy as policy, youtube_upload_engine as engine, youtube_upload_state
from backend.events import now
from backend.persistence import connect

INTERVAL = timedelta(minutes=5)
INITIAL_DELAY = timedelta(minutes=1)
MAX_CHECKS = 12
MAX_FAILURES = 3


def initialize():
    youtube_upload_state.initialize()
    notifications.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS youtube_status_monitor (
            attempt_id TEXT PRIMARY KEY, state TEXT NOT NULL, next_check_at TEXT NOT NULL,
            checks INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL, reason TEXT)''')


def recover():
    """Status reads are safe to repeat; count the interrupted read against the limit."""
    initialize()
    with connect() as db:
        db.execute("""UPDATE youtube_status_monitor SET state='pending',next_check_at=?,
            updated_at=?,reason='interrupted_status_read' WHERE state='checking'""",
            ((datetime.now(timezone.utc)+INTERVAL).isoformat(),now()))


def get(attempt_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT state,next_check_at,checks,failures,reason,updated_at
            FROM youtube_status_monitor WHERE attempt_id=?''',(attempt_id,)).fetchone()
    return dict(row) if row else None


def _seed(current):
    # Only known remote IDs from explicitly approved attempts are observed.
    with connect() as db:
        db.execute('''INSERT OR IGNORE INTO youtube_status_monitor(attempt_id,state,next_check_at,checks,failures,updated_at)
            SELECT id,'pending',?,0,0,? FROM youtube_upload_attempts
            WHERE state IN ('processing','scheduled_remote') AND remote_id IS NOT NULL''',
            ((current+INITIAL_DELAY).isoformat(),now()))


@policy.serialize_operation
def process_one(current=None):
    initialize()
    current=current or datetime.now(timezone.utc)
    if current.utcoffset() is None: raise ValueError('A timezone-aware timestamp is required')
    current=current.astimezone(timezone.utc)
    _seed(current)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT m.*,a.state AS attempt_state,a.metadata_snapshot,a.publication_id
            FROM youtube_status_monitor m JOIN youtube_upload_attempts a ON a.id=m.attempt_id
            WHERE m.state='pending' AND m.next_check_at<=? ORDER BY m.next_check_at,m.attempt_id LIMIT 1''',
            (current.isoformat(),)).fetchone()
        if not row: return False
        if row['attempt_state'] not in ('processing','scheduled_remote'):
            db.execute("UPDATE youtube_status_monitor SET state='done',updated_at=? WHERE attempt_id=?",(now(),row['attempt_id']))
            return True
        if row['checks']>=MAX_CHECKS:
            db.execute("UPDATE youtube_status_monitor SET state='manual_action_required',reason='check_limit',updated_at=? WHERE attempt_id=?",(now(),row['attempt_id']))
            notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                'El estado de YouTube sigue sin confirmarse; consulta el video manualmente.',f'status-limit:{row["attempt_id"]}')
            return True
        db.execute("UPDATE youtube_status_monitor SET state='checking',checks=checks+1,updated_at=? WHERE attempt_id=?",(now(),row['attempt_id']))
    try:
        result=engine.check_publication(row['attempt_id'],policy.youtube_guard)
    except Exception:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            failures=row['failures']+1
            if failures>=MAX_FAILURES or row['checks']+1>=MAX_CHECKS:
                db.execute("UPDATE youtube_status_monitor SET state='manual_action_required',failures=?,reason='status_unavailable',updated_at=? WHERE attempt_id=? AND state='checking'",(failures,now(),row['attempt_id']))
                notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                    'No se pudo verificar el estado de YouTube; revisa la cuenta y el video.',f'status-unavailable:{row["attempt_id"]}')
            else:
                retry=current + INTERVAL * (2 ** (failures-1))
                db.execute("UPDATE youtube_status_monitor SET state='pending',failures=?,next_check_at=?,reason='status_unavailable',updated_at=? WHERE attempt_id=? AND state='checking'",(failures,retry.isoformat(),now(),row['attempt_id']))
        return True
    state=result['state']
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if state in ('published','failed','uploaded_private','uploaded_unlisted','manual_action_required'):
            db.execute("UPDATE youtube_status_monitor SET state='done',failures=0,reason=NULL,updated_at=? WHERE attempt_id=? AND state='checking'",(now(),row['attempt_id']))
        elif row['checks']+1>=MAX_CHECKS:
            db.execute("UPDATE youtube_status_monitor SET state='manual_action_required',reason='check_limit',updated_at=? WHERE attempt_id=? AND state='checking'",(now(),row['attempt_id']))
            notifications.add_publication_event(db,row['publication_id'],'manual_action_required',
                'El estado de YouTube sigue sin confirmarse; consulta el video manualmente.',f'status-limit:{row["attempt_id"]}')
        else:
            next_check=current+INTERVAL
            if state=='scheduled_remote':
                try:
                    target=datetime.fromisoformat(json.loads(row['metadata_snapshot'])['publish_at'].replace('Z','+00:00'))
                    if target.utcoffset() is not None: next_check=max(next_check,target.astimezone(timezone.utc)+INITIAL_DELAY)
                except (ValueError,KeyError,TypeError,AttributeError): pass
            db.execute("UPDATE youtube_status_monitor SET state='pending',failures=0,next_check_at=?,reason=NULL,updated_at=? WHERE attempt_id=? AND state='checking'",(next_check.isoformat(),now(),row['attempt_id']))
    return True


class StatusMonitor:
    def __init__(self): self.stop=threading.Event()
    def start(self):
        recover()
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()
    def run(self):
        while not self.stop.wait(5):
            try: process_one()
            except Exception: self.stop.wait(30)
    def close(self):
        self.stop.set()
        self.thread.join(timeout=45)
