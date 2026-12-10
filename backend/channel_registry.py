"""Transactional channel identities and immutable configuration revisions.

The legacy engine remains authoritative for production until a strategy adapter
can consume the recorded configuration.  No credentials belong in this store.
"""
import json
import os
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone

from backend.persistence import connect
from backend.schemas import ChannelCreate, ChannelDraft
from backend.publishing_policy import serialize_operation

_migration_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _legacy():
    from postproduction import DEFAULTS
    return [
        ('colombia_antano', 'Colombia de antaño', 'Historia, cultura y memoria de Colombia.', 'topic', 'direct_t2v', DEFAULTS['colombia_antano']),
        ('timo', 'Las aventuras de Timo', 'Historias de aventura, valores y naturaleza.', 'story', 'reference_i2v', DEFAULTS['timo']),
    ]


def initialize():
    # The backend holds a process-wide instance lock. Serialize first migration
    # among request threads, and use SQLite's online backup to include WAL data.
    from backend import persistence
    with _migration_lock, connect() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='channels'").fetchone()
        if not exists:
            descriptor, temporary = tempfile.mkstemp(prefix=persistence.DATABASE.name + '.pre_channels_', suffix='.sqlite3', dir=persistence.DATABASE.parent)
            os.close(descriptor)
            try:
                with closing(sqlite3.connect(temporary)) as backup:
                    db.backup(backup)
            except Exception:
                os.unlink(temporary)
                raise
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS channels (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, created_at TEXT NOT NULL, modified_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0)')
        db.execute('CREATE TABLE IF NOT EXISTS channel_revisions (channel_id TEXT NOT NULL, revision INTEGER NOT NULL, config TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(channel_id, revision))')
        for ident, name, description, input_type, strategy, post in _legacy():
            if db.execute('SELECT 1 FROM channels WHERE id=?', (ident,)).fetchone():
                continue
            stamp = _now()
            config = ChannelDraft(name=name, description=description, input_type=input_type, strategy=strategy).model_dump()
            if ident == 'timo':
                config.update(default_scene_duration=10, narration_enabled=False, original_audio_enabled=False, subtitles=False, thumbnail=False)
            elif ident == 'colombia_antano':
                from audio_production import default_settings
                from backend.channel_assets import default_colombia_watermark
                audio = default_settings()
                config.update(research_strategy='colombia_historical', audio_voice=audio['voice'], audio_ambient_volume=audio['ambient_volume'], audio_ducking=audio['ducking'], watermark_enabled=True,
                              watermark=default_colombia_watermark())
            config = ChannelDraft.model_validate(config).model_dump()
            config['postproduction'] = post
            config['archived'] = False
            config['schema_version'] = 1
            db.execute('INSERT INTO channels VALUES (?,1,?,?,0)', (ident, stamp, stamp))
            db.execute('INSERT INTO channel_revisions VALUES (?,1,?,?)', (ident, json.dumps(config, ensure_ascii=False), stamp))


def normalized_config(ident, config):
    """Fill new fields without altering old revisions or legacy defaults."""
    values = {key:value for key,value in config.items() if key in ChannelDraft.model_fields}
    if ident != 'timo':
        # Generated MiniMax scene audio is omitted from every narrated delivery.
        values.update(original_audio_enabled=False, audio_ambient_volume=0.0)
    if ident == 'timo':
        # Preserve the legacy child-directed channel policy in normalized snapshots.
        config = {**config, 'publication_audience_required':'made_for_kids'}
        for key, value in {'narration_enabled':False, 'original_audio_enabled':False, 'subtitles':False,
                           'thumbnail':False, 'default_scene_duration':10}.items():
            values.setdefault(key, value)
    elif ident == 'colombia_antano':
        from audio_production import default_settings
        from backend.channel_assets import default_colombia_watermark
        audio = default_settings()
        for key, value in {'research_strategy':'colombia_historical', 'audio_voice':audio['voice'], 'audio_ambient_volume':audio['ambient_volume'],
                           'audio_ducking':audio['ducking'], 'watermark_enabled':True,
                           'watermark':default_colombia_watermark()}.items():
            values.setdefault(key, value)
        values.update(original_audio_enabled=False, audio_ambient_volume=0.0)
        if values.get('ambience_category') in (None, 'none'):
            values['ambience_category'] = 'auto'
        if values.get('sound_effects') is False:
            values['sound_effects'] = True
        if values.get('watermark_enabled') and not values.get('watermark'):
            values['watermark'] = default_colombia_watermark()
    if config.get('watermark') and 'watermark_enabled' not in values:
        values['watermark_enabled'] = True
    defaults = ChannelDraft.model_validate(values).model_dump()
    return {**defaults, **{key:value for key,value in config.items() if key not in ChannelDraft.model_fields}}


