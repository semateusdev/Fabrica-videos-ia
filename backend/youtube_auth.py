"""YouTube desktop OAuth with PKCE, loopback callback and user-scoped credentials."""
import base64
import hashlib
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import requests
from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation

READ_SCOPE = 'https://www.googleapis.com/auth/youtube.readonly'
UPLOAD_SCOPE = 'https://www.googleapis.com/auth/youtube.upload'
MANAGE_SCOPE = 'https://www.googleapis.com/auth/youtube.force-ssl'
_lock = threading.RLock()
_flow = None


class YouTubeError(RuntimeError):
    pass


def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS youtube_app (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
            client_id BLOB NOT NULL, client_secret BLOB NOT NULL, updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_accounts (
            channel_id TEXT PRIMARY KEY, channel_name TEXT NOT NULL, app_revision INTEGER NOT NULL,
            refresh_token BLOB, scopes TEXT NOT NULL, state TEXT NOT NULL, verified_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS youtube_metrics_consent (
            account_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),updated_at TEXT NOT NULL);''')


@serialize_operation
def configure(client_id, client_secret):
    if not re.fullmatch(r'[A-Za-z0-9._-]+\.apps\.googleusercontent\.com', client_id) or not re.fullmatch(r'[A-Za-z0-9._-]{6,512}', client_secret):
        raise YouTubeError('Invalid desktop OAuth application credentials')
    encrypted_id = credential_vault.protect(client_id)
    encrypted_secret = credential_vault.protect(client_secret)
    initialize()
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision FROM youtube_app WHERE singleton=1').fetchone()
        revision = row['revision'] + 1 if row else 1
        db.execute('''INSERT INTO youtube_app VALUES(1,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
            revision=excluded.revision,client_id=excluded.client_id,client_secret=excluded.client_secret,updated_at=excluded.updated_at''',
            (revision, encrypted_id, encrypted_secret, now()))
        db.execute("UPDATE youtube_accounts SET refresh_token=NULL,state='disconnected'")
        db.execute('DELETE FROM youtube_metrics_consent')
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_metric_observations'").fetchone():
            db.execute("DELETE FROM publication_metric_observations WHERE platform='youtube'")
    return {'configured': True, 'revision': revision}


def status():
    initialize()
    with connect() as db:
        app = db.execute('SELECT revision FROM youtube_app WHERE singleton=1').fetchone()
        accounts = [dict(row) for row in db.execute('''SELECT a.channel_id,a.channel_name,a.scopes,a.state,a.verified_at,
            COALESCE(c.enabled,0) AS metrics_enabled FROM youtube_accounts a LEFT JOIN youtube_metrics_consent c ON c.account_id=a.channel_id
            ORDER BY a.channel_name,a.channel_id''')]
    for account in accounts:
        account['scopes'] = json.loads(account['scopes']);account['metrics_enabled']=bool(account['metrics_enabled'])
    return {'configured': bool(app), 'revision': app['revision'] if app else 0, 'accounts': accounts,
            'authorization': flow_status()}


def _post_token(data):
    try:
        response = requests.post('https://oauth2.googleapis.com/token', data=data, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200: raise YouTubeError('Google could not authorize this request')
        value = response.json()
        if not isinstance(value, dict): raise YouTubeError('Invalid authorization response')
        return value
    except (requests.RequestException, ValueError):
        raise YouTubeError('Google authorization service is unavailable') from None


def _channels(access_token):
    try:
        response = requests.get('https://www.googleapis.com/youtube/v3/channels',
            params={'part':'snippet', 'mine':'true', 'maxResults':50},
            headers={'Authorization':'Bearer ' + access_token}, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200: raise YouTubeError('YouTube could not verify the channel')
        body = response.json()
        items = body.get('items', [])
        if not isinstance(items, list) or body.get('nextPageToken'):
            raise YouTubeError('Channel discovery requires additional review')
        result = []
        for item in items:
            ident, title = item.get('id'), item.get('snippet', {}).get('title')
            if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ident) or not isinstance(title, str) or not title:
                raise YouTubeError('YouTube returned invalid channel details')
            result.append((ident, title[:200]))
        if not result: raise YouTubeError('No authorized YouTube channel was returned')
        return result
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        raise YouTubeError('YouTube channel discovery failed') from None


@serialize_operation
def _finish(flow, code):
    token = _post_token({'code': code, 'client_id': flow['client_id'], 'client_secret': flow['client_secret'],
        'redirect_uri': flow['redirect_uri'], 'grant_type':'authorization_code', 'code_verifier':flow['verifier']})
    granted = set(str(token.get('scope', '')).split())
    refresh, access = token.get('refresh_token'), token.get('access_token')
    if not set(flow['scopes']).issubset(granted) or not isinstance(refresh, str) or not refresh or not isinstance(access, str) or not access:
        raise YouTubeError('Required access or refresh token was not granted')
    channels = _channels(access)
    cipher = credential_vault.protect(refresh)
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        app = db.execute('SELECT revision FROM youtube_app WHERE singleton=1').fetchone()
        if not app or app['revision'] != flow['revision']: raise YouTubeError('Application configuration changed during authorization')
        for ident, name in channels:
            db.execute('''INSERT INTO youtube_accounts VALUES(?,?,?,?,?,?,?) ON CONFLICT(channel_id) DO UPDATE SET
                channel_name=excluded.channel_name,app_revision=excluded.app_revision,refresh_token=excluded.refresh_token,
                scopes=excluded.scopes,state=excluded.state,verified_at=excluded.verified_at''',
                (ident, name, flow['revision'], cipher, json.dumps(sorted(granted)), 'connected', now()))


def flow_status():
    with _lock:
        return _flow['status'] if _flow else 'idle'


def start(upload=False, manage=False):
    global _flow
    initialize()
    with _lock:
        if _flow and _flow['status'] == 'pending': raise YouTubeError('An authorization is already in progress')
        with connect() as db:
            app = db.execute('SELECT * FROM youtube_app WHERE singleton=1').fetchone()
        if not app: raise YouTubeError('Configure the desktop application first')
        flow = {'state': secrets.token_urlsafe(32), 'verifier': secrets.token_urlsafe(64),
                'client_id': credential_vault.unprotect(app['client_id']),
                'client_secret': credential_vault.unprotect(app['client_secret']),
                'revision':app['revision'], 'status':'pending', 'expires':time.monotonic() + 180,
                'scopes':[READ_SCOPE] + ([UPLOAD_SCOPE] if upload else []) + ([MANAGE_SCOPE] if manage else [])}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass  # Authorization codes must never reach logs.
            def do_GET(self):
                query = parse_qs(urlsplit(self.path).query)
                state, codes = query.get('state', []), query.get('code', [])
                if len(state) != 1 or not secrets.compare_digest(state[0], flow['state']):
                    self.send_response(400); self.end_headers(); return
                try:
                    if len(codes) != 1 or not codes[0] or len(codes[0]) > 4096: raise YouTubeError('Authorization was not completed')
                    _finish(flow, codes[0])
                    flow['status'] = 'connected'
                    message = 'Autorización completada. Puedes volver a AI Video Factory.'
                except Exception:
                    flow['status'] = 'failed'
                    message = 'No se pudo completar la autorización. Vuelve a la aplicación para intentarlo de nuevo.'
                self.send_response(200); self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Cache-Control', 'no-store'); self.end_headers()
                try: self.wfile.write(message.encode('utf-8'))
                except (BrokenPipeError, ConnectionResetError): pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        server.timeout = 1
        flow['redirect_uri'] = f'http://127.0.0.1:{server.server_port}/'
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow['verifier'].encode()).digest()).decode().rstrip('=')
        url = 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
            'client_id':flow['client_id'], 'redirect_uri':flow['redirect_uri'], 'response_type':'code',
            'scope':' '.join(flow['scopes']), 'state':flow['state'], 'code_challenge':challenge,
            'code_challenge_method':'S256', 'access_type':'offline', 'prompt':'consent'})
        _flow = flow

        def listen():
            try:
                while flow['status'] == 'pending' and time.monotonic() < flow['expires']:
                    server.handle_request()
                if flow['status'] == 'pending': flow['status'] = 'expired'
            finally:
                server.server_close()
                for key in ('state', 'verifier', 'client_id', 'client_secret'): flow.pop(key, None)
        threading.Thread(target=listen, daemon=True).start()
        return {'authorization_url':url, 'expires_in':180}


@serialize_operation
def disconnect(channel_id):
    initialize()
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        changed = db.execute("UPDATE youtube_accounts SET refresh_token=NULL,state='disconnected' WHERE channel_id=?", (channel_id,)).rowcount
        db.execute('DELETE FROM youtube_metrics_consent WHERE account_id=?',(channel_id,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_metric_observations'").fetchone():
            db.execute("DELETE FROM publication_metric_observations WHERE platform='youtube' AND account_id=?",(channel_id,))
    if not changed: raise YouTubeError('YouTube channel not found')


@serialize_operation
def metrics_consent(channel_id, enabled):
    if type(enabled) is not bool:raise YouTubeError('Invalid metrics preference')
    initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute("SELECT 1 FROM youtube_accounts WHERE channel_id=? AND state='connected' AND refresh_token IS NOT NULL",(channel_id,)).fetchone():
            raise YouTubeError('YouTube account is not connected')
        if enabled:
            db.execute('INSERT OR REPLACE INTO youtube_metrics_consent VALUES(?,1,?)',(channel_id,now()))
        else:
            db.execute('DELETE FROM youtube_metrics_consent WHERE account_id=?',(channel_id,))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_metric_observations'").fetchone():
                db.execute("DELETE FROM publication_metric_observations WHERE platform='youtube' AND account_id=?",(channel_id,))
    return {'enabled':enabled}


def validate(channel_id):
    initialize()
    with _lock, connect() as db:
        row = db.execute('''SELECT a.*,p.client_id,p.client_secret,p.revision FROM youtube_accounts a
            JOIN youtube_app p ON p.singleton=1 WHERE a.channel_id=?''', (channel_id,)).fetchone()
        if not row or row['state'] != 'connected' or not row['refresh_token'] or row['app_revision'] != row['revision']:
            raise YouTubeError('YouTube account is not connected')
        credentials = {'client_id':credential_vault.unprotect(row['client_id']),
            'client_secret':credential_vault.unprotect(row['client_secret']),
            'refresh_token':credential_vault.unprotect(row['refresh_token']), 'grant_type':'refresh_token'}
    token = _post_token(credentials)
    access = token.get('access_token')
    if not isinstance(access, str) or not access: raise YouTubeError('Google did not return an access token')
    if channel_id not in {ident for ident, _ in _channels(access)}:
        raise YouTubeError('The authorized YouTube channel no longer matches')
    with _lock, connect() as db:
        updated = db.execute("UPDATE youtube_accounts SET verified_at=? WHERE channel_id=? AND state='connected' AND app_revision=? AND refresh_token=?", (now(),channel_id,row['app_revision'],row['refresh_token'])).rowcount
    if not updated: raise YouTubeError('YouTube connection changed during validation')
    return {'verified': True, 'channel_id':channel_id}
