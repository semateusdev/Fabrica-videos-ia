"""Persistent in-app events and opt-in, at-most-once Telegram delivery."""
import json
import threading
import uuid

from backend import credential_vault, telegram_integration as telegram
from backend.events import now
from backend.persistence import connect


def initialize():
    telegram.initialize()
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY, dedup_key TEXT NOT NULL UNIQUE, channel_id TEXT NOT NULL,
            channel_name TEXT NOT NULL, project_id TEXT NOT NULL, video_title TEXT NOT NULL,
            platform TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL,
            created_at TEXT NOT NULL, read_at TEXT);
          CREATE TABLE IF NOT EXISTS notification_preferences (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), telegram_enabled INTEGER NOT NULL DEFAULT 0);
          INSERT OR IGNORE INTO notification_preferences(singleton,telegram_enabled) VALUES(1,0);
          CREATE TABLE IF NOT EXISTS notification_deliveries (
            notification_id TEXT PRIMARY KEY REFERENCES notifications(id),
            bot_id TEXT NOT NULL, chat_id TEXT NOT NULL, state TEXT NOT NULL,
            updated_at TEXT NOT NULL, error TEXT);''')


def preferences():
    initialize()
    with connect() as db:
        return {'telegram_enabled': bool(db.execute('SELECT telegram_enabled FROM notification_preferences WHERE singleton=1').fetchone()[0])}


def set_telegram_enabled(enabled):
    initialize()
    with telegram.recipient_lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if enabled and not db.execute('SELECT 1 FROM telegram_integration WHERE singleton=1 AND verified_chat_id IS NOT NULL').fetchone():
            raise ValueError('A verified Telegram recipient is required')
        db.execute('UPDATE notification_preferences SET telegram_enabled=? WHERE singleton=1', (int(enabled),))
        if not enabled:
            db.execute("UPDATE notification_deliveries SET state='cancelled',updated_at=? WHERE state='queued'", (now(),))
    return preferences()


def add_job_completion(db, job, verified=False):
    """Queue one in-app and optional Telegram notice for a completed video job."""
    labels = {
        'new_video': 'Producci\u00f3n terminada',
        'video': 'Video terminado',
        'recovery': 'Recuperaci\u00f3n terminada',
    }
    label = labels.get(job['kind'])
    if not label:
        return False
    try:
        parameters = job['parameters'] or {}
        if isinstance(parameters, str):
            parameters = json.loads(parameters)
        if not isinstance(parameters, dict):
            parameters = {}
    except (ValueError, TypeError):
        parameters = {}
    snapshot = parameters.get('channel_snapshot')
    if not isinstance(snapshot, dict):
        snapshot = {}
    channel_name = str(snapshot.get('name') or job['channel'])[:120]
    title = str(parameters.get('text') or job['project'])[:100]
    message = f"{channel_name}: {label} \u00b7 {title}. Proyecto: {job['project']}."
    if verified:
        message += ' Archivo verificado y listo.'
    ident, stamp = uuid.uuid4().hex, now()
    inserted = db.execute('''INSERT OR IGNORE INTO notifications
        (id,dedup_key,channel_id,channel_name,project_id,video_title,platform,kind,message,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)''',
        (ident, 'job_completed:' + job['id'], job['channel'], channel_name, job['project'], title,
         'production', 'production_completed', message, stamp)).rowcount
    if inserted:
        recipient = db.execute('''SELECT t.bot_id,t.verified_chat_id FROM telegram_integration t
            JOIN notification_preferences p ON p.singleton=1
            WHERE t.singleton=1 AND p.telegram_enabled=1 AND t.verified_chat_id IS NOT NULL''').fetchone()
        if recipient:
            db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,NULL)',
                       (ident, recipient['bot_id'], recipient['verified_chat_id'], 'queued', stamp))
    return bool(inserted)


def add_preparation(db, publication_id, channel_id, channel_name, project_id, video_title, platform, state):
    """Call inside the publication transaction after initialize()."""
    label = {'youtube':'YouTube', 'facebook':'Facebook', 'tiktok':'TikTok'}[platform]
    action = 'Requiere acción manual.' if state == 'manual_action_required' else 'Requiere autorización de la cuenta.'
    message = f'{channel_name}: {video_title} · {label}. {action}'
    ident, stamp = uuid.uuid4().hex, now()
    inserted = db.execute('''INSERT OR IGNORE INTO notifications
        (id,dedup_key,channel_id,channel_name,project_id,video_title,platform,kind,message,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)''',
        (ident, 'preparation:' + publication_id, channel_id, channel_name, project_id, video_title,
         platform, state, message, stamp)).rowcount
    if inserted:
        recipient = db.execute('''SELECT t.bot_id,t.verified_chat_id FROM telegram_integration t
            JOIN notification_preferences p ON p.singleton=1
            WHERE t.singleton=1 AND p.telegram_enabled=1 AND t.verified_chat_id IS NOT NULL''').fetchone()
        if recipient:
            db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,NULL)',
                       (ident, recipient['bot_id'], recipient['verified_chat_id'], 'queued', stamp))


def add_publication_event(db, publication_id, kind, message, dedup_key):
    """Persist a deduplicated event and bind any delivery to the verified recipient."""
    row=db.execute('''SELECT p.channel_id,p.project_id,p.platform,p.metadata,r.config FROM publications p
        LEFT JOIN channels c ON c.id=p.channel_id LEFT JOIN channel_revisions r
        ON r.channel_id=c.id AND r.revision=c.revision WHERE p.id=?''',(publication_id,)).fetchone()
    if not row: return
    import json
    try: title=str(json.loads(row['metadata'] or '{}').get('title') or row['project_id'])[:100]
    except (ValueError,TypeError,AttributeError): title=row['project_id']
    try: name=str(json.loads(row['config'] or '{}').get('name') or row['channel_id'])[:120]
    except (ValueError,TypeError,AttributeError): name=row['channel_id']
    label={'youtube':'YouTube','facebook':'Facebook','tiktok':'TikTok'}.get(row['platform'],row['platform'])
    text=f"{name}: {title} · {label}. {message}"
    ident,stamp=uuid.uuid4().hex,now()
    inserted=db.execute('''INSERT OR IGNORE INTO notifications
        (id,dedup_key,channel_id,channel_name,project_id,video_title,platform,kind,message,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)''',(ident,dedup_key,row['channel_id'],name,row['project_id'],title,row['platform'],kind,text,stamp)).rowcount
    if inserted:
        recipient=db.execute('''SELECT t.bot_id,t.verified_chat_id FROM telegram_integration t
            JOIN notification_preferences p ON p.singleton=1 WHERE t.singleton=1 AND p.telegram_enabled=1
            AND t.verified_chat_id IS NOT NULL''').fetchone()
        if recipient:
            db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,NULL)',(ident,recipient['bot_id'],recipient['verified_chat_id'],'queued',stamp))


def add_integration_alert(db,platform,entity_id,title,kind,message,dedup_key):
    '''Persist a deduplicated connection alert without exposing credentials.'''
    label={'youtube':'YouTube','facebook':'Facebook','tiktok':'TikTok'}.get(platform,platform)
    ident,stamp=uuid.uuid4().hex,now()
    text=f'{label}: {title}. {message}'
    inserted=db.execute('''INSERT OR IGNORE INTO notifications
        (id,dedup_key,channel_id,channel_name,project_id,video_title,platform,kind,message,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)''',(ident,dedup_key,platform+':integration',label,str(entity_id),
        title[:120],platform,kind,text,stamp)).rowcount
    if inserted:
        recipient=db.execute('''SELECT t.bot_id,t.verified_chat_id FROM telegram_integration t
            JOIN notification_preferences p ON p.singleton=1 WHERE t.singleton=1 AND p.telegram_enabled=1
            AND t.verified_chat_id IS NOT NULL''').fetchone()
        if recipient:
            db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,NULL)',
                       (ident,recipient['bot_id'],recipient['verified_chat_id'],'queued',stamp))


def history(limit=100):
    initialize()
    with connect() as db:
        rows = db.execute('''SELECT n.id,n.channel_id,n.channel_name,n.project_id,n.video_title,n.platform,
            n.kind,n.message,n.created_at,n.read_at,d.state AS telegram_state
            FROM notifications n LEFT JOIN notification_deliveries d ON d.notification_id=n.id
            ORDER BY n.created_at DESC,n.id DESC LIMIT ?''', (limit,)).fetchall()
    return [dict(row) for row in rows]


def recover():
    initialize()
    with connect() as db:
        db.execute("UPDATE notification_deliveries SET state='outcome_unknown',error='Confirmation unavailable after restart',updated_at=? WHERE state='sending'", (now(),))


def dispatch_one():
    """Never replay a request which may have reached Telegram."""
    initialize()
    with telegram.recipient_lock:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT d.*,n.message,t.token_cipher,t.bot_id AS current_bot,
                t.verified_chat_id,p.telegram_enabled FROM notification_deliveries d
                JOIN notifications n ON n.id=d.notification_id
                LEFT JOIN telegram_integration t ON t.singleton=1
                JOIN notification_preferences p ON p.singleton=1
                WHERE d.state='queued' ORDER BY n.created_at,d.notification_id LIMIT 1''').fetchone()
            if not row: return False
            if not row['telegram_enabled'] or row['current_bot'] != row['bot_id'] or row['verified_chat_id'] != row['chat_id']:
                db.execute("UPDATE notification_deliveries SET state='cancelled',updated_at=? WHERE notification_id=?", (now(), row['notification_id']))
                return True
            db.execute("UPDATE notification_deliveries SET state='sending',updated_at=? WHERE notification_id=?", (now(), row['notification_id']))
        try:
            result = telegram._call(credential_vault.unprotect(row['token_cipher']), 'sendMessage',
                                    {'chat_id': row['chat_id'], 'text': row['message']})
            if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
                raise telegram.IntegrationError('Missing confirmation')
            state, error = 'sent', None
        except Exception:
            state, error = 'outcome_unknown', 'Delivery could not be confirmed; inspect Telegram before retrying'
        with connect() as db:
            db.execute("UPDATE notification_deliveries SET state=?,error=?,updated_at=? WHERE notification_id=? AND state='sending'", (state, error, now(), row['notification_id']))
    return True


class NotificationManager:
    def __init__(self): self.stop = threading.Event()
    def start(self):
        recover()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
    def run(self):
        while not self.stop.wait(1):
            try: dispatch_one()
            except Exception: self.stop.wait(5)
    def close(self):
        self.stop.set()
        self.thread.join(timeout=25)
