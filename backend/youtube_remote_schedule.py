"""Explicit, durable changes to a known YouTube native schedule.

The update is never retried when its outcome is uncertain.  Reads and writes
are serialized with account and publishing configuration changes.
"""
import json
import re
from datetime import datetime, timedelta, timezone

import requests

from backend import publishing, publishing_policy as policy, publishing_scheduler, youtube_auth
from backend.events import now
from backend.persistence import connect
from backend.youtube_adapter import VIDEO_URL
from backend.youtube_upload_engine import _guard, _snapshot


class RemoteScheduleError(ValueError):
    pass


def initialize():
    from backend import youtube_status_monitor
    youtube_status_monitor.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS youtube_remote_schedule_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL,
            old_at TEXT NOT NULL, new_at TEXT, state TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')


def _instant(value):
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.utcoffset() is None: raise ValueError()
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError):
        raise RemoteScheduleError('A valid time with time zone is required') from None


def _read(token, account_id, video_id, session=requests):
    if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', video_id):
        raise RemoteScheduleError('Invalid video identity')
    try:
        response = session.get(VIDEO_URL, params={'part': 'snippet,status', 'id': video_id},
            headers={'Authorization': 'Bearer ' + token}, timeout=(5, 30), allow_redirects=False)
        data = response.json()
        items = data['items']
        if response.status_code != 200 or len(items) != 1: raise ValueError()
        item = items[0]
        if item['id'] != video_id or item['snippet']['channelId'] != account_id: raise ValueError()
        status = item['status']
        if not isinstance(status, dict) or status.get('uploadStatus') != 'processed': raise ValueError()
        return status
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
        raise RemoteScheduleError('YouTube video status could not be verified') from None


def _approved_status(status, original_at):
    if status.get('privacyStatus') != 'private' or _instant(status.get('publishAt')) != original_at:
        raise RemoteScheduleError('The existing YouTube schedule changed')


def _payload(status, remote_id, new_at):
    # videos.update resets omitted writable status properties. Refuse an
    # incomplete response instead of silently changing unrelated settings.
    keys = ('privacyStatus', 'license', 'embeddable', 'publicStatsViewable',
            'selfDeclaredMadeForKids', 'containsSyntheticMedia')
    if any(key not in status for key in keys):
        raise RemoteScheduleError('YouTube did not return all settings needed for a safe update')
    if (status['privacyStatus'] != 'private' or status['license'] not in ('youtube', 'creativeCommon')
        or any(type(status[key]) is not bool for key in keys[2:])):
        raise RemoteScheduleError('YouTube returned unsupported video settings')
    values = {key: status[key] for key in keys}
    if new_at is not None: values['publishAt'] = new_at.isoformat().replace('+00:00', 'Z')
    return {'id': remote_id, 'status': values}


@policy.serialize_operation
def change(attempt_id, expected_at, new_at, confirmed, session=requests):
    if confirmed is not True: raise RemoteScheduleError('Explicit confirmation is required')
    initialize()
    row = _snapshot(attempt_id)
    old = _instant(expected_at)
    current = datetime.now(timezone.utc)
    if row['state'] != 'scheduled_remote' or old <= current + timedelta(minutes=5):
        raise RemoteScheduleError('The schedule is no longer eligible for changes')
    target = _instant(new_at) if new_at is not None else None
    with connect() as db:
        publication = db.execute('''SELECT p.remote_scheduled_at,p.configuration_revision,s.revision,s.settings,
            a.scopes FROM publications p JOIN publishing_settings s ON s.channel_id=p.channel_id
            JOIN youtube_accounts a ON a.channel_id=p.account_id WHERE p.id=?''', (row['publication_id'],)).fetchone()
        pending = db.execute("SELECT 1 FROM youtube_remote_schedule_changes WHERE attempt_id=? AND state IN ('sending','outcome_unknown')", (attempt_id,)).fetchone()
        if not publication or pending or _instant(publication['remote_scheduled_at']) != old:
            raise RemoteScheduleError('An earlier change or schedule requires review')
        if youtube_auth.MANAGE_SCOPE not in json.loads(publication['scopes']):
            raise RemoteScheduleError('YouTube management permission is required')
        if target is not None:
            settings = publishing.PublishingSettings.model_validate_json(publication['settings'])
            if publication['revision'] != publication['configuration_revision']:
                raise RemoteScheduleError('Channel settings changed')
            if target <= current + timedelta(minutes=5) or target > current + timedelta(days=settings.horizon_days):
                raise RemoteScheduleError('New time is outside the allowed horizon')
            occupied = publishing_scheduler.occupied_times(db, row['account_id'], exclude_publication=row['publication_id'])
            if publishing.choose_time(settings, target, occupied) != target:
                raise RemoteScheduleError('New time conflicts with channel restrictions')
    pauses = policy.pause_status(row['channel_id'])
    if pauses['global_paused'] or pauses['channel_paused']:
        raise RemoteScheduleError('Publishing is paused')
    token = _guard(policy.youtube_guard, row, 'status')
    status = _read(token, row['account_id'], row['remote_id'], session)
    _approved_status(status, old)
    payload = _payload(status, row['remote_id'], target)
    with connect() as db:
        cursor = db.execute('''INSERT INTO youtube_remote_schedule_changes(attempt_id,old_at,new_at,state,created_at,updated_at)
            VALUES(?,?,?,'sending',?,?)''', (attempt_id, old.isoformat(), target.isoformat() if target else None, now(), now()))
        change_id = cursor.lastrowid
    try:
        response = session.put(VIDEO_URL, params={'part': 'status'}, json=payload,
            headers={'Authorization': 'Bearer ' + token}, timeout=(5, 30), allow_redirects=False)
        if response.status_code != 200: raise RemoteScheduleError('YouTube update outcome requires review')
        status = _read(token, row['account_id'], row['remote_id'], session)
        if status.get('privacyStatus') != 'private': raise RemoteScheduleError('YouTube status requires review')
        if target is None:
            if status.get('publishAt'): raise RemoteScheduleError('Cancellation was not confirmed')
        elif _instant(status.get('publishAt')) != target:
            raise RemoteScheduleError('New time was not confirmed')
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            metadata = json.loads(row['metadata_snapshot'])
            metadata['publish_at'] = target.isoformat() if target else None
            state = 'scheduled_remote' if target else 'uploaded_private'
            db.execute('UPDATE youtube_upload_attempts SET metadata_snapshot=?,state=?,updated_at=? WHERE id=? AND state=?',
                (json.dumps(metadata), state, now(), attempt_id, 'scheduled_remote'))
            db.execute('UPDATE publications SET state=?,remote_scheduled_at=?,updated_at=? WHERE id=?',
                (state, target.isoformat() if target else None, now(), row['publication_id']))
            db.execute("UPDATE youtube_remote_schedule_changes SET state='confirmed',updated_at=? WHERE id=? AND state='sending'", (now(), change_id))
            db.execute("UPDATE youtube_status_monitor SET state=?,next_check_at=?,checks=0,failures=0,reason=NULL,updated_at=? WHERE attempt_id=?",
                ('pending' if target else 'done', (target + timedelta(minutes=1)).isoformat() if target else now(), now(), attempt_id))
        from backend import youtube_upload_state
        return youtube_upload_state.get(attempt_id)
    except Exception:
        with connect() as db:
            db.execute("UPDATE youtube_remote_schedule_changes SET state='outcome_unknown',updated_at=? WHERE id=? AND state='sending'", (now(), change_id))
        raise RemoteScheduleError('Remote outcome is unknown; check YouTube Studio before proceeding') from None
