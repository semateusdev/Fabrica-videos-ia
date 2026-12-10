"""Persistent in-app events and opt-in, at-most-once Telegram delivery."""
import html
import json
import threading
import uuid
from datetime import datetime, timezone

from backend import credential_vault, telegram_integration as telegram
from backend.events import now
from backend.persistence import connect


LOCAL_TIMEZONE = None
try:
    from dateutil.tz import gettz
    LOCAL_TIMEZONE = gettz('America/Bogota')
except ImportError:
    pass


_KIND_NAMES = {
    'new_video': 'Video nuevo',
    'version': 'Nueva versión de video',
    'video': 'Video',
    'audio': 'Producción de sonido',
    'postproduction': 'Postproducción',
    'recovery': 'Recuperación',
}


_PUBLICATION_TITLES = {
    'published': ('Publicación confirmada', '✅'),
    'scheduled_remote': ('Publicación programada', '🗓️'),
    'scheduled_local': ('Publicación programada', '🗓️'),
    'automatic_schedule': ('Publicación automática programada', '🗓️'),
    'failed': ('Publicación fallida', '🚨'),
    'outcome_unknown': ('Publicación con resultado incierto', '⚠️'),
    'manual_action_required': ('Publicación requiere tu acción', '🖐️'),
    'missed_schedule': ('Horario de publicación perdido', '⚠️'),
    'media_review': ('Revisión de media pendiente', '👀'),
    'manual_reminder': ('Recordatorio de publicación', '⏰'),
    'authorization_accepted': ('Autorización de publicación registrada', '🔐'),
    'uploading': ('Publicación en curso', '📤'),
    'tiktok_completion_required': ('TikTok: completa la publicación', '📱'),
    'account_assigned': ('Cuenta de publicación actualizada', '🔗'),
}


