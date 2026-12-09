"""Durable TikTok draft-upload reservations and transitions; no network calls."""
import json
import uuid

from backend import credential_vault
from backend.events import now
from backend.persistence import connect


class TikTokUploadError(ValueError): pass


def initialize():
    from backend import publishing
    publishing.initialize()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS tiktok_upload_attempts (
          id TEXT PRIMARY KEY,publication_id TEXT NOT NULL,account_id TEXT NOT NULL,
          artifact_hash TEXT NOT NULL,source_hash TEXT NOT NULL,upload_path TEXT NOT NULL,upload_hash TEXT NOT NULL,
          metadata_revision INTEGER NOT NULL,metadata_snapshot TEXT NOT NULL,configuration_revision INTEGER NOT NULL,
          total_bytes INTEGER NOT NULL CHECK(total_bytes>0),chunk_size INTEGER NOT NULL CHECK(chunk_size>0),
          total_chunks INTEGER NOT NULL CHECK(total_chunks>0),offset INTEGER NOT NULL DEFAULT 0 CHECK(offset>=0 AND offset<=total_bytes),
          publish_id TEXT,session_cipher BLOB,state TEXT NOT NULL,fail_reason TEXT,
          created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS tiktok_upload_attempt_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,attempt_id TEXT NOT NULL,from_state TEXT,
          to_state TEXT NOT NULL,reason TEXT,occurred_at TEXT NOT NULL)''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS tiktok_attempt_created AFTER INSERT ON tiktok_upload_attempts
          BEGIN INSERT INTO tiktok_upload_attempt_events(attempt_id,from_state,to_state,reason,occurred_at)
          VALUES(NEW.id,NULL,NEW.state,NEW.fail_reason,NEW.updated_at); END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS tiktok_attempt_transition AFTER UPDATE OF state ON tiktok_upload_attempts
          WHEN OLD.state!=NEW.state BEGIN INSERT INTO tiktok_upload_attempt_events(attempt_id,from_state,to_state,reason,occurred_at)
          VALUES(NEW.id,OLD.state,NEW.state,NEW.fail_reason,NEW.updated_at); END''')


def public(row):
    value=dict(row)
    for name in ('session_cipher','source_hash','upload_path','upload_hash','metadata_snapshot'):
        value.pop(name,None)
    return value


def create(*,publication_id,account_id,artifact_hash,source_hash,upload_path,upload_hash,metadata_revision,
           metadata_snapshot,configuration_revision,total_bytes,chunk_size,total_chunks):
    initialize();stamp=now();ident=uuid.uuid4().hex
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        active=db.execute("SELECT state FROM tiktok_upload_attempts WHERE publication_id=? AND state NOT IN ('failed','cancelled') ORDER BY created_at DESC LIMIT 1",(publication_id,)).fetchone()
        if active:raise TikTokUploadError('An active TikTok attempt already exists')
        db.execute('''INSERT INTO tiktok_upload_attempts(id,publication_id,account_id,artifact_hash,source_hash,upload_path,
            upload_hash,metadata_revision,metadata_snapshot,configuration_revision,total_bytes,chunk_size,total_chunks,
            offset,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,'reserved',?,?)''',
            (ident,publication_id,account_id,artifact_hash,source_hash,upload_path,upload_hash,metadata_revision,
             json.dumps(metadata_snapshot,ensure_ascii=False,sort_keys=True),configuration_revision,total_bytes,chunk_size,
             total_chunks,stamp,stamp))
    return get(ident)


def get(attempt_id):
    initialize()
    with connect() as db:row=db.execute('SELECT * FROM tiktok_upload_attempts WHERE id=?',(attempt_id,)).fetchone()
    return public(row) if row else None


def internal(attempt_id):
    initialize()
    with connect() as db:
        row=db.execute('SELECT * FROM tiktok_upload_attempts WHERE id=?',(attempt_id,)).fetchone()
    return dict(row) if row else None


def raw(attempt_id):
    initialize()
    with connect() as db:return db.execute('SELECT * FROM tiktok_upload_attempts WHERE id=?',(attempt_id,)).fetchone()


def for_publication(publication_id):
    initialize()
    with connect() as db:row=db.execute('SELECT * FROM tiktok_upload_attempts WHERE publication_id=? ORDER BY created_at DESC LIMIT 1',(publication_id,)).fetchone()
    return public(row) if row else None


def history(attempt_id):
    initialize()
    with connect() as db:
        rows=db.execute('SELECT from_state,to_state,reason,occurred_at FROM tiktok_upload_attempt_events WHERE attempt_id=? ORDER BY id',(attempt_id,)).fetchall()
    return [dict(row) for row in rows]


def transition(attempt_id,from_states,to_state,reason=None,session=None,publish_id=None,offset=None):
    initialize()
    assignments='state=?,fail_reason=?,updated_at=?';values=[to_state,reason,now()]
    if session is not None:assignments+=',session_cipher=?';values.append(credential_vault.protect(session))
    if publish_id is not None:assignments+=',publish_id=?';values.append(publish_id)
    if offset is not None:assignments+=',offset=?';values.append(offset)
    placeholders=','.join('?' for _ in from_states)
    query=f'UPDATE tiktok_upload_attempts SET {assignments} WHERE id=? AND state IN ({placeholders})'
    values.append(attempt_id);values.extend(from_states)
    with connect() as db:changed=db.execute(query,values).rowcount
    if not changed:raise TikTokUploadError('TikTok upload state changed')
    return get(attempt_id)


def session(attempt_id):
    row=raw(attempt_id)
    if not row or not row['session_cipher']:raise TikTokUploadError('TikTok upload session is unavailable')
    return credential_vault.unprotect(row['session_cipher'])


def recover():
    initialize()
    with connect() as db:
        db.execute('''UPDATE tiktok_upload_attempts SET state='outcome_unknown',fail_reason='interrupted_request',
            updated_at=? WHERE state IN ('starting','sending_chunk')''',(now(),))
        db.execute("UPDATE tiktok_upload_attempts SET state='awaiting_status',updated_at=? WHERE state='checking_status'",(now(),))
