"""Durable, read-only media inspection for newly delivered manual TikTok posts."""
import threading

from backend import notifications, publishing_media
from backend.events import now
from backend.persistence import connect


def initialize():
    notifications.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS manual_media_inspections (
            publication_id TEXT PRIMARY KEY,state TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,updated_at TEXT NOT NULL,reason TEXT)''')


def enqueue(db,publication_id):
    stamp=now()
    db.execute("INSERT OR IGNORE INTO manual_media_inspections VALUES(?,'pending',0,?,?,NULL)",
               (publication_id,stamp,stamp))


def get(publication_id):
    from backend import manual_derivatives
    initialize()
    with connect() as db:
        row=db.execute('SELECT state,attempts,updated_at,reason FROM manual_media_inspections WHERE publication_id=?',
                       (publication_id,)).fetchone()
    if not row:return None
    return {**dict(row),'derivative':manual_derivatives.get(publication_id)}


def recover():
    from backend import manual_derivatives
    manual_derivatives.recover()
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        interrupted=db.execute("SELECT publication_id,attempts FROM manual_media_inspections WHERE state='working'").fetchall()
        for row in interrupted:
            if row['attempts']<2:
                db.execute("UPDATE manual_media_inspections SET state='pending',updated_at=? WHERE publication_id=?",(now(),row['publication_id']))
            else:
                _fail(db,row['publication_id'],'interrupted')


def _fail(db,publication_id,reason):
    db.execute("UPDATE manual_media_inspections SET state='failed',reason=?,updated_at=? WHERE publication_id=?",
               (reason,now(),publication_id))
    notifications.add_publication_event(db,publication_id,'media_review',
        'No se pudo verificar el archivo. Revisa su integridad antes de usarlo manualmente.',
        f'manual-media-review:{publication_id}')


def process_one():
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('''SELECT i.publication_id,p.platform,p.state FROM manual_media_inspections i
            JOIN publications p ON p.id=i.publication_id WHERE i.state='pending'
            ORDER BY i.created_at,i.publication_id LIMIT 1''').fetchone()
        if not row:return False
        ident=row['publication_id']
        if row['platform']!='tiktok' or row['state']!='manual_action_required':
            db.execute("UPDATE manual_media_inspections SET state='cancelled',updated_at=? WHERE publication_id=?",(now(),ident))
            return True
        db.execute("UPDATE manual_media_inspections SET state='working',attempts=attempts+1,updated_at=? WHERE publication_id=?",(now(),ident))
    try:
        report=publishing_media.inspect(ident)
        from backend import manual_derivatives
        derivative=manual_derivatives.prepare(ident,report)
    except Exception:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');_fail(db,ident,'inspection_failed')
        return True
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        changed=db.execute("UPDATE manual_media_inspections SET state='done',updated_at=? WHERE publication_id=? AND state='working'",(now(),ident)).rowcount
        if changed and derivative and derivative['state']=='ready':
            notifications.add_publication_event(db,ident,'media_review',
                'Se preparó una copia técnica. Revísala antes de publicarla manualmente; TikTok no la ha confirmado.',
                f'manual-media-review:{ident}')
        elif changed and any(check.get('status')=='fail' for check in report.get('checks',[])):
            notifications.add_publication_event(db,ident,'media_review',
                'La inspección encontró requisitos de video que necesitan revisión. TikTok no ha confirmado el archivo.',
                f'manual-media-review:{ident}')
    return True


class ManualMediaManager:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        recover();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(3):
            try:process_one()
            except Exception:self.stop.wait(30)
    def close(self):self.stop.set();self.thread.join(timeout=10)
