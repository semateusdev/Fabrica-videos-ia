"""Verify supplied existing deliveries without modifying media or contacting providers."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from backend import delivery_events, jobs, manual_media, persistence, publishing, publishing_media


def main():
    if len(sys.argv) != 4:
        raise SystemExit('Usage: python -m backend.tests.offline_publishing_delivery CHANNEL PROJECT_DIR ARTIFACT')
    channel, project_arg, artifact_arg = sys.argv[1:]
    project = Path(project_arg).resolve(strict=True)
    artifact = Path(artifact_arg).resolve(strict=True)
    original = persistence.DATABASE
    with tempfile.TemporaryDirectory() as temporary:
        try:
            persistence.DATABASE = Path(temporary) / 'jobs.sqlite3'
            persistence.initialize()
            with persistence.connect() as db:
                db.execute('CREATE TABLE channels(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER)')
                db.execute('CREATE TABLE channel_revisions(channel_id TEXT,revision INTEGER,config TEXT)')
                db.execute('INSERT INTO channels VALUES(?,1,0)',(channel,))
                db.execute('INSERT INTO channel_revisions VALUES(?,1,?)',(channel,'{}'))
            platforms = {name: publishing.PlatformSettings(enabled=True) for name in ('youtube', 'facebook', 'tiktok')}
            publishing.save_settings(channel, publishing.PublishingSettings(enabled=True, platforms=platforms), 0)
            job = jobs.create('new_video', channel, project.name)
            jobs.update(job['id'], 'running')
            with patch('backend.delivery_events.project_path', return_value=project):
                delivery_events.capture_candidate(job, artifact)
                verified = delivery_events.verify_candidate(job)
            assert delivery_events.complete(job, verified)
            assert publishing.process_delivery()
            with persistence.connect() as db:
                rows = db.execute('SELECT id,platform,state FROM publications').fetchall()
                states = {row['platform']: row['state'] for row in rows}
            assert states == {'youtube':'awaiting_authorization', 'facebook':'awaiting_authorization', 'tiktok':'manual_action_required'}
            with patch('backend.publishing_media.project_path', return_value=project):
                for row in rows:
                    if row['platform']=='tiktok':continue
                    report = publishing_media.inspect(row['id'])
                    assert report['assessment'] == 'partial' and not report['platform_confirmed']
                    assert next(check for check in report['checks'] if check['code'] == 'decode')['status'] == 'pass'
                assert manual_media.process_one()
                manual_id=next(row['id'] for row in rows if row['platform']=='tiktok')
                assert manual_media.get(manual_id)['state']=='done'
                with persistence.connect() as db:
                    import json
                    report=json.loads(db.execute('SELECT media_report FROM publications WHERE id=?',(manual_id,)).fetchone()[0])
                    assert next(check for check in report['checks'] if check['code']=='decode')['status']=='pass'
                    assert db.execute('SELECT state FROM publications WHERE id=?',(manual_id,)).fetchone()[0]=='manual_action_required'
            print('Verified delivery and created three non-publishing preparation records:', channel)
        finally:
            persistence.DATABASE = original


if __name__ == '__main__':
    main()