def _view(row):
    if row is None:
        return None
    config = normalized_config(row['id'], json.loads(row['config']))
    reference_ok = False
    if config.get('strategy') == 'reference_i2v' and config.get('reference_image'):
        from backend.channel_assets import reference_path
        from fastapi import HTTPException
        try: reference_path(config['reference_image']); reference_ok = True
        except HTTPException: pass
    available = row['id'] in ('colombia_antano', 'timo')
    if not available:
        from production_strategies import strategy
        try:
            capability = strategy(config.get('strategy'))
            limits = capability['duration_seconds']
            available = (capability['available_for_new_channels'] and config.get('input_type') in capability['input_types']
                         and config.get('generation_format') in capability['generation_format_ids']
                         and limits['min'] <= config['default_scene_duration'] <= limits['max']
                         and (not capability.get('lora_options') or config.get('i2v_lora') in capability['lora_options'])
                         and (not capability['requires_reference_image'] or reference_ok))
        except (ValueError, KeyError, TypeError):
            available = False
    return {**config, 'id': row['id'], 'revision': row['revision'], 'schema_version': 1,
            'created_at': row['created_at'], 'modified_at': row['modified_at'], 'archived': bool(row['archived']),
            'production_available': available}


def list_channels():
    initialize()
    with connect() as db:
        return [_view(row) for row in db.execute('SELECT c.*,r.config FROM channels c JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision ORDER BY c.created_at,c.id')]


def get(ident):
    initialize()
    with connect() as db:
        return _view(db.execute('SELECT c.*,r.config FROM channels c JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision WHERE c.id=?', (ident,)).fetchone())


def revisions(ident):
    initialize()
    with connect() as db:
        if not db.execute('SELECT 1 FROM channels WHERE id=?', (ident,)).fetchone():
            raise KeyError(ident)
        rows = db.execute('SELECT revision,config,created_at FROM channel_revisions WHERE channel_id=? ORDER BY revision DESC', (ident,))
        result = []
        for row in rows:
            config = json.loads(row['config'])
            result.append({'id':ident, 'revision':row['revision'], 'schema_version':config.get('schema_version', 1),
                           'created_at':row['created_at'], 'configuration':config})
        return result


def create(draft: ChannelCreate):
    initialize()
    stamp = _now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        config = draft.model_dump(exclude={'id'})
        config['archived'] = False
        config['schema_version'] = 1
        db.execute('INSERT INTO channels VALUES (?,1,?,?,0)', (draft.id, stamp, stamp))
        db.execute('INSERT INTO channel_revisions VALUES (?,1,?,?)', (draft.id, json.dumps(config, ensure_ascii=False), stamp))
    return get(draft.id)


def validate_legacy_configuration(ident, draft, config):
    if ident in ('timo', 'colombia_antano') and draft.generation_format != 'vertical':
        raise ValueError('Existing channels retain their vertical generation format')
    if ident in ('timo', 'colombia_antano') and (draft.strategy != config['strategy'] or draft.input_type != config['input_type']):
        raise ValueError('The existing production route cannot be changed yet')
    if ident == 'timo' and (draft.llm_provider not in (None, 'ollama') or draft.llm_reasoning is not None):
        raise ValueError('Timo planning supports configured Ollama models only')
    if ident == 'timo' and draft.research_strategy != 'none':
        raise ValueError('Timo does not support research')
    if ident == 'timo' and draft.narration_language is not None:
        raise ValueError('Timo does not support narration')
    if ident == 'colombia_antano' and draft.narration_language and draft.narration_language.split('-')[0] != 'es':
        raise ValueError('Colombia narration supports Spanish only')
    if ident == 'timo' and (draft.narration_enabled or draft.original_audio_enabled or draft.subtitles):
        raise ValueError('Timo does not support narration, original generated audio or subtitles')


@serialize_operation
def update(ident, expected, draft=None, archived=None):
    initialize()
    stamp = _now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT c.*,r.config FROM channels c JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision WHERE c.id=?', (ident,)).fetchone()
        if row is None:
            raise KeyError(ident)
        if row['revision'] != expected:
            raise sqlite3.IntegrityError('revision conflict')
        config = json.loads(row['config'])
        config.setdefault('schema_version', 1)
        if draft is not None:
            validate_legacy_configuration(ident, draft, config)
            config.update(draft.model_dump(exclude={'revision'}))
        if archived is not None:
            config['archived'] = archived
        revision = expected + 1
        db.execute('INSERT INTO channel_revisions VALUES (?,?,?,?)', (ident, revision, json.dumps(config, ensure_ascii=False), stamp))
        db.execute('UPDATE channels SET revision=?,modified_at=?,archived=? WHERE id=?', (revision, stamp, row['archived'] if archived is None else int(archived), ident))
    return get(ident)