def initialize():
    telegram.initialize()
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY, dedup_key TEXT NOT NULL UNIQUE, channel_id TEXT NOT NULL,
            channel_name TEXT NOT NULL, project_id TEXT NOT NULL, video_title TEXT NOT NULL,
            platform TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL,
            created_at TEXT NOT NULL, read_at TEXT, telegram_message TEXT);
          CREATE TABLE IF NOT EXISTS notification_preferences (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), telegram_enabled INTEGER NOT NULL DEFAULT 0);
          INSERT OR IGNORE INTO notification_preferences(singleton,telegram_enabled) VALUES(1,0);
          CREATE TABLE IF NOT EXISTS notification_deliveries (
            notification_id TEXT PRIMARY KEY REFERENCES notifications(id),
            bot_id TEXT NOT NULL, chat_id TEXT NOT NULL, state TEXT NOT NULL,
            updated_at TEXT NOT NULL, error TEXT);''')
        columns = {row['name'] for row in db.execute('PRAGMA table_info(notifications)')}
        if 'telegram_message' not in columns:
            db.execute('ALTER TABLE notifications ADD COLUMN telegram_message TEXT')


def _clip(value, maximum):
    text = str(value or '').replace('\x00', ' ').strip()
    return text[:maximum]


def _display_time(value=None):
    try:
        moment = datetime.fromisoformat(value or now())
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(LOCAL_TIMEZONE or timezone.utc).strftime('%d/%m/%Y %H:%M')
    except (TypeError, ValueError):
        return str(value or '')


def _elapsed(job):
    try:
        started = datetime.fromisoformat(job['created_at'])
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        seconds = max(0, int((datetime.now(timezone.utc) - started).total_seconds()))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f'{hours:02d}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes:02d}:{seconds:02d}'
    except (KeyError, TypeError, ValueError):
        return None


def _render(title, lead, facts=(), state=None, icon='🔔'):
    """Return a readable in-app message and an HTML-safe Telegram version."""
    title = _clip(title, 160)
    lead = _clip(lead, 700)
    facts = [(_clip(label, 60), _clip(value, 700)) for label, value in facts if str(value or '').strip()]
    plain = [f'{icon} {title}', '', f'Director, {lead}']
    telegram = [f'{icon} <b>{html.escape(title, quote=False)}</b>',
                f'👤 <b>Director</b>, {html.escape(lead, quote=False)}']
    if facts:
        plain += ['', 'DETALLE'] + [f'• {label}: {value}' for label, value in facts]
        telegram += ['', '<b>Detalle</b>'] + [
            f'• <b>{html.escape(label, quote=False)}:</b> {html.escape(value, quote=False)}'
            for label, value in facts]
    if state:
        state = _clip(state, 700)
        plain += ['', f'ESTADO: {state}']
        telegram += ['', f'<b>Estado</b>\n{html.escape(state, quote=False)}']
    stamp = _display_time()
    plain += ['', f'🕒 {stamp}']
    telegram += ['', f'<i>🕒 {html.escape(stamp, quote=False)} · AI Video Factory</i>']
    return '\n'.join(plain), '\n'.join(telegram)


def _parameters(job):
    try:
        parameters = job['parameters'] or {}
        if isinstance(parameters, str):
            parameters = json.loads(parameters)
        return parameters if isinstance(parameters, dict) else {}
    except (KeyError, ValueError, TypeError):
        return {}


def _job_context(job):
    parameters = _parameters(job)
    snapshot = parameters.get('channel_snapshot')
    if not isinstance(snapshot, dict):
        snapshot = {}
    channel_name = _clip(snapshot.get('name') or job['channel'], 120)
    title = _clip(parameters.get('text') or job['project'], 120)
    facts = [('Canal', channel_name), ('Proyecto', job['project'])]
    if title != job['project']:
        facts.append(('Tema', title))
    kind_name = _KIND_NAMES.get(job['kind'], job['kind'])
    facts.append(('Tipo', kind_name))
    if job['kind'] in ('new_video', 'version'):
        scenes, duration = parameters.get('scenes'), parameters.get('duration')
        if isinstance(scenes, int) and scenes > 0:
            facts.append(('Escenas', f'{scenes}' + (f' · {duration} s por escena' if isinstance(duration, int) else '')))
    elapsed = _elapsed(job)
    if elapsed:
        facts.append(('Tiempo transcurrido', elapsed))
    return parameters, channel_name, title, facts


def _artifact_for_job(job, verified=None):
    if isinstance(verified, (tuple, list)) and verified:
        return _clip(verified[0], 500)
    if isinstance(verified, dict) and verified.get('path'):
        return _clip(verified['path'], 500)
    try:
        from backend.adapters.projects import project_path
        metadata = json.loads((project_path(job['channel'], job['project']) / 'proyecto.json').read_text(encoding='utf-8'))
        return _clip(metadata.get('final_video'), 500) or None
    except Exception:
        return None


def _recipient(db):
    return db.execute('''SELECT t.bot_id,t.verified_chat_id FROM telegram_integration t
        JOIN notification_preferences p ON p.singleton=1
        WHERE t.singleton=1 AND p.telegram_enabled=1 AND t.verified_chat_id IS NOT NULL''').fetchone()


def _insert(db, dedup_key, channel_id, channel_name, project_id, video_title, platform,
            kind, plain, telegram_text):
    ident = uuid.uuid4().hex
    stamp = now()
    inserted = db.execute('''INSERT OR IGNORE INTO notifications
        (id,dedup_key,channel_id,channel_name,project_id,video_title,platform,kind,message,created_at,telegram_message)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
        (ident, dedup_key, channel_id, _clip(channel_name, 120), project_id, _clip(video_title, 120),
         platform, kind, plain, stamp, telegram_text)).rowcount
    if inserted:
        recipient = _recipient(db)
        if recipient:
            db.execute('INSERT INTO notification_deliveries VALUES(?,?,?,?,?,NULL)',
                       (ident, recipient['bot_id'], recipient['verified_chat_id'], 'queued', stamp))
    return bool(inserted)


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


def add_job_completion(db, job, verified=None):
    """Queue one in-app and optional Telegram notice for every completed job."""
    kind = job['kind']
    if kind not in _KIND_NAMES:
        return False
    parameters, channel_name, title, facts = _job_context(job)
    artifact = _artifact_for_job(job, verified)
    if artifact:
        facts.append(('Archivo', artifact))
    if isinstance(verified, (tuple, list)) and len(verified) > 1 and verified[1]:
        facts.append(('SHA-256', f'{verified[1]}\u2026'))
    if kind in ('new_video', 'video', 'version'):
        title = 'Video final listo'
        lead = 'la producción terminó. La entrega final quedó registrada.'
        icon = '🎬'
        state = ('✅ Producción terminada. Archivo verificado y listo.'
                 if verified else '✅ Producción terminada. No se confirmó la verificación de la entrega; revísala antes de publicar.')
    elif kind == 'recovery':
        title = 'Recuperación terminada'
        lead = 'la recuperación terminó y el proyecto volvió a completarse.'
        icon = '🔁'
        state = ('✅ Recuperación terminada. Archivo verificado y listo.'
                 if verified else '✅ Recuperación terminada. Revisa la entrega antes de publicar.')
    elif kind == 'audio':
        title = 'Producción de sonido terminada'
        lead = 'la nueva generación de producción de sonido terminó.'
        icon = '🎧'
        state = '✅ Entrega de audio generada. Revisa la mezcla, la sincronización y la calidad antes de aceptarla.'
    else:
        title = 'Postproducción terminada'
        lead = 'la exportación de postproducción terminó.'
        icon = '🎞️'
        state = '✅ Exportación terminada. Revisa el resultado audiovisual antes de publicarlo.'
    plain, telegram_text = _render(title, lead, facts, state, icon)
    return _insert(db, 'job_completed:' + job['id'], job['channel'], channel_name, job['project'],
                   title, 'production', 'production_completed', plain, telegram_text)


