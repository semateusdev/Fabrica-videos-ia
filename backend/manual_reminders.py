"""Persistent reminders for manual TikTok publication; never contacts TikTok."""
import threading
from datetime import datetime,timedelta,timezone

from backend import notifications,publishing
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation


class ReminderError(ValueError): pass


def initialize():
    notifications.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS manual_publication_reminders (
            publication_id TEXT PRIMARY KEY,due_at TEXT NOT NULL,state TEXT NOT NULL,
            revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS manual_reminders_due ON manual_publication_reminders(state,due_at)')


def add_initial(db,publication_id,slot):
    """Called only for a new completed production, inside its transaction."""
    if slot is None:return
    stamp=now()
    db.execute('''INSERT OR IGNORE INTO manual_publication_reminders(publication_id,due_at,state,revision,created_at,updated_at)
        VALUES(?,?,'pending',1,?,?)''',(publication_id,slot.astimezone(timezone.utc).isoformat(),stamp,stamp))


def get(publication_id):
    initialize()
    with connect() as db:
        row=db.execute('SELECT publication_id,due_at,state,revision,updated_at FROM manual_publication_reminders WHERE publication_id=?',(publication_id,)).fetchone()
    return dict(row) if row else None


@serialize_operation
def schedule(publication_id,due_at):
    if not isinstance(due_at,datetime) or due_at.utcoffset() is None: raise ReminderError('A time zone is required')
    due=due_at.astimezone(timezone.utc);current=datetime.now(timezone.utc)
    if due<=current:raise ReminderError('Choose a future time')
    publishing.initialize();initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT p.*,s.settings,s.revision AS settings_revision,c.archived FROM publications p
            LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id LEFT JOIN channels c ON c.id=p.channel_id
            WHERE p.id=?''',(publication_id,)).fetchone()
        if (not row or row['platform']!='tiktok' or row['state']!='manual_action_required' or row['archived'] is None
            or row['archived'] or row['settings_revision']!=row['configuration_revision']):raise ReminderError('Preparation changed')
        settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        if not settings.enabled or not settings.platforms['tiktok'].enabled or not settings.manual_reminders:
            raise ReminderError('Manual reminders are disabled')
        occupied=[datetime.fromisoformat(item['due_at']) for item in db.execute('''SELECT r.due_at FROM manual_publication_reminders r
            JOIN publications p ON p.id=r.publication_id WHERE p.channel_id=? AND p.platform='tiktok'
            AND p.id!=? AND r.state='pending' ''',(row['channel_id'],publication_id))]
        if due>current+timedelta(days=settings.horizon_days) or publishing.choose_time(settings,due,occupied)!=due:
            raise ReminderError('Time conflicts with channel restrictions')
        stamp=now()
        db.execute('''INSERT INTO manual_publication_reminders VALUES(?,?,'pending',1,?,?)
            ON CONFLICT(publication_id) DO UPDATE SET due_at=excluded.due_at,state='pending',
            revision=manual_publication_reminders.revision+1,updated_at=excluded.updated_at''',
            (publication_id,due.isoformat(),stamp,stamp))
    return get(publication_id)


@serialize_operation
def cancel(publication_id):
    initialize()
    with connect() as db:
        changed=db.execute("UPDATE manual_publication_reminders SET state='cancelled',updated_at=? WHERE publication_id=? AND state='pending'",(now(),publication_id)).rowcount
    if not changed:raise ReminderError('No pending reminder')
    return get(publication_id)


@serialize_operation
def process_one(current=None):
    initialize();current=current or datetime.now(timezone.utc)
    if current.utcoffset() is None:raise ReminderError('A time zone is required')
    current=current.astimezone(timezone.utc)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT r.*,p.platform,p.state AS publication_state,s.settings,c.archived FROM manual_publication_reminders r
            JOIN publications p ON p.id=r.publication_id LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id
            LEFT JOIN channels c ON c.id=p.channel_id WHERE r.state='pending' AND r.due_at<=?
            AND p.analysis_state NOT IN ('pending','running')
            ORDER BY r.due_at,r.publication_id LIMIT 1''',(current.isoformat(),)).fetchone()
        if not row:return False
        try: settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        except (ValueError,TypeError): settings=None
        if (row['platform']!='tiktok' or row['publication_state']!='manual_action_required' or row['archived'] is None
            or row['archived'] or not settings or not settings.enabled or not settings.manual_reminders or not settings.platforms['tiktok'].enabled):
            db.execute("UPDATE manual_publication_reminders SET state='cancelled',updated_at=? WHERE publication_id=?",(now(),row['publication_id']))
            return True
        due=datetime.fromisoformat(row['due_at']);late=current>due+timedelta(hours=2)
        message=(f'La hora sugerida {row["due_at"]} UTC ya pasó. Revisa el video y publícalo manualmente si aún corresponde.' if late else
                 f'Es la hora sugerida {row["due_at"]} UTC. Revisa el video y publica manualmente en TikTok; no se ha publicado automáticamente.')
        notifications.add_publication_event(db,row['publication_id'],'manual_reminder',message,
                                             f'manual-reminder:{row["publication_id"]}:{row["revision"]}')
        db.execute("UPDATE manual_publication_reminders SET state=?,updated_at=? WHERE publication_id=? AND state='pending'",
                   ('missed' if late else 'delivered',now(),row['publication_id']))
    return True


class ReminderManager:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        initialize();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(5):
            try:process_one()
            except Exception:self.stop.wait(30)
    def close(self):
        self.stop.set();self.thread.join(timeout=10)
