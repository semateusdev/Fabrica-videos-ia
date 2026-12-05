import json
from datetime import datetime, timezone
from backend.persistence import connect

def now(): return datetime.now(timezone.utc).isoformat()

def emit(job_id, kind, data):
    with connect() as db:
        db.execute('INSERT INTO events(job_id,type,data,created_at) VALUES(?,?,?,?)',
                   (job_id, kind, json.dumps(data, ensure_ascii=False), now()))

def after(job_id, cursor):
    with connect() as db:
        rows = db.execute('SELECT * FROM events WHERE job_id=? AND id>? ORDER BY id', (job_id, cursor)).fetchall()
    return [{'id': r['id'], 'job_id': r['job_id'], 'type': r['type'], 'data': json.loads(r['data']), 'created_at': r['created_at']} for r in rows]