def _add_job_event(job, dedup_suffix, kind, title, lead, state, icon, extra_facts=()):
    initialize()
    _, channel_name, _, facts = _job_context(job)
    facts.extend(extra_facts)
    plain, telegram_text = _render(title, lead, facts, state, icon)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return _insert(db, dedup_suffix, job['channel'], channel_name, job['project'], title,
                       'production', kind, plain, telegram_text)


def add_job_queued(job):
    labels = {
        'version': ('Nueva versión en cola', 'la nueva versión quedó registrada en la cola local.', 'Esperando turno de GPU para regenerar las escenas seleccionadas.', '🎬'),
        'new_video': ('Nueva producción en cola', 'tu solicitud de video quedó registrada en la cola local.', '🕒 Esperando turno de GPU. Te avisaré al iniciar, por cada escena y al terminar.', '🎬'),
        'video': ('Video en cola', 'tu solicitud de video quedó registrada en la cola local.', '🕒 Esperando turno de GPU. Te avisaré al iniciar y al terminar.', '🎬'),
        'audio': ('Producción de sonido en cola', 'la nueva generación de sonido quedó registrada en la cola local.', '🕒 Esperando turno de GPU. Te avisaré al iniciar y al terminar la mezcla.', '🎧'),
        'postproduction': ('Postproducción en cola', 'la exportación de postproducción quedó registrada en la cola local.', '🕒 Esperando turno de GPU. Te avisaré al iniciar y al terminar.', '🎞️'),
        'recovery': ('Recuperación en cola', 'la recuperación del proyecto quedó registrada en la cola local.', '🕒 Esperando turno de GPU. Te avisaré al iniciar y al terminar.', '🔁'),
    }
    if job['kind'] not in labels:
        return False
    title, lead, state, icon = labels[job['kind']]
    return _add_job_event(job, 'job_queued:' + job['id'], 'production_queued', title, lead, state, icon)


def add_job_started(job):
    labels = {
        'version': ('Nueva versión iniciada', 'la regeneración de las escenas seleccionadas ya está en curso.', 'Trabajando en la nueva versión. Te avisaré por cada escena completada.', '🎬'),
        'new_video': ('Producción iniciada', 'la generación del video ya está en curso.', '⚙️ Trabajando en la producción. Te avisaré por cada escena completada.', '🎬'),
        'video': ('Video iniciado', 'la generación del video ya está en curso.', '⚙️ Trabajando en la producción.', '🎬'),
        'audio': ('Producción de sonido iniciada', 'la generación de audio ya está en curso.', '⚙️ Mezclando narración, ambiente y efectos.', '🎧'),
        'postproduction': ('Postproducción iniciada', 'la exportación de postproducción ya está en curso.', '⚙️ Procesando el video final.', '🎞️'),
        'recovery': ('Recuperación iniciada', 'la recuperación del proyecto ya está en curso.', '⚙️ Revisando los puntos de control existentes.', '🔁'),
    }
    if job['kind'] not in labels:
        return False
    title, lead, state, icon = labels[job['kind']]
    return _add_job_event(job, 'job_started:' + job['id'], 'production_started', title, lead, state, icon)


def add_scene_completed(job, scene_id, total):
    try:
        scene_id, total = int(scene_id), int(total)
    except (TypeError, ValueError):
        return False
    if scene_id < 1 or total < 1 or scene_id > total:
        return False
    progress = round(scene_id * 100 / total)
    state = ('✅ Todos los clips están generados. Continúo con el montaje y el audio.'
             if scene_id == total else '✅ Clip generado y registrado. Continúo con la siguiente escena.')
    return _add_job_event(job, f'job_scene:{job["id"]}:{scene_id}', 'scene_completed',
                          'Clip de escena listo', f'la escena {scene_id} de {total} ya está generada.',
                          state, '🎞️', [('Escena', f'{scene_id} de {total}'), ('Progreso', f'{progress}%')])


