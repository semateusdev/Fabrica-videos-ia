"""Explicit, user-confirmed Telegram bot pairing using the official Bot API."""
import hashlib
import re
import secrets
import threading
from functools import wraps
from pathlib import Path
from datetime import datetime, timedelta, timezone

import requests
from backend import credential_vault
from backend.events import now
from backend.persistence import connect


class IntegrationError(RuntimeError):
    pass


recipient_lock = threading.RLock()


def synchronized(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with recipient_lock:
            return function(*args, **kwargs)
    return wrapped


def initialize():
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS telegram_integration (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), token_cipher BLOB NOT NULL,
            bot_id TEXT NOT NULL, bot_name TEXT NOT NULL, username TEXT NOT NULL,
            verified_chat_id TEXT, verified_chat_name TEXT,
            pairing_digest TEXT, pairing_expires TEXT, candidate_chat_id TEXT,
            candidate_chat_name TEXT, updated_at TEXT NOT NULL)''')


def _revoke_notification_deliveries(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_preferences'").fetchone():
        db.execute('UPDATE notification_preferences SET telegram_enabled=0 WHERE singleton=1')
        db.execute("UPDATE notification_deliveries SET state='cancelled',updated_at=? WHERE state='queued'", (now(),))


def _call(token, method, payload=None):
    if method not in ('getMe', 'getUpdates', 'sendMessage', 'editMessageText', 'answerCallbackQuery', 'deleteMessage'):
        raise IntegrationError('Unsupported Telegram operation')
    try:
        response = requests.post('https://api.telegram.org/bot' + token + '/' + method,
                                 json=payload or {}, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200:
            raise IntegrationError('Telegram rejected the request or the bot is unavailable')
        body = response.json()
        if not isinstance(body, dict) or body.get('ok') is not True:
            raise IntegrationError('Telegram could not complete the request')
        return body['result']
    except (requests.RequestException, ValueError, KeyError, TypeError):
        # requests exceptions can contain the URL, which includes the bot token.
        raise IntegrationError('Telegram could not be reached or returned an invalid response') from None


def _upload_rejection(status, description=''):
    """Translate a sanitized Telegram rejection into an actionable message."""
    text = str(description or '').lower()
    if status == 401 or 'unauthorized' in text:
        return 'Telegram rechazó el token del bot. Vuelve a conectar el bot.'
    if status == 413 or 'too large' in text or 'too big' in text:
        return 'El video supera el límite de 50 MB de Telegram.'
    if 'chat not found' in text or 'bot was blocked' in text or 'forbidden' in text:
        return 'El chat de Telegram no está disponible. Verifica la vinculación del bot.'
    if any(item in text for item in ('wrong file', 'file must be', 'unsupported',
                                     'failed to get http url content', 'video')):
        return 'Telegram rechazó el archivo. Verifica que sea un MP4 compatible.'
    return f'Telegram rechazó el envío ({status}). Revisa el formato y el tamaño del video.'


def _call_upload(token, method, payload, path):
    """Multipart upload for explicitly requested video previews."""
    if method != 'sendVideo':
        raise IntegrationError('Unsupported Telegram upload')
    try:
        with open(path, 'rb') as media:
            response = requests.post('https://api.telegram.org/bot' + token + '/' + method,
                                     data=payload,
                                     files={'video': (Path(path).name, media, 'video/mp4')},
                                     timeout=(10, 120), allow_redirects=False)
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code != 200 or not isinstance(body, dict) or body.get('ok') is not True:
            description = body.get('description') if isinstance(body, dict) else ''
            raise IntegrationError(_upload_rejection(response.status_code, description))
        return body['result']
    except (requests.RequestException, KeyError, TypeError, OSError):
        raise IntegrationError('Telegram no respondió. Revisa la conexión e inténtalo de nuevo.') from None


@synchronized
def configure(token):
    if not re.fullmatch(r'[0-9]{1,24}:[A-Za-z0-9_-]{20,200}', token):
        raise IntegrationError('Invalid bot token format')
    identity = _call(token, 'getMe')
    if not isinstance(identity, dict) or identity.get('is_bot') is not True or not isinstance(identity.get('id'), int):
        raise IntegrationError('Telegram did not confirm a bot identity')
    username = identity.get('username')
    if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}', username):
        raise IntegrationError('Telegram did not return a valid bot username')
    name = str(identity.get('first_name') or username)[:128]
    cipher = credential_vault.protect(token)
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _revoke_notification_deliveries(db)
        # Replacement always revokes the old recipient and pending pairing.
        db.execute('''INSERT INTO telegram_integration(singleton,token_cipher,bot_id,bot_name,username,updated_at)
            VALUES(1,?,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET token_cipher=excluded.token_cipher,
            bot_id=excluded.bot_id,bot_name=excluded.bot_name,username=excluded.username,
            verified_chat_id=NULL,verified_chat_name=NULL,pairing_digest=NULL,pairing_expires=NULL,
            candidate_chat_id=NULL,candidate_chat_name=NULL,updated_at=excluded.updated_at''',
                   (cipher, str(identity['id']), name, username, now()))
    return status()


def _row():
    initialize()
    with connect() as db:
        return db.execute('SELECT * FROM telegram_integration WHERE singleton=1').fetchone()


def status():
    row = _row()
    if not row: return {'configured': False, 'recipient_verified': False}
    return {'configured': True, 'bot_id': row['bot_id'], 'bot_name': row['bot_name'],
            'username': row['username'], 'recipient_verified': bool(row['verified_chat_id']),
            'recipient_name': row['verified_chat_name']}


def begin_pairing():
    row = _row()
    if not row: raise IntegrationError('Configure a bot first')
    code = secrets.token_urlsafe(24)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    with connect() as db:
        db.execute('''UPDATE telegram_integration SET pairing_digest=?,pairing_expires=?,
            candidate_chat_id=NULL,candidate_chat_name=NULL,updated_at=? WHERE singleton=1''',
                   (hashlib.sha256(code.encode()).hexdigest(), expires, now()))
    return {'code': code, 'expires_at': expires, 'username': row['username']}


def discover():
    row = _row()
    if not row or not row['pairing_digest'] or datetime.fromisoformat(row['pairing_expires']) <= datetime.now(timezone.utc):
        raise IntegrationError('Start a new pairing first')
    token = credential_vault.unprotect(row['token_cipher'])
    updates = _call(token, 'getUpdates', {'allowed_updates': ['message'], 'timeout': 0, 'limit': 100})
    if not isinstance(updates, list): raise IntegrationError('Telegram returned invalid updates')
    matches = {}
    for update in updates:
        message = update.get('message', {}) if isinstance(update, dict) else {}
        chat, sender, text = message.get('chat', {}), message.get('from', {}), message.get('text', '')
        if not isinstance(chat, dict) or not isinstance(sender, dict) or not isinstance(text, str): continue
        match = re.fullmatch(r'/start(?:@[A-Za-z0-9_]+)?\s+([A-Za-z0-9_-]+)', text)
        if not match or chat.get('type') != 'private' or type(chat.get('id')) is not int or chat.get('id') != sender.get('id'):
            continue
        digest = hashlib.sha256(match.group(1).encode()).hexdigest()
        if secrets.compare_digest(digest, row['pairing_digest']):
            name = str(chat.get('first_name') or chat.get('username') or 'Chat privado')[:128]
            matches[str(chat['id'])] = name
    # Never auto-select; reject ambiguity instead of guessing a recipient.
    if len(matches) != 1:
        return {'candidate': None, 'ambiguous': len(matches) > 1}
    chat_id, name = next(iter(matches.items()))
    with connect() as db:
        changed = db.execute('''UPDATE telegram_integration SET candidate_chat_id=?,candidate_chat_name=?,updated_at=?
            WHERE singleton=1 AND pairing_digest=? AND pairing_expires>?''',
                             (chat_id, name, now(), row['pairing_digest'], now())).rowcount
    if not changed: raise IntegrationError('Pairing expired or changed')
    return {'candidate': {'id': chat_id, 'name': name}, 'ambiguous': False}


@synchronized
def confirm(chat_id):
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM telegram_integration WHERE singleton=1').fetchone()
        if not row or row['candidate_chat_id'] != chat_id or not row['pairing_expires'] or row['pairing_expires'] <= now():
            raise IntegrationError('Recipient has not completed the active pairing')
        _revoke_notification_deliveries(db)
        db.execute('''UPDATE telegram_integration SET verified_chat_id=candidate_chat_id,
            verified_chat_name=candidate_chat_name,pairing_digest=NULL,pairing_expires=NULL,
            candidate_chat_id=NULL,candidate_chat_name=NULL,updated_at=? WHERE singleton=1''', (now(),))
    return status()


@synchronized
def send_test():
    row = _row()
    if not row or not row['verified_chat_id']:
        raise IntegrationError('A verified recipient is required')
    text = ('<b>Prueba de conexión</b>\n\n'
            '👤 <b>Director</b>, la conexión con AI Video Factory está confirmada.\n\n'
            '<b>Estado</b>\n✅ Bot y destinatario verificados.\n\n'
            '<i>Los próximos avisos de producción llegarán con este mismo formato.</i>')
    result = _call(credential_vault.unprotect(row['token_cipher']), 'sendMessage',
                   {'chat_id': row['verified_chat_id'], 'text': text,
                    'parse_mode': 'HTML', 'disable_web_page_preview': True})
    if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
        raise IntegrationError('Telegram did not confirm the test message')
    return {'sent': True}


def test_connection():
    row = _row()
    if not row: raise IntegrationError('Configure a bot first')
    identity = _call(credential_vault.unprotect(row['token_cipher']), 'getMe')
    if not isinstance(identity, dict) or identity.get('is_bot') is not True or str(identity.get('id')) != row['bot_id']:
        raise IntegrationError('The configured bot identity could not be verified')
    return {'verified': True, 'bot_id': row['bot_id']}


@synchronized
def disconnect():
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _revoke_notification_deliveries(db)
        db.execute('DELETE FROM telegram_integration WHERE singleton=1')
