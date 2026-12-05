"""Register the worker before entering any production code."""
import os
import runpy
import sys
from backend.adapters.runner import command
from backend.persistence import connect
from backend.events import emit, now

def main(job_id):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row or row['state'] not in ('running', 'cancellation_requested'): return
        if row['state'] == 'cancellation_requested':
            db.execute("UPDATE jobs SET state='cancelled',updated_at=? WHERE id=?", (now(), job_id))
            cancelled = True
        else:
            db.execute('UPDATE jobs SET pid=? WHERE id=?', (os.getpid(), job_id))
            cancelled = False
    if cancelled:
        emit(job_id, 'state', {'state': 'cancelled'}); return
    if row['kind'] == 'new_video':
        import json
        params = json.loads(row['parameters'])
        if row['channel'] == 'colombia_antano':
            from historical_topic_pipeline import produce
            produce(params['text'], name=row['project'], count=params['scenes'], duration=params['duration'])
        else:
            from fabrica import ejecutar_fabrica
            ejecutar_fabrica(row['channel'], row['project'], params['text'], scenes=params['scenes'], duration=params['duration'])
        return
    args = command(dict(row))
    sys.argv = args[2:]
    runpy.run_path(args[2], run_name='__main__')

if __name__ == '__main__': main(sys.argv[1])
