"""Interactive Telegram publication authorization using the official Bot API.

Only a verified private recipient may act. Each proposal is bound to persisted
publication records by an opaque, expiring token. Callbacks are idempotent by
Telegram update id and two-step confirmation is mandatory before any write.
"""
import hashlib
import json
import os
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone

from backend import credential_vault, notifications, publication_center, publishing, telegram_integration as telegram
from backend.events import now
from backend.persistence import connect

PROPOSAL_TTL = timedelta(hours=72)
MAX_VIDEO_BYTES = 49 * 1024 * 1024


class TelegramPublicationError(RuntimeError):
    pass


def initialize():
    notifications.initialize()
    publication_center.initialize()
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS telegram_proposals (
            id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, channel_id TEXT NOT NULL, project_id TEXT NOT NULL,
            publication_ids TEXT NOT NULL, selected TEXT NOT NULL, state TEXT NOT NULL,
            message_id INTEGER, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS telegram_callbacks (
            callback_id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL, action TEXT NOT NULL,
            result TEXT, created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS telegram_poll_state (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), offset INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
          INSERT OR IGNORE INTO telegram_poll_state(singleton,offset,updated_at) VALUES(1,0,'1970-01-01T00:00:00+00:00');
          CREATE TABLE IF NOT EXISTS telegram_ready_outbox (
            channel_id TEXT NOT NULL, project_id TEXT NOT NULL, state TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(channel_id,project_id));''')


def _row():
    initialize()
    with connect() as db:
        return db.execute('SELECT * FROM telegram_integration WHERE singleton=1').fetchone()


def _enabled(db):
    return db.execute('''SELECT t.verified_chat_id,p.telegram_enabled FROM telegram_integration t
        JOIN notification_preferences p ON p.singleton=1 WHERE t.singleton=1''').fetchone()


def _clip(value, limit=800):
    return str(value or '').replace('<', '').replace('>', '')[:limit]


def _fmt(value, timezone_name):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        from dateutil.tz import gettz
        tz = gettz(timezone_name or 'America/Bogota') or timezone.utc
        return moment.astimezone(tz).strftime('%d/%m/%Y %H:%M') + f' ({timezone_name or "America/Bogota"})'
    except (TypeError, ValueError):
        return 'Sin hora'


# ---------------------------------------------------------------------------
# Proposal rendering
# ---------------------------------------------------------------------------

def propose_video(channel, project, *, introduce=True):
    """Create one interactive proposal per video if it has pending publications."""
    initialize()
    items = [item for item in publication_center.list_publications(channel=channel)
             if item['project_id'] == project and item['state'] in
             ('awaiting_authorization', 'awaiting_user_approval', 'manual_action_required')]
    if not items:
        return None
    with connect() as db:
        recipient = _enabled(db)
    if not recipient or not recipient['verified_chat_id'] or not recipient['telegram_enabled']:
        return None
    token = secrets.token_urlsafe(24)
    ids = [item['id'] for item in items]
    selected = [item['platform'] for item in items]
    expires = (datetime.now(timezone.utc) + PROPOSAL_TTL).isoformat()
    with connect() as db:
        db.execute('''INSERT INTO telegram_proposals(id,chat_id,channel_id,project_id,publication_ids,selected,
            state,created_at,expires_at,updated_at) VALUES(?,?,?,?,?,?,'open',?,?,?)''',
            (token, str(recipient['verified_chat_id']), channel, project, json.dumps(ids),
             json.dumps(selected), now(), expires, now()))
    text, keyboard = _render(token, items, selected)
    message = _send(token, text, keyboard)
    with connect() as db:
        db.execute('UPDATE telegram_proposals SET message_id=? WHERE id=?',
                   (message.get('message_id') if isinstance(message, dict) else None, token))
    return {'token': token, 'message_id': message.get('message_id') if isinstance(message, dict) else None}


def _render(token, items, selected):
    first = items[0]
    title = _clip((first.get('metadata') or {}).get('title') or first['project_id'], 120)
    channel = first.get('channel_id')
    lines = [f'<b>🎬 Video listo para publicar</b>',
             f'📺 <b>Canal:</b> {_clip(channel, 80)}',
             f'📝 <b>Título:</b> {title}']
    for item in items:
        chosen = '✅' if item['platform'] in selected else '⬜'
        destination = _clip(item.get('destination_name') or item.get('account_id') or 'Sin cuenta', 80)
        metadata = item.get('metadata') or {}
        lines.append('')
        lines.append(f'{chosen} <b>{item["platform_label"]}</b> · {destination}')
        lines.append(f'   Estado: {item["state_label"]}')
        if item.get('recommended_at'):
            lines.append(f'   Hora recomendada: {_fmt(item["recommended_at"], item.get("recommendation_timezone"))}')
        if metadata.get('title'):
            lines.append(f'   Texto: {_clip(metadata.get("title"), 100)}')
        if metadata.get('description'):
            lines.append(f'   Descripción: {_clip(metadata.get("description"), 240)}')
        hashtags = ' '.join(metadata.get('hashtags') or [])
        if hashtags:
            lines.append(f'   Etiquetas: {_clip(hashtags, 160)}')
    lines.append('')
    lines.append('<i>Recomendaciones basadas en ventanas horarias configuradas; sin evidencia histórica de audiencia.</i>')
    keyboard = [
        [{'text': '✅ Autorizar y programar', 'callback_data': f'auth:{token}'},
         {'text': '🚀 Publicar ahora', 'callback_data': f'now:{token}'}],
        [{'text': '🧩 Seleccionar plataformas', 'callback_data': f'select:{token}'},
         {'text': '🎥 Ver video', 'callback_data': f'video:{token}'}],
        [{'text': '⏰ Posponer', 'callback_data': f'postpone:{token}'},
         {'text': '❌ Rechazar', 'callback_data': f'reject:{token}'}],
    ]
    return '\n'.join(lines), {'inline_keyboard': keyboard}


def _send(token, text, keyboard):
    row = _row()
    if not row:
        raise TelegramPublicationError('Telegram no está configurado')
    result = telegram._call(credential_vault.unprotect(row['token_cipher']), 'sendMessage', {
        'chat_id': row['verified_chat_id'], 'text': text, 'parse_mode': 'HTML',
        'disable_web_page_preview': True, 'reply_markup': keyboard})
    if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
        raise TelegramPublicationError('Telegram no confirmó el mensaje')
    return result


def _manual_recipient():
    row = _row()
    if not row:
        raise TelegramPublicationError('Telegram no est\u00e1 configurado')
    with connect() as db:
        recipient = db.execute('SELECT verified_chat_id FROM telegram_integration WHERE singleton=1').fetchone()
    if not recipient or not recipient['verified_chat_id']:
        raise TelegramPublicationError('Verifica un destinatario de Telegram en Integraciones')
    return row, str(recipient['verified_chat_id'])


def _publication_item(publication_id):
    item = publication_center._publication(publication_id)
    if not item:
        raise TelegramPublicationError('Publicaci\u00f3n no encontrada')
    return item


def _verified_publication_path(item):
    from backend.adapters.projects import media_path, project_path
    with connect() as db:
        row = db.execute('SELECT artifact_path,artifact_hash FROM publications WHERE id=?',
                         (item['id'],)).fetchone()
    if not row:
        raise TelegramPublicationError('Publicaci\u00f3n no encontrada')
    path = media_path(project_path(item['channel_id'], item['project_id']), row['artifact_path'])
    if not path.is_file():
        raise TelegramPublicationError('El video no est\u00e1 disponible')
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    if not secrets.compare_digest(digest.hexdigest(), row['artifact_hash']):
        raise TelegramPublicationError('La integridad del video cambi\u00f3; no se envi\u00f3')
    return path


def send_video(publication_id):
    """Send the exact verified export to the paired Telegram chat."""
    row, chat_id = _manual_recipient()
    item = _publication_item(publication_id)
    path = _verified_publication_path(item)
    if path.stat().st_size > MAX_VIDEO_BYTES:
        raise TelegramPublicationError('El video supera el l\u00edmite de Telegram; desc\u00e1rgalo desde la aplicaci\u00f3n')
    metadata = item.get('metadata') or {}
    title = _clip(metadata.get('title') or item['project_id'], 120)
    result = telegram._call_upload(credential_vault.unprotect(row['token_cipher']), 'sendVideo',
                                   {'chat_id': chat_id, 'caption': 'Video verificado: ' + title,
                                    'supports_streaming': 'true'}, str(path))
    if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
        raise TelegramPublicationError('Telegram no confirm\u00f3 el env\u00edo del video')
    return {'kind': 'video', 'message_id': result['message_id']}


def _publication_text(item):
    metadata = item.get('metadata') or {}
    title = str(metadata.get('title') or item['project_id'])
    description = str(metadata.get('description') or 'Sin descripci\u00f3n')
    hashtags = metadata.get('hashtags') or []
    tags = ' '.join(str(tag) for tag in hashtags if str(tag).strip()) or 'Sin hashtags'
    destination = item.get('destination_name') or item.get('account_id') or 'Sin cuenta'
    platform = item.get('platform_label') or item.get('platform') or ''
    return '\n\n'.join([
        'TEXTO PARA COPIAR \u00b7 ' + str(platform),
        'Canal: ' + str(item['channel_id']) + '\nCuenta: ' + str(destination),
        'T\u00cdTULO\n' + title,
        'DESCRIPCI\u00d3N\n' + description,
        'HASHTAGS\n' + tags,
    ])


def _text_chunks(text, limit=4000):
    chunks = []
    current = ''
    for block in text.split('\n\n'):
        candidate = block if not current else current + '\n\n' + block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        while len(block) > limit:
            chunks.append(block[:limit])
            block = block[limit:]
        current = block
    if current:
        chunks.append(current)
    return chunks


def send_text(publication_id):
    """Send a separate plain-text message for easy copy and paste."""
    row, chat_id = _manual_recipient()
    item = _publication_item(publication_id)
    ids = []
    for chunk in _text_chunks(_publication_text(item)):
        result = telegram._call(credential_vault.unprotect(row['token_cipher']), 'sendMessage', {
            'chat_id': chat_id, 'text': chunk, 'disable_web_page_preview': True})
        if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
            raise TelegramPublicationError('Telegram no confirm\u00f3 el env\u00edo del texto')
        ids.append(result['message_id'])
    return {'kind': 'text', 'message_ids': ids}


# ---------------------------------------------------------------------------
# Callback handling
# ---------------------------------------------------------------------------

def _proposal(token):
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM telegram_proposals WHERE id=?', (token,)).fetchone()
    if not row:
        raise TelegramPublicationError('Propuesta no encontrada')
    if row['state'] != 'open' or datetime.fromisoformat(row['expires_at']) <= datetime.now(timezone.utc):
        raise TelegramPublicationError('La propuesta expiró')
    return dict(row)


def _items(proposal, selected=None):
    ids = json.loads(proposal['publication_ids'])
    chosen = selected if selected is not None else json.loads(proposal['selected'])
    items = [item for item in publication_center.list_publications(channel=proposal['channel_id'])
             if item['id'] in ids and item['platform'] in chosen]
    return items


def _edit(token, text, keyboard):
    row = _row()
    proposal = None
    with connect() as db:
        proposal = db.execute('SELECT message_id,chat_id FROM telegram_proposals WHERE id=?', (token,)).fetchone()
    if not row or not proposal or not proposal['message_id']:
        return
    try:
        telegram._call(credential_vault.unprotect(row['token_cipher']), 'editMessageText', {
            'chat_id': proposal['chat_id'], 'message_id': proposal['message_id'], 'text': text,
            'parse_mode': 'HTML', 'disable_web_page_preview': True, 'reply_markup': keyboard})
    except Exception:
        pass


def _answer(callback_id, text):
    row = _row()
    if not row:
        return
    try:
        telegram._call(credential_vault.unprotect(row['token_cipher']), 'answerCallbackQuery',
                       {'callback_query_id': callback_id, 'text': _clip(text, 190)})
    except Exception:
        pass


def _send_video(token):
    row = _row()
    proposal = _proposal(token)
    items = _items(proposal)
    if not items:
        raise TelegramPublicationError('Sin video disponible')
    from backend.adapters.projects import media_path, project_path
    path = media_path(project_path(proposal['channel_id'], proposal['project_id']), _artifact_path(items[0]))
    if path.stat().st_size > MAX_VIDEO_BYTES:
        raise TelegramPublicationError('El video supera el límite de Telegram; ábrelo en la aplicación')
    telegram._call_upload(credential_vault.unprotect(row['token_cipher']), 'sendVideo',
                                      {'chat_id': proposal['chat_id'], 'caption': 'Video verificado'},
                                      str(path))


def _artifact_path(item):
    with connect() as db:
        return db.execute('SELECT artifact_path FROM publications WHERE id=?', (item['id'],)).fetchone()['artifact_path']


def _handle(token, action, callback_id, user):
    proposal = _proposal(token)
    with connect() as db:
        recipient = db.execute('SELECT verified_chat_id FROM telegram_integration WHERE singleton=1').fetchone()
    if not recipient or str(user) != str(recipient['verified_chat_id']) or str(proposal['chat_id']) != str(user):
        raise TelegramPublicationError('Usuario no autorizado')
    items = _items(proposal)
    if not items:
        raise TelegramPublicationError('No hay plataformas seleccionadas')
    if action == 'select':
        return _show_selection(token, proposal, items)
    if action == 'video':
        _send_video(token)
        return 'Video enviado'
    if action == 'reject':
        for item in items:
            try:
                publication_center.cancel(item['id'])
            except Exception:
                continue
        _close(token)
        _edit(token, '❌ <b>Publicación rechazada</b>\nLos registros seleccionados fueron cancelados.', None)
        return 'Rechazado'
    if action in ('auth', 'now', 'postpone'):
        return _confirm(token, proposal, action)
    raise TelegramPublicationError('Acción desconocida')


def _show_selection(token, proposal, items):
    all_items = [item for item in publication_center.list_publications(channel=proposal['channel_id'])
                 if item['id'] in json.loads(proposal['publication_ids'])]
    selected = json.loads(proposal['selected'])
    keyboard = []
    for item in all_items:
        mark = '✅' if item['platform'] in selected else '⬜'
        keyboard.append([{'text': f'{mark} {item["platform_label"]}', 'callback_data': f'toggle:{token}:{item["platform"]}'}])
    keyboard.append([{'text': 'Listo', 'callback_data': f'done:{token}'}])
    _edit(token, '🧩 <b>Selecciona las plataformas</b>\nToca para activar o desactivar cada destino.', {'inline_keyboard': keyboard})
    return 'Selección actualizada'


def _toggle(token, platform):
    proposal = _proposal(token)
    selected = json.loads(proposal['selected'])
    if platform in selected:
        if len(selected) > 1:
            selected.remove(platform)
    else:
        selected.append(platform)
    with connect() as db:
        db.execute('UPDATE telegram_proposals SET selected=?,updated_at=? WHERE id=?',
                   (json.dumps(selected), now(), token))
    return _show_selection(token, _proposal(token), _items(_proposal(token)))


def _confirm(token, proposal, action):
    items = _items(proposal)
    if not items:
        raise TelegramPublicationError('Selecciona al menos una plataforma')
    first = items[0]
    title = _clip((first.get('metadata') or {}).get('title') or first['project_id'], 120)
    lines = ['<b>Confirma la acción</b>', '', f'🎬 <b>Video:</b> {title}',
             f'📺 <b>Canal:</b> {_clip(proposal["channel_id"], 80)}', '']
    for item in items:
        destination = _clip(item.get('destination_name') or item.get('account_id') or 'Sin cuenta', 80)
        when = 'Ahora' if action == 'now' else (
            'Recomendada ' + _fmt(item['recommended_at'], item.get('recommendation_timezone')) if item.get('recommended_at')
            else 'Sin hora disponible')
        if action == 'postpone':
            when = 'Posponer al siguiente horario disponible'
        lines.append(f'• <b>{item["platform_label"]}</b> → {destination}')
        lines.append(f'   Visibilidad: Pública · Horario: {when}')
        lines.append(f'   Estado actual: {item["state_label"]}')
    lines.append('')
    lines.append('<b>No se publica nada hasta que confirmes.</b>')
    keyboard = [[{'text': '✅ Confirmar', 'callback_data': f'do:{token}:{action}'},
                 {'text': 'Cancelar', 'callback_data': f'cancel:{token}'}]]
    _edit(token, '\n'.join(lines), {'inline_keyboard': keyboard})
    return 'Confirmación enviada'


def _execute(token, proposal, action):
    items = _items(proposal)
    if not items:
        raise TelegramPublicationError('Sin plataformas seleccionadas')
    results = []
    for item in items:
        try:
            publication_center.authorize(item['id'], confirmed=True, visibility='public',
                                         schedule_intent=action, source='telegram')
            if action == 'now':
                if item['platform'] == 'tiktok':
                    publication_center.start_tiktok(item['id'], confirmed=True)
                    results.append(f'TikTok: borrador iniciado')
                else:
                    publication_center.publish_now(item['id'], confirmed=True, source='telegram')
                    results.append(f'{item["platform_label"]}: publicando')
            elif action == 'auth' or action == 'postpone':
                when = datetime.fromisoformat(item['recommended_at']) if item.get('recommended_at') else datetime.now(timezone.utc) + timedelta(hours=2)
                if action == 'postpone':
                    when = when + timedelta(days=1)
                publication_center.schedule(item['id'], when, confirmed=True, source='telegram')
                results.append(f'{item["platform_label"]}: programado')
        except Exception as exc:
            results.append(f'{item["platform_label"]}: {str(exc)[:80]}')
    _close(token)
    _edit(token, '✅ <b>Acción registrada</b>\n' + '\n'.join(results) +
          '\n\n<i>La confirmación de la plataforma llega por separado.</i>', None)
    return '; '.join(results)


def _close(token):
    with connect() as db:
        db.execute("UPDATE telegram_proposals SET state='closed',updated_at=? WHERE id=?", (now(), token))


def _idempotent(callback_id, handler):
    with connect() as db:
        existing = db.execute('SELECT result,action FROM telegram_callbacks WHERE callback_id=?', (callback_id,)).fetchone()
    if existing:
        return existing['result'] or ''
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('INSERT INTO telegram_callbacks(callback_id,proposal_id,action,result,created_at) VALUES(?,?,?,?,?)',
                       (callback_id, '', '', '', now()))
        except Exception:
            return ''
    result = handler()
    with connect() as db:
        db.execute('UPDATE telegram_callbacks SET result=?,action=? WHERE callback_id=?',
                   (str(result or '')[:500], '', callback_id))
    return result


def handle_callback(update):
    callback = update.get('callback_query') if isinstance(update, dict) else None
    if not isinstance(callback, dict):
        return False
    callback_id = str(callback.get('id'))
    user = (callback.get('from') or {}).get('id')
    message = callback.get('message') or {}
    chat = (message.get('chat') or {}).get('id')
    data = callback.get('data')
    if not isinstance(data, str) or user is None or chat != user:
        _answer(callback_id, 'Acción no permitida')
        return True
    parts = data.split(':')
    def run():
        try:
            if parts[0] == 'toggle' and len(parts) == 3:
                result = _toggle(parts[1], parts[2])
            elif parts[0] == 'done' and len(parts) == 2:
                proposal = _proposal(parts[1])
                text, keyboard = _render(parts[1], _items(proposal, json.loads(proposal['selected'])), json.loads(proposal['selected']))
                _edit(parts[1], text, keyboard)
                result = 'Listo'
            elif parts[0] == 'cancel' and len(parts) == 2:
                _edit(parts[1], 'Acción cancelada.', None)
                result = 'Cancelado'
            elif parts[0] == 'do' and len(parts) == 3:
                result = _execute(parts[1], _proposal(parts[1]), parts[2])
            elif parts[0] in ('auth', 'now', 'select', 'video', 'postpone', 'reject') and len(parts) == 2:
                result = _handle(parts[1], parts[0], callback_id, user)
            else:
                raise TelegramPublicationError('Acción no válida')
            _answer(callback_id, str(result)[:180] or 'Listo')
        except Exception as exc:
            _answer(callback_id, str(exc)[:180])
        return 'ok'
    _idempotent(callback_id, run)
    return True


# ---------------------------------------------------------------------------
# Long polling
# ---------------------------------------------------------------------------

def poll_once(timeout=0):
    row = _row()
    if not row:
        return False
    with connect() as db:
        offset = db.execute('SELECT offset FROM telegram_poll_state WHERE singleton=1').fetchone()['offset']
    updates = telegram._call(credential_vault.unprotect(row['token_cipher']), 'getUpdates', {
        'offset': offset, 'timeout': timeout, 'limit': 100,
        'allowed_updates': ['callback_query', 'message']})
    if not isinstance(updates, list):
        return False
    for update in updates:
        update_id = update.get('update_id') if isinstance(update, dict) else None
        if isinstance(update_id, int):
            with connect() as db:
                db.execute('UPDATE telegram_poll_state SET offset=?,updated_at=? WHERE singleton=1',
                           (update_id + 1, now()))
        try:
            handle_callback(update)
        except Exception:
            continue
    return bool(updates)


def queue_ready(channel, project):
    initialize()
    with connect() as db:
        db.execute('''INSERT INTO telegram_ready_outbox(channel_id,project_id,state,created_at,updated_at)
            VALUES(?,?,'pending',?,?) ON CONFLICT(channel_id,project_id) DO NOTHING''',
            (channel, project, now(), now()))


def dispatch_ready():
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM telegram_ready_outbox WHERE state='pending' ORDER BY created_at LIMIT 1").fetchone()
        if not row:
            return False
        db.execute("UPDATE telegram_ready_outbox SET state='working',updated_at=? WHERE channel_id=? AND project_id=?",
                   (now(), row['channel_id'], row['project_id']))
    try:
        propose_video(row['channel_id'], row['project_id'])
    except Exception:
        with connect() as db:
            db.execute("UPDATE telegram_ready_outbox SET state='failed',updated_at=? WHERE channel_id=? AND project_id=?",
                       (now(), row['channel_id'], row['project_id']))
        return True
    with connect() as db:
        db.execute("UPDATE telegram_ready_outbox SET state='sent',updated_at=? WHERE channel_id=? AND project_id=?",
                   (now(), row['channel_id'], row['project_id']))
    return True


class TelegramPublicationManager:
    def __init__(self):
        self.stop = threading.Event()

    def start(self):
        initialize()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.wait(2):
            try:
                if dispatch_ready():
                    continue
                row = _row()
                if row:
                    poll_once(timeout=1)
            except Exception:
                self.stop.wait(5)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=10)
