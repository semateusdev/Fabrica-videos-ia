"""Operational publication center: discovery, preparation and authorized execution.

Reuses the existing platform adapters, durable attempts, scheduler and policy
guards. This module never performs a remote write without an explicit,
persisted authorization bound to an immutable snapshot.
"""
import hashlib
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from backend import channel_registry, notifications, publishing, publishing_policy as policy
from backend.adapters.projects import project_path
from backend.config import PROJECTS
from backend.events import now
from backend.persistence import connect

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ('youtube', 'facebook', 'tiktok')
STATE_LABELS = {
    'ready': 'Listo para preparar',
    'pending_analysis': 'Preparando textos',
    'preparing': 'Preparando textos',
    'awaiting_authorization': 'Pendiente de autorizacion',
    'awaiting_user_approval': 'Pendiente de aprobacion',
    'scheduled_local': 'Programado (local)',
    'scheduled_remote': 'Programado (plataforma)',
    'uploading': 'Subiendo',
    'processing': 'Procesando',
    'uploaded_private': 'Enviado como privado',
    'uploaded_unlisted': 'Enviado como no listado',
    'published': 'Publicado',
    'failed': 'Fallido',
    'outcome_unknown': 'Resultado incierto',
    'manual_action_required': 'Requiere accion manual',
    'cancelled': 'Cancelado',
}


class PublicationError(ValueError):
    """Recoverable, user-facing publication error."""
    pass


def initialize():
    publishing.initialize()
    policy.initialize()
    notifications.initialize()
    from backend import (facebook_reels, manual_media, manual_reminders, publishing_scheduler,
                         tiktok_upload_state, youtube_upload_state)
    facebook_reels.initialize()
    youtube_upload_state.initialize()
    tiktok_upload_state.initialize()
    publishing_scheduler.initialize()
    manual_reminders.initialize()
    manual_media.initialize()


def _display(name):
    return {
        'youtube': 'YouTube',
        'facebook': 'Facebook',
        'tiktok': 'TikTok',
    }.get(name, name)


def account_name(db, platform, account_id):
    if not account_id:
        return None
    try:
        if platform == 'youtube':
            row = db.execute('SELECT channel_name FROM youtube_accounts WHERE channel_id=?', (account_id,)).fetchone()
            return row['channel_name'] if row else None
        if platform == 'facebook':
            row = db.execute('SELECT page_name FROM facebook_pages WHERE page_id=?', (account_id,)).fetchone()
            return row['page_name'] if row else None
        if platform == 'tiktok':
            row = db.execute('SELECT display_name FROM tiktok_accounts WHERE open_id=?', (account_id,)).fetchone()
            return row['display_name'] if row else None
    except Exception:
        return None
    return None


def destinations(channel):
    """Return which platforms have an enabled, executable destination for a channel.

    Reuses the persisted publishing settings and the connected account state so
    the UI only offers platforms that can actually be prepared and executed.
    """
    initialize()
    settings = publishing.settings_for(channel)
    model = publishing.PublishingSettings.model_validate({k: v for k, v in settings.items() if k != 'revision'})
    result = {}
    with connect() as db:
        for platform in PLATFORMS:
            options = model.platforms[platform]
            enabled = bool(model.enabled and options.enabled)
            ready = bool(model.enabled and options.enabled)
            reason = None
            if not model.enabled:
                ready, reason = False, 'La preparacion de publicaciones esta desactivada en el canal.'
            elif not options.enabled:
                ready, reason = False, f'La plataforma {_display(platform)} no esta habilitada en el canal.'
            account_id = options.account_id
            if ready and platform == 'youtube':
                row = db.execute('SELECT state,scopes FROM youtube_accounts WHERE channel_id=?', (account_id,)).fetchone()
                if not account_id or not row or row['state'] != 'connected':
                    ready, reason = False, 'Conecta una cuenta de YouTube con permiso de carga.'
                elif 'https://www.googleapis.com/auth/youtube.upload' not in json.loads(row['scopes'] or '[]'):
                    ready, reason = False, 'La cuenta de YouTube no tiene permiso de carga.'
            elif ready and platform == 'facebook':
                row = db.execute('SELECT state,publishing_ready FROM facebook_pages WHERE page_id=?', (account_id,)).fetchone()
                if not account_id or not row or row['state'] != 'connected' or not row['publishing_ready']:
                    ready, reason = False, 'Conecta una pagina de Facebook con permiso para publicar Reels.'
            elif ready and platform == 'tiktok':
                if account_id:
                    row = db.execute('SELECT state,scopes FROM tiktok_accounts WHERE open_id=?', (account_id,)).fetchone()
                    if not row or row['state'] != 'connected':
                        ready, reason = False, 'Reconecta la cuenta de TikTok.'
                    elif 'video.upload' not in json.loads(row['scopes'] or '[]'):
                        reason = 'La cuenta de TikTok no tiene el permiso video.upload; se prepara para exportacion manual.'
                else:
                    reason = 'Sin cuenta de TikTok: la publicacion se prepara para exportacion manual.'
            # Any enabled platform can be prepared from a historical export. The
            # destination account may be linked later; execution still requires
            # a connected account and a renewed authorization.
            preparable = enabled
            result[platform] = {'platform': platform, 'label': _display(platform), 'ready': ready,
                                'enabled': enabled, 'preparable': preparable,
                                'account_id': account_id, 'reason': reason}
    return result


# ---------------------------------------------------------------------------
# Discovery: existing completed exports
# ---------------------------------------------------------------------------