def add_job_failure(job, message=None):
    detail = _clip(message, 700) if message else 'Revisa los puntos de control del proyecto.'
    return _add_job_event(job, 'job_failed:' + job['id'], 'production_failed',
                          'Producción detenida', 'la producción no pudo completarse.',
                          f'❌ Falló la producción. {detail} No se reintentó automáticamente.', '🚨',
                          [('Error', detail)])


def add_job_interrupted(job):
    return _add_job_event(job, 'job_interrupted:' + job['id'], 'production_interrupted',
                          'Producción interrumpida', 'el proceso se interrumpió al reiniciar la aplicación.',
                          '⚠️ Requiere revisión y una recuperación explícita. No se reenvió trabajo automáticamente.', '⚠️')


def add_job_cancelled(job, requested=False):
    if requested:
        return _add_job_event(job, 'job_cancel_requested:' + job['id'], 'production_cancellation_requested',
                              'Cancelación solicitada', 'recibí tu solicitud de cancelación.',
                              '🕒 La operación externa podría seguir activa hasta que termine el paso actual.', '⏹️')
    return _add_job_event(job, 'job_cancelled:' + job['id'], 'production_cancelled',
                          'Producción cancelada', 'la producción quedó cancelada.',
                          '⏹️ No se continuará con los pasos pendientes.', '⏹️')


def add_preparation(db, publication_id, channel_id, channel_name, project_id, video_title, platform, state):
    """Call inside the publication transaction after initialize()."""
    label = {'youtube':'YouTube', 'facebook':'Facebook', 'tiktok':'TikTok'}[platform]
    action = 'Requiere acción manual.' if state == 'manual_action_required' else 'Requiere autorización de la cuenta.'
    title = 'Publicación requiere tu acción' if state == 'manual_action_required' else 'Autorización de publicación pendiente'
    plain, telegram_text = _render(
        title, f'{channel_name}: {video_title} · {label}. {action}',
        [('Canal', channel_name), ('Video', video_title), ('Plataforma', label)],
        action, '🖐️' if state == 'manual_action_required' else '🔐')
    return _insert(db, 'preparation:' + publication_id, channel_id, channel_name, project_id,
                   video_title, platform, state, plain, telegram_text)


def add_publication_event(db, publication_id, kind, message, dedup_key):
    """Persist a deduplicated event and bind any delivery to the verified recipient."""
    row=db.execute('''SELECT p.channel_id,p.project_id,p.platform,p.metadata,r.config FROM publications p
        LEFT JOIN channels c ON c.id=p.channel_id LEFT JOIN channel_revisions r
        ON r.channel_id=c.id AND r.revision=c.revision WHERE p.id=?''',(publication_id,)).fetchone()
    if not row: return
    try: video_title=str(json.loads(row['metadata'] or '{}').get('title') or row['project_id'])[:100]
    except (ValueError,TypeError,AttributeError): video_title=row['project_id']
    try: name=str(json.loads(row['config'] or '{}').get('name') or row['channel_id'])[:120]
    except (ValueError,TypeError,AttributeError): name=row['channel_id']
    label={'youtube':'YouTube','facebook':'Facebook','tiktok':'TikTok'}.get(row['platform'],row['platform'])
    title, icon = _PUBLICATION_TITLES.get(kind, ('Movimiento de publicación', '🔔'))
    plain, telegram_text = _render(
        title, f'{name}: {video_title} · {label}.',
        [('Canal', name), ('Video', video_title), ('Plataforma', label)], message, icon)
    return _insert(db, dedup_key, row['channel_id'], name, row['project_id'], video_title,
                   row['platform'], kind, plain, telegram_text)


def add_integration_alert(db,platform,entity_id,title,kind,message,dedup_key):
    '''Persist a deduplicated connection alert without exposing credentials.'''
    label={'youtube':'YouTube','facebook':'Facebook','tiktok':'TikTok'}.get(platform,platform)
    display_title = _clip(title, 120)
    plain, telegram_text = _render(
        'Alerta de integración', f'{label}: {display_title}.',
        [('Plataforma', label), ('Cuenta o recurso', display_title)], message, '⚠️')
    return _insert(db, dedup_key, platform+':integration', label, str(entity_id), display_title,
                   platform, kind, plain, telegram_text)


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
            row = db.execute('''SELECT d.*,n.message,n.telegram_message,t.token_cipher,t.bot_id AS current_bot,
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
            payload = {'chat_id': row['chat_id'], 'text': row['telegram_message'] or row['message']}
            if row['telegram_message']:
                payload.update(parse_mode='HTML', disable_web_page_preview=True)
            result = telegram._call(credential_vault.unprotect(row['token_cipher']), 'sendMessage', payload)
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