def _final_export(channel, project):
    """Return the best verified final export relative path for a project.

    Only reads the manifest/registry already produced by the production
    pipeline. Never regenerates media. Prefers a postproduction export, then
    the assembly, then the narrated final.
    """
    try:
        root = project_path(channel, project)
    except Exception:
        return None
    metadata = {}
    try:
        metadata = json.loads((root / 'proyecto.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if str(metadata.get('status') or '') not in ('completed',):
        return None
    candidates = []
    post = root / 'postproduction'
    if post.is_dir():
        for path in sorted(post.glob('*.mp4'), key=lambda p: p.stat().st_mtime, reverse=True):
            manifest = path.with_suffix('.json')
            if manifest.is_file():
                candidates.append(path)
    for folder in ('final',):
        base = root / folder
        if base.is_dir():
            for path in sorted(base.glob('*.mp4'), key=lambda p: p.stat().st_mtime, reverse=True):
                candidates.append(path)
    for path in candidates:
        try:
            if path.stat().st_size > 0:
                return path.relative_to(root).as_posix()
        except OSError:
            continue
    return None


def completed_exports(channel=None):
    """List completed project exports that exist and are readable, no regeneration."""
    initialize()
    result = []
    channels = [channel] if channel else [item['id'] for item in channel_registry.list_channels()]
    destination_cache = {}
    for ident in channels:
        folder = PROJECTS / ident
        if not folder.is_dir():
            continue
        for project in folder.iterdir():
            if not project.is_dir() or not (project / 'proyecto.json').is_file():
                continue
            export = _final_export(ident, project.name)
            if not export:
                continue
            try:
                meta = json.loads((project / 'proyecto.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                meta = {}
            if ident not in destination_cache:
                destination_cache[ident] = destinations(ident)
            result.append({
                'channel_id': ident,
                'project_id': project.name,
                'title': str(meta.get('name') or meta.get('topic') or project.name)[:120],
                'artifact_path': export,
                'updated': (project / 'proyecto.json').stat().st_mtime,
                'created_at': meta.get('created_at'),
                'destinations': destination_cache[ident],
            })
    return sorted(result, key=lambda item: item['updated'], reverse=True)


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


# ---------------------------------------------------------------------------
# Preparation
# ---------------------------------------------------------------------------

def prepare(channel, project, platforms, *, metadata=None, requested_by='user'):
    """Create one publication per selected platform for an existing export.

    Idempotent: if a non-cancelled publication exists for the same
    (channel, project, platform, artifact) it is returned instead of duplicated.
    """
    initialize()
    if channel_registry.get(channel) is None:
        raise PublicationError('Canal no encontrado')
    if not isinstance(platforms, (list, tuple)) or not platforms:
        raise PublicationError('Selecciona al menos una plataforma')
    selected = []
    for platform in platforms:
        if platform not in PLATFORMS:
            raise PublicationError('Plataforma no soportada')
        if platform not in selected:
            selected.append(platform)
    settings = publishing.settings_for(channel)
    settings_model = publishing.PublishingSettings.model_validate({k: v for k, v in settings.items() if k != 'revision'})
    for platform in selected:
        options = settings_model.platforms[platform]
        if not options.enabled:
            raise PublicationError(f'Activa la plataforma {_display(platform)} en la configuracion del canal')

    export = _final_export(channel, project)
    if not export:
        raise PublicationError('No hay una exportacion final verificable')
    path = project_path(channel, project) / export
    if not path.is_file() or path.stat().st_size <= 0:
        raise PublicationError('La exportacion final no esta disponible')
    artifact_hash = digest(path)
    revision = settings['revision']
    # Resolve display data before opening the write transaction: these helpers
    # open their own SQLite transaction and must never nest inside BEGIN IMMEDIATE.
    channel_name = _channel_name(channel)
    default_title = _project_title(channel, project) or project
    created = []
    stamp = now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for platform in selected:
            options = settings_model.platforms[platform]
            existing = db.execute('''SELECT id FROM publications WHERE channel_id=? AND project_id=? AND platform=?
                AND artifact_hash=? AND state!='cancelled' ORDER BY created_at DESC LIMIT 1''',
                (channel, project, platform, artifact_hash)).fetchone()
            if existing:
                created.append(_view(db, existing['id']))
                continue
            publication_id = uuid.uuid4().hex
            mode = options.effective_mode()
            state = 'manual_action_required' if platform == 'tiktok' else 'awaiting_authorization'
            if platform == 'tiktok' and not options.account_id:
                state = 'manual_action_required'
            title = str((metadata or {}).get('title') or default_title)[:100]
            title = title.replace('<', '').replace('>', '').strip()
            seed = {'title': title, 'description': '', 'hashtags': []}
            if mode == 'MANUAL':
                state = 'awaiting_authorization' if platform != 'tiktok' else 'manual_action_required'
            db.execute('''INSERT INTO publications
                (id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,configuration_revision,
                 state,created_at,updated_at,metadata,metadata_revision,recommended_at,recommendation_timezone,
                 rationale,analysis_state,metadata_source,editorial_snapshot,authorization_source)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (publication_id, channel, project, platform, options.account_id, artifact_hash, export, revision,
                 state, stamp, stamp, json.dumps(seed, ensure_ascii=False), 1, None, settings_model.timezone,
                 'Sin recomendacion aun; el agente preparara el texto.', 'pending' if settings_model.agent_mode == 'local' else 'fallback',
                 'fallback', json.dumps({'publishing_language': settings_model.publishing_language,
                                          'target_countries': settings_model.target_countries,
                                          'metadata_instruction': settings_model.metadata_instructions.get(platform, ''),
                                          'remote_fallback_enabled': settings_model.remote_fallback_enabled,
                                          'remote_fallback_project_limit': settings_model.remote_fallback_project_limit},
                                         ensure_ascii=False), requested_by))
            _recommend(db, publication_id, channel, platform, options.account_id, settings_model)
            notifications.add_preparation(db, publication_id, channel, channel_name, project,
                                          title, platform, state)
            if platform == 'tiktok':
                from backend import manual_media
                manual_media.enqueue(db, publication_id)
                if settings_model.manual_reminders:
                    from backend import manual_reminders
                    recommended = db.execute('SELECT recommended_at FROM publications WHERE id=?', (publication_id,)).fetchone()
                    slot = None
                    if recommended and recommended['recommended_at']:
                        try:
                            slot = datetime.fromisoformat(recommended['recommended_at'])
                        except ValueError:
                            slot = None
                    manual_reminders.add_initial(db, publication_id, slot)
            created.append(_view(db, publication_id))
    return created


def _connected_accounts(db, platform):
    """Return only currently connected, publication-capable destinations."""
    if platform == "youtube":
        from backend import youtube_auth
        rows = db.execute("SELECT channel_id,channel_name,scopes,state FROM youtube_accounts ORDER BY channel_name,channel_id").fetchall()
        return [{"account_id": row["channel_id"], "name": row["channel_name"],
                 "usable": row["state"] == "connected" and youtube_auth.UPLOAD_SCOPE in json.loads(row["scopes"] or "[]"),
                 "reason": None if row["state"] == "connected" and youtube_auth.UPLOAD_SCOPE in json.loads(row["scopes"] or "[]")
                           else ("La cuenta no esta conectada." if row["state"] != "connected" else "La cuenta no tiene permiso de carga.")}
                for row in rows]
    if platform == "facebook":
        rows = db.execute("SELECT page_id,page_name,state,publishing_ready FROM facebook_pages ORDER BY page_name,page_id").fetchall()
        return [{"account_id": row["page_id"], "name": row["page_name"],
                 "usable": row["state"] == "connected" and bool(row["publishing_ready"]),
                 "reason": None if row["state"] == "connected" and row["publishing_ready"] else "La pagina no tiene permiso para publicar Reels."}
                for row in rows]
    if platform == "tiktok":
        from backend import tiktok_auth
        rows = db.execute("SELECT open_id,display_name,environment,scopes,state FROM tiktok_accounts ORDER BY display_name,open_id").fetchall()
        prepared = []
        for row in rows:
            granted = tiktok_auth.UPLOAD_SCOPE in json.loads(row["scopes"] or "[]")
            usable = row["state"] == "connected" and granted
            prepared.append({"account_id": row["open_id"], "name": row["display_name"],
                "environment": row["environment"], "upload_ready": usable, "usable": usable,
                "reason": None if usable else ("La cuenta no esta conectada." if row["state"] != "connected"
                          else "La cuenta no tiene el permiso video.upload; se prepara para exportacion manual.")})
        return prepared
    return []


def accounts(channel=None, platform=None):
    """List connected destinations that can be linked to a publication."""
    if platform is not None and platform not in PLATFORMS:
        raise PublicationError("Plataforma no soportada")
    initialize()
    # Account tables may not exist yet if the user never opened that integration.
    from backend import facebook_auth, tiktok_auth, youtube_auth
    for module in (youtube_auth, facebook_auth, tiktok_auth):
        module.initialize()
    names = (PLATFORMS if not platform else (platform,))
    with connect() as db:
        result = {name: {"items": _connected_accounts(db, name), "channel_account_id": None} for name in names}
    if channel:
        settings = publishing.settings_for(channel)
        for name in names:
            result[name]["channel_account_id"] = settings["platforms"][name].get("account_id")
    return result


def set_account(publication_id, account_id, *, confirmed):
    """Link a publication to a connected destination without duplicating it.

    The channel destination and publication revision change together so the
    platform adapters, which require the publication account to equal the
    channel destination, can execute after a renewed authorization.
    """
    if confirmed is not True:
        raise PublicationError("Se requiere confirmacion explicita")
    if not isinstance(account_id, str) or not account_id.strip():
        raise PublicationError("Selecciona una cuenta")
    initialize()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM publications WHERE id=?", (publication_id,)).fetchone()
        if not row:
            raise PublicationError("Publicacion no encontrada")
        if row["state"] not in ("pending_analysis", "preparing", "awaiting_authorization", "awaiting_user_approval",
                                "manual_action_required", "failed"):
            raise PublicationError("La cuenta no se cambia en el estado actual de la publicacion")
        keys = row.keys()
        if row["state"] == "failed" and "remote_id" in keys and row["remote_id"]:
            raise PublicationError("Revisa o reconcilia el fallo remoto antes de cambiar el destino")
        candidates = _connected_accounts(db, row["platform"])
        target = next((item for item in candidates if item["account_id"] == account_id), None)
        if not target:
            raise PublicationError("La cuenta no pertenece a la plataforma de esta publicacion")
        if not target["usable"] or (row["platform"] == "tiktok" and not target.get("upload_ready")):
            raise PublicationError(target.get("reason") or "La cuenta no esta disponible para publicar")
        settings_row = db.execute("SELECT revision,settings FROM publishing_settings WHERE channel_id=?",
                                  (row["channel_id"],)).fetchone()
        if not settings_row:
            raise PublicationError("Configura la publicacion del canal antes de asignar la cuenta")
        current = {"revision": settings_row["revision"], **json.loads(settings_row["settings"])}
        model = publishing.PublishingSettings.model_validate({k: v for k, v in current.items() if k != "revision"})
        if not model.enabled or not model.platforms[row["platform"]].enabled:
            raise PublicationError("Habilita la plataforma en la configuracion del canal antes de asignar la cuenta")
        model.platforms[row["platform"]].account_id = account_id
        stamp = now()
        # A new destination invalidates any automatic channel consent.
        db.execute("DELETE FROM youtube_auto_authorizations WHERE channel_id=?", (row["channel_id"],))
        db.execute("DELETE FROM facebook_auto_authorizations WHERE channel_id=?", (row["channel_id"],))
        revision = current["revision"] + 1
        db.execute("INSERT INTO publishing_settings VALUES(?,?,?,?) ON CONFLICT(channel_id) DO UPDATE SET revision=excluded.revision,settings=excluded.settings,updated_at=excluded.updated_at",
                   (row["channel_id"], revision, model.model_dump_json(), stamp))
        db.execute("""UPDATE publications SET account_id=?,destination_name=?,configuration_revision=?,
            publication_revision=publication_revision+1,authorized_at=NULL,authorization_source='account_change',
            state=?,updated_at=? WHERE id=?""", (account_id, target["name"], revision,
                 "manual_action_required" if row["platform"] == "tiktok" else "awaiting_authorization", stamp, publication_id))
        notifications.add_publication_event(db, publication_id, "account_assigned",
                                            "La cuenta de destino cambio. Autoriza de nuevo el texto y el horario.",
                                            f"account-assigned:{publication_id}:{account_id}:{revision}")
    resuggest(publication_id)
    return _publication(publication_id)


def scheduling_recommendation(channel, platform, account_id=None, *, exclude_publication=None):
    """Return the recommended slot and honest rationale for a destination."""
    initialize()
    current = publishing.settings_for(channel)
    model = publishing.PublishingSettings.model_validate({k: v for k, v in current.items() if k != "revision"})
    with connect() as db:
        if account_id:
            rows = db.execute("""SELECT recommended_at FROM publications WHERE channel_id=? AND platform=?
                AND recommended_at IS NOT NULL AND state!='cancelled' AND id!=? AND account_id=?""",
                (channel, platform, exclude_publication or "", account_id)).fetchall()
        else:
            rows = db.execute("""SELECT recommended_at FROM publications WHERE channel_id=? AND platform=?
                AND recommended_at IS NOT NULL AND state!='cancelled' AND id!=? AND account_id IS NULL""",
                (channel, platform, exclude_publication or "")).fetchall()
    occupied = []
    for row in rows:
        try:
            value = datetime.fromisoformat(row["recommended_at"])
            if value.utcoffset() is not None:
                occupied.append(value)
        except (TypeError, ValueError):
            continue
    slot = publishing.choose_time(model, datetime.now(timezone.utc), occupied)
    rationale = ("Recomendacion basada en las ventanas horarias configuradas; no hay evidencia historica de audiencia."
                 if slot else "No hay una franja disponible en el horizonte configurado.")
    return {"recommended_at": slot.isoformat() if slot else None,
            "recommendation_timezone": model.timezone, "rationale": rationale}


def resuggest(publication_id):
    """Recompute the deterministic recommendation after a destination change."""
    initialize()
    with connect() as db:
        row = db.execute("SELECT channel_id,platform,account_id FROM publications WHERE id=?", (publication_id,)).fetchone()
    if not row:
        raise PublicationError("Publicacion no encontrada")
    result = scheduling_recommendation(row["channel_id"], row["platform"], row["account_id"], exclude_publication=publication_id)
    with connect() as db:
        db.execute("UPDATE publications SET recommended_at=?,recommendation_timezone=?,rationale=?,updated_at=? WHERE id=?",
                   (result["recommended_at"], result["recommendation_timezone"], result["rationale"], now(), publication_id))
    return result


def _project_title(channel, project):
    try:
        root = project_path(channel, project)
        meta = json.loads((root / 'proyecto.json').read_text(encoding='utf-8'))
        return meta.get('name') or meta.get('topic') or project
    except Exception:
        return project


def _channel_name(channel):
    try:
        item = channel_registry.get(channel)
        return str(item.get('name') or channel)[:120] if item else channel
    except Exception:
        return channel


def _recommend(db, publication_id, channel, platform, account_id, settings):
    """Compute a recommendation and persist rationale; analytics only if available."""
    occupied = []
    if account_id:
        rows = db.execute('''SELECT recommended_at FROM publications WHERE channel_id=? AND platform=?
            AND recommended_at IS NOT NULL AND state!='cancelled' AND id!=? AND account_id=?''',
            (channel, platform, publication_id, account_id)).fetchall()
    else:
        rows = db.execute('''SELECT recommended_at FROM publications WHERE channel_id=? AND platform=?
            AND recommended_at IS NOT NULL AND state!='cancelled' AND id!=? AND account_id IS NULL''',
            (channel, platform, publication_id)).fetchall()
    for row in rows:
        try:
            value = datetime.fromisoformat(row['recommended_at'])
            if value.utcoffset() is not None:
                occupied.append(value)
        except (TypeError, ValueError):
            continue
    slot = publishing.choose_time(settings, datetime.now(timezone.utc), occupied)
    rationale = ('Recomendacion basada en las ventanas horarias configuradas; no hay evidencia historica de audiencia.'
                 if slot else 'No hay una franja disponible en el horizonte configurado.')
    db.execute('''UPDATE publications SET recommended_at=?,recommendation_timezone=?,rationale=? WHERE id=?''',
               (slot.isoformat() if slot else None, settings.timezone, rationale, publication_id))


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------

def _metadata_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _next_publication_revision(db, row):
    """Return a safe next revision for the publication identity tuple."""
    current = db.execute('''SELECT MAX(publication_revision) FROM publications
        WHERE channel_id=? AND project_id=? AND platform=?''',
        (row['channel_id'], row['project_id'], row['platform'])).fetchone()[0]
    return max(int(row['publication_revision'] or 1) + 1, int(current or 0) + 1)


def authorize(publication_id, *, confirmed, visibility=None, schedule_intent=None, source='app'):
    """Persist an immutable authorization snapshot for one publication.

    Requires current metadata analysis to be finished and the exact metadata,
    artifact and destination to be unchanged since the UI read them.
    """
    if confirmed is not True:
        raise PublicationError('Se requiere confirmacion explicita')
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        if not row:
            raise PublicationError('Publicacion no encontrada')
        recoverable = row['state'] == 'scheduled_local' and not row['remote_id']
        if row['state'] not in ('awaiting_authorization', 'awaiting_user_approval', 'manual_action_required') and not recoverable:
            raise PublicationError('La publicacion no admite autorizacion en su estado actual')
        if row['analysis_state'] in ('pending', 'running'):
            raise PublicationError('El texto aun se esta preparando')
        settings = publishing.settings_for(row['channel_id'])
        options = publishing.PublishingSettings.model_validate({k: v for k, v in settings.items() if k != 'revision'}).platforms[row['platform']]
        if row['platform'] in ('youtube', 'facebook'):
            if not settings.get('enabled') or not options.enabled:
                raise PublicationError('Activa la preparacion para esta plataforma en el canal')
            if not options.account_id or options.account_id != row['account_id']:
                raise PublicationError('Selecciona la cuenta de destino en el canal')
        metadata = json.loads(row['metadata'] or '{}')
        if not metadata.get('title'):
            raise PublicationError('El titulo de la publicacion esta vacio')
        stamp = now()
        current_revision = settings['revision']
        if row['configuration_revision'] != current_revision:
            # Settings changed after this publication was prepared. Bind the new
            # snapshot to the current revision and keep any old authorization invalid.
            revision = _next_publication_revision(db, row)
            db.execute('''UPDATE publications SET configuration_revision=?,publication_revision=?,
                authorized_at=NULL,authorization_source=NULL,updated_at=? WHERE id=?''',
                (current_revision, revision, stamp, publication_id))
            row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        db.execute('''INSERT INTO publication_authorizations
            (id,publication_id,platform,account_id,artifact_hash,metadata_revision,configuration_revision,
             metadata_digest,visibility,schedule_intent,source,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (uuid.uuid4().hex, publication_id, row['platform'], row['account_id'], row['artifact_hash'],
             row['metadata_revision'], current_revision, _metadata_digest(metadata),
             visibility, schedule_intent, source, stamp))
        db.execute('''UPDATE publications SET authorization_source=?,authorized_at=?,updated_at=?,
            publication_visibility=COALESCE(?,publication_visibility) WHERE id=?''',
                   (source, stamp, stamp, visibility, publication_id))
        notifications.add_publication_event(db, publication_id, 'authorization_accepted',
                                            'La autorizacion quedo registrada para el texto y destino actuales.',
                                            f'authorized:{publication_id}:{row["metadata_revision"]}:{stamp}')
    return _publication(publication_id)


def verify_authorization(publication_id):
    with connect() as db:
        row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        authorization = db.execute('''SELECT * FROM publication_authorizations WHERE publication_id=?
            ORDER BY created_at DESC LIMIT 1''', (publication_id,)).fetchone()
    if not row or not authorization:
        return False
    current_revision = publishing.settings_for(row['channel_id']).get('revision')
    metadata = json.loads(row['metadata'] or '{}')
    return (authorization['artifact_hash'] == row['artifact_hash']
            and authorization['metadata_revision'] == row['metadata_revision']
            and authorization['configuration_revision'] == row['configuration_revision']
            and row['configuration_revision'] == current_revision
            and authorization['configuration_revision'] == current_revision
            and authorization['metadata_digest'] == _metadata_digest(metadata)
            and (authorization['account_id'] or None) == (row['account_id'] or None))


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

def _view(db, publication_id):
    row = db.execute('''SELECT id,channel_id,project_id,platform,account_id,artifact_hash,
        configuration_revision,publication_revision,state,created_at,updated_at,metadata,metadata_revision,
        recommended_at,recommendation_timezone,rationale,media_report,analysis_state,metadata_source,
        published_at,public_url,remote_id,remote_scheduled_at,authorization_source,authorized_at,blocked_reason,
        last_error,destination_name,
        (SELECT s.scheduled_at FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_scheduled_at,
        (SELECT s.state FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_schedule_state,
        (SELECT r.due_at FROM manual_publication_reminders r WHERE r.publication_id=publications.id AND r.state='pending') AS manual_reminder_at
        FROM publications WHERE id=?''', (publication_id,)).fetchone()
    return _present(db, row)


def _present(db, row):
    if not row:
        return None
    item = dict(row)
    item.pop('artifact_path', None)
    item['metadata'] = json.loads(item['metadata']) if item['metadata'] else None
    item['media_report'] = json.loads(item['media_report']) if item['media_report'] else None
    item['destination_name'] = item.get('destination_name') or account_name(db, item['platform'], item['account_id'])
    item['authorized'] = bool(item.get('authorized_at'))
    item['state_label'] = STATE_LABELS.get(item['state'], item['state'])
    item['platform_label'] = _display(item['platform'])
    item['available_actions'] = _actions(item)
    return item


def _actions(item):
    state = item['state']
    actions = []
    if state in ('awaiting_authorization', 'awaiting_user_approval', 'manual_action_required'):
        actions += ['authorize', 'schedule', 'publish_now', 'edit_metadata', 'validate_media']
    if state in ('scheduled_local', 'scheduled_remote') or item.get('local_scheduled_at'):
        actions += ['reschedule', 'cancel']
    if state in ('published',):
        actions += ['open_publication']
    if state in ('failed', 'outcome_unknown', 'manual_action_required'):
        actions += ['retry', 'review']
    if item['platform'] == 'tiktok' and state not in ('published', 'cancelled'):
        actions += ['tiktok_complete']
    return sorted(set(actions))


def list_publications(channel=None, platform=None, account_id=None, state=None, date_from=None, date_to=None):
    initialize()
    clauses = []
    values = []
    if channel:
        clauses.append('channel_id=?'); values.append(channel)
    if platform:
        clauses.append('platform=?'); values.append(platform)
    if account_id:
        clauses.append('account_id=?'); values.append(account_id)
    if state:
        clauses.append('state=?'); values.append(state)
    if date_from:
        clauses.append('created_at>=?'); values.append(date_from)
    if date_to:
        clauses.append('created_at<=?'); values.append(date_to)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    with connect() as db:
        rows = db.execute('''SELECT id,channel_id,project_id,platform,account_id,artifact_hash,
            configuration_revision,publication_revision,state,created_at,updated_at,metadata,metadata_revision,
            recommended_at,recommendation_timezone,rationale,media_report,analysis_state,metadata_source,
            published_at,public_url,remote_id,remote_scheduled_at,authorization_source,authorized_at,blocked_reason,
            last_error,destination_name,
            (SELECT s.scheduled_at FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_scheduled_at,
            (SELECT s.state FROM publishing_schedules s WHERE s.publication_id=publications.id AND s.state IN ('scheduled','running')) AS local_schedule_state,
            (SELECT r.due_at FROM manual_publication_reminders r WHERE r.publication_id=publications.id AND r.state='pending') AS manual_reminder_at
            FROM publications''' + where + ' ORDER BY created_at DESC,id', tuple(values)).fetchall()
        return [_present(db, row) for row in rows]


def _publication(publication_id):
    initialize()
    with connect() as db:
        row = db.execute('SELECT id FROM publications WHERE id=?', (publication_id,)).fetchone()
        return _view(db, row['id']) if row else None


def _execution_row(publication_id):
    """Internal execution state, including visibility; never returned by the API."""
    with connect() as db:
        return db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _ensure_authorized(publication_id):
    if not verify_authorization(publication_id):
        raise PublicationError('La configuraci\u00f3n del canal cambi\u00f3 o la autorizaci\u00f3n venci\u00f3. Autoriza de nuevo este destino.')
    with connect() as db:
        row = db.execute('SELECT channel_id,platform,account_id FROM publications WHERE id=?', (publication_id,)).fetchone()
    if not row:
        raise PublicationError('Publicacion no encontrada')
    settings = publishing.settings_for(row['channel_id'])
    options = publishing.PublishingSettings.model_validate({k: v for k, v in settings.items() if k != 'revision'}).platforms[row['platform']]
    if not settings.get('enabled') or not options.enabled or options.account_id != row['account_id']:
        raise PublicationError('La configuracion del canal ya no permite publicar en este destino')


def _ensure_media(publication_id):
    """Inspect the exact export before any remote write; cache by artifact hash."""
    from backend import publishing_media
    with connect() as db:
        row = db.execute('SELECT artifact_hash,media_report FROM publications WHERE id=?', (publication_id,)).fetchone()
    if not row:
        raise PublicationError('Publicacion no encontrada')
    report = None
    try:
        report = json.loads(row['media_report']) if row['media_report'] else None
    except ValueError:
        report = None
    if not report or report.get('artifact_hash') != row['artifact_hash'] or not report.get('checks'):
        try:
            publishing_media.inspect(publication_id)
        except Exception as exc:
            raise PublicationError(f'No se pudo verificar el video: {str(exc)[:120]}') from None
        with connect() as db:
            row = db.execute('SELECT media_report FROM publications WHERE id=?', (publication_id,)).fetchone()
        report = json.loads(row['media_report']) if row and row['media_report'] else None
    if not report:
        raise PublicationError('El video requiere verificacion antes de publicar')
    failed = [item.get('code') for item in report.get('checks', []) if item.get('status') == 'fail']
    if failed:
        raise PublicationError('El video no cumple los requisitos: ' + ', '.join(str(x) for x in failed))
    return report


def _reserve_youtube(row, mode, publish_at):
    from backend import youtube_upload_service
    _ensure_media(row['id'])
    privacy = row['publication_visibility'] or 'public'
    if privacy not in ('public', 'unlisted', 'private'):
        privacy = 'public'
    if publish_at is not None:
        # YouTube only accepts publishAt together with private visibility.
        # The video becomes public/unlisted at the scheduled instant.
        privacy = 'private'
    with connect() as db:
        channel = db.execute('''SELECT r.config FROM channels c JOIN channel_revisions r
            ON r.channel_id=c.id AND r.revision=c.revision WHERE c.id=?''', (row['channel_id'],)).fetchone()
    audience_required = None
    if channel and channel['config']:
        try:
            audience_required = json.loads(channel['config']).get('publication_audience_required')
        except ValueError:
            audience_required = None
    settings = publishing.settings_for(row['channel_id'])
    classification = settings.get('audience_classification', 'unset')
    made_for_kids = classification == 'made_for_kids'
    if classification == 'unset' or (audience_required and classification != audience_required):
        raise PublicationError('Define la clasificación de audiencia del canal en Configuración antes de publicar en YouTube')
    try:
        attempt = youtube_upload_service.approve(
            row['id'], account_id=row['account_id'], artifact_hash=row['artifact_hash'],
            metadata_revision=row['metadata_revision'], configuration_revision=row['configuration_revision'],
            category_id='22', privacy=privacy, made_for_kids=made_for_kids,
            contains_synthetic_media=True, publish_at=publish_at, confirmed=True)
    except Exception as exc:
        raise PublicationError(f'YouTube: {youtube_upload_service.approval_error(exc)}') from None
    return attempt


def _reserve_facebook(row, mode, publish_at):
    from backend import facebook_reels
    _ensure_media(row['id'])
    def approve():
        return facebook_reels.approve(
            row['id'], account_id=row['account_id'], artifact_hash=row['artifact_hash'],
            metadata_revision=row['metadata_revision'], configuration_revision=row['configuration_revision'],
            is_ai_generated=True,
            video_state='SCHEDULED' if publish_at else ('DRAFT' if (row['publication_visibility'] or 'public') == 'private' else 'PUBLISHED'),
            scheduled_publish_time=publish_at if publish_at else None, confirmed=True)
    try:
        return approve()
    except Exception as exc:
        mapped = facebook_reels.approval_error(exc)
        retryable = mapped == facebook_reels.APPROVAL_FALLBACK or bool(getattr(exc, 'temporary', False))
        _LOGGER.warning('Facebook approval failed for publication %s (%s): %s',
                        row['id'], type(exc).__name__, exc)
        if not retryable:
            raise PublicationError(f'Facebook: {mapped}') from None
        # Approval only validates and reserves a local attempt. A single retry
        # is safe for transient Meta or SQLite failures and cannot duplicate a
        # remote publication.
        try:
            existing = facebook_reels.for_publication(row['id'])
        except Exception:
            existing = None
        if existing:
            return existing
        time.sleep(0.5)
        try:
            return approve()
        except Exception as retry_exc:
            _LOGGER.exception('Facebook approval retry failed for publication %s', row['id'])
            raise PublicationError(f'Facebook: {facebook_reels.approval_error(retry_exc)}') from None


def _reserve_tiktok(row):
    from backend import tiktok_upload_service
    _ensure_media(row['id'])
    try:
        return tiktok_upload_service.approve(
            row['id'], account_id=row['account_id'], artifact_hash=row['artifact_hash'],
            metadata_revision=row['metadata_revision'], configuration_revision=row['configuration_revision'],
            confirmed=True)
    except Exception as exc:
        raise PublicationError(f'TikTok: {tiktok_upload_service.approval_error(exc)}') from None


def _run_youtube(row, attempt, scheduled_at=None):
    """Start once and continue acknowledged chunks; never replay a session."""
    from backend import youtube_upload_service
    try:
        current = youtube_upload_service.start(attempt['id'])
        for _ in range(400):
            if current['state'] != 'session_ready':
                break
            current = youtube_upload_service.send_next(attempt['id'])
        return {'attempt': attempt['id'], 'state': current['state']}
    except Exception as exc:
        _LOGGER.exception('YouTube execution failed for publication %s', row['id'])
        raise PublicationError(f'YouTube: {youtube_upload_service.approval_error(exc)}') from None


def _run_facebook(row, attempt, scheduled_at=None):
    from backend import facebook_reels
    labels = {'start': 'iniciar la carga', 'upload': 'subir el video', 'finish': 'finalizar la programacion'}
    for action in ('start', 'upload', 'finish'):
        try:
            facebook_reels.action(attempt['id'], action)
        except Exception as exc:
            _LOGGER.exception('Facebook %s failed for publication %s', action, row['id'])
            raise PublicationError(
                f'Facebook: no se pudo {labels[action]}. {facebook_reels.approval_error(exc)}') from None
    return {'attempt': attempt['id'], 'state': 'processing'}


def _run_tiktok(row, attempt):
    with connect() as db:
        notifications.add_publication_event(db, row['id'], 'tiktok_completion_required',
                                            'TikTok recibio el borrador. La publicacion final se completa dentro de TikTok.',
                                            f'tiktok-completion:{row["id"]}')
    return {'attempt': attempt['id'], 'requires_user_completion': True,
            'message': 'Envia el borrador a la bandeja de TikTok y completa la publicacion en la app.'}


def _set_state(publication_id, state, error=None):
    with connect() as db:
        db.execute('UPDATE publications SET state=?,last_error=COALESCE(?,last_error),updated_at=? WHERE id=?',
                   (state, error, now(), publication_id))


@policy.serialize_operation
def publish_now(publication_id, *, confirmed, source='app'):
    if confirmed is not True:
        raise PublicationError('Se requiere confirmacion explicita')
    _ensure_authorized(publication_id)
    row = _execution_row(publication_id)
    if not row:
        raise PublicationError('Publicacion no encontrada')
    if row['platform'] == 'tiktok':
        raise PublicationError('TikTok no permite publicacion automatica; inicia la carga del borrador.')
    if row['state'] == 'published':
        raise PublicationError('La publicacion ya esta confirmada')
    if _reset_for_new_attempt(publication_id, row['platform']):
        row = _execution_row(publication_id)
    try:
        if row['platform'] == 'youtube':
            attempt = _reserve_youtube(row, 'now', None)
        else:
            attempt = _reserve_facebook(row, 'now', None)
    except PublicationError:
        _set_state(publication_id, 'failed', 'No se pudo iniciar la publicacion')
        raise
    with connect() as db:
        notifications.add_publication_event(db, publication_id, 'uploading',
                                            'La publicacion comenzo; la plataforma debe confirmarla.',
                                            f'uploading:{publication_id}:{attempt["id"]}')
    if row['platform'] == 'youtube':
        return _run_youtube(row, attempt, None)
    return _run_facebook(row, attempt, None)


def _release_unstarted_attempts(publication_id, platform):
    """Remove attempts that never contacted the platform so a new time can be authorized."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if platform == 'youtube':
            rows = db.execute("""SELECT id FROM youtube_upload_attempts WHERE publication_id=?
                AND state='reserved' AND remote_id IS NULL AND offset=0 AND session_cipher IS NULL
                AND NOT EXISTS (SELECT 1 FROM publishing_schedules ps WHERE ps.attempt_id=youtube_upload_attempts.id
                                AND ps.state IN ('running','uploaded'))""",
                (publication_id,)).fetchall()
            for row in rows:
                db.execute('DELETE FROM youtube_upload_approvals WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM publishing_schedules WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM youtube_upload_attempt_events WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM youtube_auto_attempts WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM youtube_upload_attempts WHERE id=?', (row['id'],))
        elif platform == 'facebook':
            rows = db.execute("""SELECT id FROM facebook_reel_attempts WHERE publication_id=?
                AND state='reserved' AND video_id IS NULL AND offset=0 AND upload_cipher IS NULL""",
                (publication_id,)).fetchall()
            for row in rows:
                db.execute('DELETE FROM facebook_reel_events WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM facebook_auto_attempts WHERE attempt_id=?', (row['id'],))
                db.execute('DELETE FROM facebook_reel_attempts WHERE id=?', (row['id'],))
        else:
            return 0
    return len(rows)


def _reset_for_new_attempt(publication_id, platform):
    """Release unstarted attempts and reopen the publication for a new time."""
    released = _release_unstarted_attempts(publication_id, platform)
    with connect() as db:
        row = db.execute('SELECT state,remote_id FROM publications WHERE id=?', (publication_id,)).fetchone()
        if not row:
            return False
        # A local schedule whose upload never reached the platform is only a
        # local reservation. Reopen it even when no attempt row survives.
        stale_local = row['state'] == 'scheduled_local' and not row['remote_id']
        if not released and not stale_local:
            return False
        changed = db.execute("""UPDATE publications SET state='awaiting_authorization',last_error=NULL,updated_at=?
            WHERE id=? AND state IN ('scheduled_local','manual_action_required','failed')
            AND COALESCE(remote_id,'')=''""", (now(), publication_id))
        return bool(released or changed.rowcount)


@policy.serialize_operation
def schedule(publication_id, scheduled_at, *, confirmed, source='app'):
    if confirmed is not True:
        raise PublicationError('Se requiere confirmacion explicita')
    if not isinstance(scheduled_at, datetime) or scheduled_at.utcoffset() is None:
        raise PublicationError('Se requiere una hora con zona horaria')
    if scheduled_at <= datetime.now(timezone.utc) + timedelta(minutes=1):
        raise PublicationError('Elige una hora futura')
    _ensure_authorized(publication_id)
    row = _execution_row(publication_id)
    if not row:
        raise PublicationError('Publicacion no encontrada')
    if row['platform'] == 'tiktok':
        raise PublicationError('TikTok requiere completar la carga del borrador; no se programa automaticamente')
    if _reset_for_new_attempt(publication_id, row['platform']):
        row = _execution_row(publication_id)
    if row['platform'] == 'youtube':
        attempt = _reserve_youtube(row, 'schedule', scheduled_at)
    else:
        attempt = _reserve_facebook(row, 'schedule', scheduled_at)
    with connect() as db:
        db.execute('''UPDATE publications SET remote_scheduled_at=?,updated_at=? WHERE id=?''',
                   (scheduled_at.astimezone(timezone.utc).isoformat(), now(), publication_id))
        notifications.add_publication_event(db, publication_id, 'scheduled_local',
                                            f'Se programo para {scheduled_at.isoformat()}.',
                                            f'scheduled:{publication_id}:{scheduled_at.isoformat()}')
    # The platform holds the video privately and publishes at the authorized time.
    # Start the upload now so a restart cannot silently miss the schedule.
    if row['platform'] == 'youtube':
        result = _run_youtube(row, attempt)
    else:
        result = _run_facebook(row, attempt)
    return {'attempt': attempt['id'], 'scheduled_at': scheduled_at.isoformat(),
            'state': result.get('state'), 'execution': 'started'}


def start_tiktok(publication_id, *, confirmed):
    if confirmed is not True:
        raise PublicationError('Se requiere consentimiento explicito')
    _ensure_authorized(publication_id)
    row = _execution_row(publication_id)
    if not row or row['platform'] != 'tiktok':
        raise PublicationError('No es una publicacion de TikTok')
    if not row['account_id']:
        raise PublicationError('Asigna una cuenta de TikTok con permiso de carga')
    attempt = _reserve_tiktok(row)
    return _run_tiktok(row, attempt)


def cancel(publication_id):
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        if not row:
            raise PublicationError('Publicacion no encontrada')
        if row['state'] == 'published':
            raise PublicationError('Una publicacion confirmada no se cancela desde aqui')
        stamp = now()
        db.execute("UPDATE publications SET state='cancelled',updated_at=? WHERE id=?", (stamp, publication_id))
        db.execute("UPDATE publishing_schedules SET state='cancelled',updated_at=? WHERE publication_id=?", (stamp, publication_id))
        db.execute("UPDATE manual_publication_reminders SET state='cancelled',updated_at=? WHERE publication_id=?", (stamp, publication_id))
        notifications.add_publication_event(db, publication_id, 'cancelled', 'La publicacion fue cancelada.',
                                            f'cancelled:{publication_id}')
    return _publication(publication_id)


def retry(publication_id, *, confirmed):
    if confirmed is not True:
        raise PublicationError('Se requiere confirmacion explicita')
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM publications WHERE id=?', (publication_id,)).fetchone()
        if not row:
            raise PublicationError('Publicacion no encontrada')
        if row['state'] not in ('failed', 'manual_action_required'):
            raise PublicationError('Solo se reintentan fallos recuperables')
        if row['state'] == 'outcome_unknown':
            raise PublicationError('Reconciliar antes de reintentar')
        _release_unstarted_attempts(publication_id, row['platform'])
        db.execute("UPDATE publications SET state='awaiting_authorization',last_error=NULL,updated_at=? WHERE id=?",
                   (now(), publication_id))
    return _publication(publication_id)


def summary(items):
    counts = {}
    for name in STATE_LABELS:
        counts[name] = 0
    for item in items:
        counts[item['state']] = counts.get(item['state'], 0) + 1
    return counts
