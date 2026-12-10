"""Official TikTok Desktop Login Kit, token lifecycle and Display API access."""
import hashlib
import json
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import requests

from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation

AUTHORIZE = 'https://www.tiktok.com/v2/auth/authorize/'
TOKEN = 'https://open.tiktokapis.com/v2/oauth/token/'
REVOKE = 'https://open.tiktokapis.com/v2/oauth/revoke/'
USER_INFO = 'https://open.tiktokapis.com/v2/user/info/'
VIDEO_LIST = 'https://open.tiktokapis.com/v2/video/list/'

ENVIRONMENTS = ('sandbox', 'production')
SUPPORTED_SCOPES = ('user.info.basic', 'user.info.profile', 'user.info.stats', 'video.list', 'video.upload')
CORE_SCOPES = ('user.info.basic', 'user.info.profile', 'user.info.stats', 'video.list')
UPLOAD_SCOPE = 'video.upload'
DEFAULT_SCOPES = CORE_SCOPES + (UPLOAD_SCOPE,)
SCOPES = DEFAULT_SCOPES
LOCAL_CALLBACK_PATH = '/api/auth/tiktok/callback'
LOCAL_REDIRECT_URI = 'http://127.0.0.1:8765/api/auth/tiktok/callback'
FLOW_TTL_SECONDS = 600
PROFILE_FIELDS = ('bio_description', 'profile_deep_link', 'is_verified')
STAT_FIELDS = ('follower_count', 'following_count', 'likes_count', 'video_count')
VIDEO_FIELDS = ('id', 'title', 'video_description', 'duration', 'cover_image_url', 'share_url',
                'create_time', 'view_count', 'like_count', 'comment_count', 'share_count')

_lock = threading.RLock()


class TikTokError(ValueError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def _environment(value):
    if value not in ENVIRONMENTS:
        raise TikTokError('Select a supported TikTok environment')
    return value


def _redirect(value):
    try:
        parsed = urlsplit(value)
        local = (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost', '::1')
                 and parsed.port is not None and 1 <= parsed.port <= 65535
                 and parsed.path == LOCAL_CALLBACK_PATH)
        remote = (parsed.scheme == 'https' and bool(parsed.hostname) and parsed.port in (None, 443)
                  and not parsed.username and not parsed.password)
        if not (local or remote) or parsed.username or parsed.password or parsed.query or parsed.fragment or len(value) > 2048:
            raise ValueError()
        if remote and parsed.hostname in ('localhost', '127.0.0.1', '::1'):
            raise ValueError()
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or '/', '', ''))
    except ValueError:
        raise TikTokError('The TikTok redirect must use the local callback path on a loopback port or an HTTPS URL') from None


def _scopes(value):
    if isinstance(value, str):
        value = re.split(r'[,\s]+', value.strip())
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) or not item for item in value):
        return set()
    return {item.strip() for item in value if item.strip()}


def _requested(value):
    if value is None:
        return DEFAULT_SCOPES
    scopes = _scopes(value)
    if not scopes or not scopes.issubset(SUPPORTED_SCOPES):
        raise TikTokError('TikTok scopes must be a supported non-empty subset')
    return tuple(item for item in SUPPORTED_SCOPES if item in scopes)


def _parse_time(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def _json_object(value, default=None):
    try:
        parsed = json.loads(value or '{}')
    except (TypeError, ValueError):
        return {} if default is None else default
    return parsed if isinstance(parsed, dict) else ({} if default is None else default)


def initialize():
    with _lock, connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS tiktok_apps (
            environment TEXT PRIMARY KEY CHECK(environment IN ('sandbox','production')),
            revision INTEGER NOT NULL,client_key BLOB NOT NULL,client_secret BLOB NOT NULL,
            redirect_uri TEXT NOT NULL,scopes TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS tiktok_oauth_flows (
            state_hash TEXT PRIMARY KEY,environment TEXT NOT NULL,app_revision INTEGER NOT NULL,
            redirect_uri TEXT NOT NULL,scopes TEXT NOT NULL,verifier_cipher BLOB NOT NULL,
            created_at TEXT NOT NULL,expires_at TEXT NOT NULL,consumed_at TEXT);
          CREATE TABLE IF NOT EXISTS tiktok_accounts (
            open_id TEXT PRIMARY KEY,display_name TEXT NOT NULL,avatar_url TEXT NOT NULL,
            app_revision INTEGER NOT NULL,access_token_cipher BLOB,refresh_token_cipher BLOB,
            access_expires_at TEXT,refresh_expires_at TEXT,scopes TEXT NOT NULL,state TEXT NOT NULL,
            verified_at TEXT NOT NULL);''')
        columns = {row['name'] for row in db.execute('PRAGMA table_info(tiktok_accounts)')}
        for name, definition in (('environment', "TEXT NOT NULL DEFAULT 'sandbox'"),
                                 ('profile_json', "TEXT NOT NULL DEFAULT '{}'"),
                                 ('stats_json', "TEXT NOT NULL DEFAULT '{}'"),
                                 ('last_display_at', 'TEXT'), ('revoked_at', 'TEXT')):
            if name not in columns:
                db.execute(f'ALTER TABLE tiktok_accounts ADD COLUMN {name} {definition}')
        legacy = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tiktok_app'").fetchone()
        if legacy and not db.execute('SELECT 1 FROM tiktok_apps LIMIT 1').fetchone():
            row = db.execute('SELECT * FROM tiktok_app WHERE singleton=1').fetchone()
            if row:
                db.execute('''INSERT INTO tiktok_apps VALUES(?,?,?,?,?,?,?)''',
                           ('sandbox', row['revision'], row['client_key'], row['client_secret'],
                            row['redirect_uri'], json.dumps(list(DEFAULT_SCOPES)), row['updated_at']))


def _app(environment):
    initialize()
    with connect() as db:
        return db.execute('SELECT * FROM tiktok_apps WHERE environment=?', (environment,)).fetchone()


@serialize_operation
def configure(environment, client_key, client_secret, redirect_uri=None, scopes=None):
    environment = _environment(environment)
    if (not isinstance(client_key, str) or not re.fullmatch(r'[A-Za-z0-9._-]{8,128}', client_key)
            or not isinstance(client_secret, str) or not re.fullmatch(r'[A-Za-z0-9._-]{8,256}', client_secret)):
        raise TikTokError('Invalid TikTok application credentials')
    redirect_uri = _redirect(redirect_uri or LOCAL_REDIRECT_URI)
    requested = _requested(scopes)
    initialize()
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT revision FROM tiktok_apps WHERE environment=?', (environment,)).fetchone()
        revision = (old['revision'] if old else 0) + 1
        db.execute('''INSERT INTO tiktok_apps VALUES(?,?,?,?,?,?,?) ON CONFLICT(environment) DO UPDATE SET
            revision=excluded.revision,client_key=excluded.client_key,client_secret=excluded.client_secret,
            redirect_uri=excluded.redirect_uri,scopes=excluded.scopes,updated_at=excluded.updated_at''',
                   (environment, revision, credential_vault.protect(client_key), credential_vault.protect(client_secret),
                    redirect_uri, json.dumps(list(requested)), now()))
        db.execute('''UPDATE tiktok_accounts SET access_token_cipher=NULL,refresh_token_cipher=NULL,
            state='disconnected',revoked_at=? WHERE environment=?''', (now(), environment))
        db.execute('DELETE FROM tiktok_oauth_flows WHERE environment=?', (environment,))
    return {'configured': True, 'environment': environment, 'revision': revision,
            'redirect_uri': redirect_uri, 'scopes': list(requested)}


def _token_state(row):
    if row['state'] == 'reconnect_required':
        return 'reconnect_required'
    if row['state'] != 'connected':
        return 'disconnected'
    refresh_expiry = _parse_time(row['refresh_expires_at'])
    access_expiry = _parse_time(row['access_expires_at'])
    if not row['refresh_token_cipher'] or not refresh_expiry or refresh_expiry <= datetime.now(timezone.utc):
        return 'reconnect_required'
    if not access_expiry:
        return 'access_expired'
    remaining = access_expiry - datetime.now(timezone.utc)
    if remaining <= timedelta(seconds=0):
        return 'access_expired'
    if remaining <= timedelta(minutes=5):
        return 'expiring'
    return 'active'


def _public_account(row, requested_scopes=()):
    granted = _scopes(json.loads(row['scopes'] or '[]'))
    token_state = _token_state(row)
    profile = _json_object(row['profile_json'])
    stats = _json_object(row['stats_json'])
    connected = row['state'] == 'connected'
    upload_ready = connected and UPLOAD_SCOPE in granted and token_state != 'reconnect_required'
    return {
        'open_id': row['open_id'],
        'environment': row['environment'],
        'display_name': row['display_name'],
        'avatar_url': row['avatar_url'],
        'state': row['state'],
        'token_state': token_state,
        'scopes': sorted(granted),
        'missing_scopes': sorted(set(requested_scopes) - granted),
        'upload_ready': upload_ready,
        'verified_at': row['verified_at'],
        'access_expires_at': row['access_expires_at'],
        'refresh_expires_at': row['refresh_expires_at'],
        'last_display_at': row['last_display_at'],
        'profile': profile,
        'statistics': stats,
        'capabilities': {
            'manual_publishing': True,
            'account_information': connected and 'user.info.basic' in granted,
            'profile': connected and 'user.info.profile' in granted,
            'statistics': connected and 'user.info.stats' in granted,
            'published_videos': connected and 'video.list' in granted,
            'inbox_upload': upload_ready,
        },
    }


def status():
    initialize()
    with connect() as db:
        apps = {row['environment']: row for row in db.execute('SELECT * FROM tiktok_apps')}
        rows = db.execute('''SELECT a.*,p.scopes AS requested_scopes FROM tiktok_accounts a
            LEFT JOIN tiktok_apps p ON p.environment=a.environment
            ORDER BY a.environment,a.display_name,a.open_id''').fetchall()
    environments = {}
    for name in ENVIRONMENTS:
        app = apps.get(name)
        environments[name] = {
            'environment': name,
            'configured': bool(app),
            'revision': app['revision'] if app else 0,
            'redirect_uri': app['redirect_uri'] if app else None,
            'default_redirect_uri': LOCAL_REDIRECT_URI,
            'scopes': json.loads(app['scopes']) if app else list(DEFAULT_SCOPES),
            'supported_scopes': list(SUPPORTED_SCOPES),
        }
    accounts = []
    for row in rows:
        requested = json.loads(row['requested_scopes']) if row['requested_scopes'] else []
        accounts.append(_public_account(row, requested))
    primary = environments['sandbox']
    if not primary['configured'] and environments['production']['configured']:
        primary = environments['production']
    return {
        'configured': any(item['configured'] for item in environments.values()),
        'environment': primary['environment'],
        'revision': primary['revision'],
        'redirect_uri': primary['redirect_uri'],
        'environments': environments,
        'accounts': accounts,
    }

def _response_error(value):
    error = value.get('error') if isinstance(value, dict) else None
    if isinstance(error, dict):
        code = error.get('code')
        if code and code != 'ok':
            return str(code)
    return None


def _token_request(payload):
    try:
        response = requests.post(TOKEN, data=payload, timeout=(5, 25), allow_redirects=False)
        try:
            value = response.json()
        except ValueError:
            value = {}
        code = _response_error(value)
        if response.status_code != 200 or code:
            raise TikTokError('TikTok could not complete the token request', code or f'http_{response.status_code}')
        if not isinstance(value, dict):
            raise TikTokError('TikTok returned an invalid token response')
        return value
    except TikTokError:
        raise
    except requests.RequestException:
        raise TikTokError('TikTok token request failed', 'network_error') from None


def _user_info(access_token, open_id, scopes, strict=True):
    fields = ['open_id', 'union_id', 'avatar_url', 'display_name']
    if 'user.info.profile' in scopes:
        fields.extend(PROFILE_FIELDS)
    if 'user.info.stats' in scopes:
        fields.extend(STAT_FIELDS)
    try:
        response = requests.get(USER_INFO, params={'fields': ','.join(fields)},
                                headers={'Authorization': 'Bearer ' + access_token},
                                timeout=(5, 20), allow_redirects=False)
        try:
            value = response.json()
        except ValueError:
            value = {}
        code = _response_error(value)
        if response.status_code in (401, 403) or code in ('access_token_invalid', 'scope_not_authorized',
                                                           'scope_permission_missed', 'permission_denied'):
            raise TikTokError('TikTok profile permission is unavailable', code or 'permission_missing')
        if response.status_code != 200 or code:
            raise TikTokError('TikTok could not return account information', code or f'http_{response.status_code}')
        data = value.get('data') if isinstance(value, dict) else None
        user = data.get('user') if isinstance(data, dict) else None
        if not isinstance(user, dict) or user.get('open_id') != open_id:
            raise TikTokError('TikTok account identity could not be verified', 'identity_mismatch')
        if not isinstance(user.get('display_name'), str) or not user['display_name'].strip():
            user = {**user, 'display_name': 'Cuenta TikTok'}
        return user
    except TikTokError:
        if strict:
            raise
        return None
    except requests.RequestException:
        if strict:
            raise TikTokError('TikTok account request failed', 'network_error') from None
        return None


def _profile_values(user):
    profile = {key: user[key] for key in PROFILE_FIELDS if key in user}
    stats = {key: user[key] for key in STAT_FIELDS if key in user}
    return profile, stats


def _validated_token(value):
    access = value.get('access_token')
    refresh = value.get('refresh_token')
    ident = value.get('open_id')
    try:
        access_seconds = int(value.get('expires_in'))
        refresh_seconds = int(value.get('refresh_expires_in'))
    except (TypeError, ValueError):
        raise TikTokError('Invalid TikTok token response', 'invalid_token_response') from None
    scopes = sorted(_scopes(value.get('scope')) & set(SUPPORTED_SCOPES))
    if (not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh
            or not isinstance(ident, str) or not ident or access_seconds <= 0 or refresh_seconds <= 0):
        raise TikTokError('TikTok returned incomplete authorization', 'incomplete_authorization')
    stamp = datetime.now(timezone.utc)
    return {
        'access': access,
        'refresh': refresh,
        'open_id': ident,
        'scopes': scopes,
        'access_expires_at': (stamp + timedelta(seconds=access_seconds)).isoformat(),
        'refresh_expires_at': (stamp + timedelta(seconds=refresh_seconds)).isoformat(),
    }


def _state_hash(state):
    return hashlib.sha256(state.encode('utf-8')).hexdigest()


@serialize_operation
def begin(environment='sandbox'):
    environment = _environment(environment)
    initialize()
    with _lock, connect() as db:
        app = db.execute('SELECT * FROM tiktok_apps WHERE environment=?', (environment,)).fetchone()
        if not app:
            raise TikTokError('The TikTok application is not configured for this environment')
        requested = json.loads(app['scopes'])
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = hashlib.sha256(verifier.encode('ascii')).hexdigest()
        stamp = datetime.now(timezone.utc)
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM tiktok_oauth_flows WHERE consumed_at IS NOT NULL OR expires_at<=?',
                   ((stamp - timedelta(days=1)).isoformat(),))
        db.execute('''INSERT INTO tiktok_oauth_flows VALUES(?,?,?,?,?,?,?,?,NULL)''',
                   (_state_hash(state), environment, app['revision'], app['redirect_uri'],
                    json.dumps(requested), credential_vault.protect(verifier), stamp.isoformat(),
                    (stamp + timedelta(seconds=FLOW_TTL_SECONDS)).isoformat()))
    url = AUTHORIZE + '?' + urlencode({
        'client_key': credential_vault.unprotect(app['client_key']),
        'scope': ','.join(requested),
        'redirect_uri': app['redirect_uri'],
        'state': state,
        'response_type': 'code',
        'code_challenge': challenge,
        'code_challenge_method': 'S256',
    })
    return {'authorization_url': url, 'expires_in': FLOW_TTL_SECONDS,
            'environment': environment, 'redirect_uri': app['redirect_uri'], 'scopes': requested}


def _consume_flow(state):
    if not isinstance(state, str) or not 20 <= len(state) <= 200:
        raise TikTokError('Authorization state is invalid', 'invalid_state')
    stamp = datetime.now(timezone.utc)
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM tiktok_oauth_flows WHERE state_hash=?', (_state_hash(state),)).fetchone()
        if not row or row['consumed_at'] or _parse_time(row['expires_at']) <= stamp:
            raise TikTokError('Authorization expired; start again', 'expired_state')
        db.execute('UPDATE tiktok_oauth_flows SET consumed_at=? WHERE state_hash=? AND consumed_at IS NULL',
                   (stamp.isoformat(), row['state_hash']))
    return row


def _parse_callback(callback_url):
    if not isinstance(callback_url, str) or len(callback_url) > 8192:
        raise TikTokError('Invalid authorization callback')
    callback = urlsplit(callback_url)
    if callback.fragment:
        raise TikTokError('Invalid authorization callback')
    query = parse_qs(callback.query, keep_blank_values=True)
    states = query.get('state', [])
    codes = query.get('code', [])
    errors = query.get('error', [])
    if len(states) != 1 or (not codes and not errors) or len(codes) > 1 or len(errors) > 1:
        raise TikTokError('Authorization callback did not match', 'invalid_callback')
    base = urlunsplit((callback.scheme, callback.netloc, callback.path or '/', '', ''))
    return base, states[0], codes[0] if codes else None, errors[0] if errors else None


def _finish(state, code, callback_base=None, provider_error=None):
    flow = _consume_flow(state)
    if callback_base and callback_base != flow['redirect_uri']:
        raise TikTokError('Authorization callback did not match', 'redirect_mismatch')
    if provider_error:
        raise TikTokError('TikTok authorization was not completed', 'provider_denied')
    if not isinstance(code, str) or not 1 <= len(code) <= 4096 or any(ord(char) < 33 or ord(char) > 126 for char in code):
        raise TikTokError('Authorization code is invalid', 'invalid_code')
    initialize()
    with connect() as db:
        app = db.execute('SELECT * FROM tiktok_apps WHERE environment=? AND revision=?',
                         (flow['environment'], flow['app_revision'])).fetchone()
    if not app:
        raise TikTokError('Application configuration changed; start again', 'configuration_changed')
    value = _token_request({
        'client_key': credential_vault.unprotect(app['client_key']),
        'client_secret': credential_vault.unprotect(app['client_secret']),
        'code': code,
        'grant_type': 'authorization_code',
        'redirect_uri': flow['redirect_uri'],
        'code_verifier': credential_vault.unprotect(flow['verifier_cipher']),
    })
    token = _validated_token(value)
    user = _user_info(token['access'], token['open_id'], token['scopes'], strict=False)
    profile, stats = _profile_values(user or {})
    display_name = user.get('display_name') if user and isinstance(user.get('display_name'), str) else 'Cuenta TikTok'
    avatar = str(user.get('avatar_url') or '') if user else ''
    stamp = now()
    with _lock, connect() as db:
        db.execute('BEGIN IMMEDIATE')
        check = db.execute('SELECT revision FROM tiktok_apps WHERE environment=?',
                           (flow['environment'],)).fetchone()
        if not check or check['revision'] != flow['app_revision']:
            raise TikTokError('Application configuration changed; start again', 'configuration_changed')
        db.execute('''INSERT INTO tiktok_accounts(
              open_id,display_name,avatar_url,app_revision,access_token_cipher,refresh_token_cipher,
              access_expires_at,refresh_expires_at,scopes,state,verified_at,environment,profile_json,
              stats_json,last_display_at,revoked_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)
            ON CONFLICT(open_id) DO UPDATE SET display_name=excluded.display_name,avatar_url=excluded.avatar_url,
              app_revision=excluded.app_revision,access_token_cipher=excluded.access_token_cipher,
              refresh_token_cipher=excluded.refresh_token_cipher,access_expires_at=excluded.access_expires_at,
              refresh_expires_at=excluded.refresh_expires_at,scopes=excluded.scopes,state=excluded.state,
              verified_at=excluded.verified_at,environment=excluded.environment,profile_json=excluded.profile_json,
              stats_json=excluded.stats_json,last_display_at=excluded.last_display_at,revoked_at=NULL''',
                   (token['open_id'], display_name[:200], avatar[:2048], flow['app_revision'],
                    credential_vault.protect(token['access']), credential_vault.protect(token['refresh']),
                    token['access_expires_at'], token['refresh_expires_at'], json.dumps(token['scopes']),
                    'connected', stamp, flow['environment'], json.dumps(profile, ensure_ascii=False),
                    json.dumps(stats, ensure_ascii=False), stamp if user else None))
    return status()

@serialize_operation
def complete(callback_url):
    base, state, code, provider_error = _parse_callback(callback_url)
    return _finish(state, code, base, provider_error)


@serialize_operation
def complete_local(state, code, provider_error=None):
    """Complete the registered loopback callback without trusting its Host header."""
    return _finish(state, code, None, provider_error)


def _account(open_id, environment=None):
    initialize()
    if not isinstance(open_id, str) or not open_id or len(open_id) > 500:
        raise TikTokError('Invalid TikTok account')
    with connect() as db:
        if environment:
            return db.execute('SELECT * FROM tiktok_accounts WHERE open_id=? AND environment=?',
                              (open_id, _environment(environment))).fetchone()
        return db.execute('SELECT * FROM tiktok_accounts WHERE open_id=?', (open_id,)).fetchone()


def _stored_access(open_id, environment=None):
    row = _account(open_id, environment)
    if not row or row['state'] != 'connected' or not row['refresh_token_cipher']:
        raise TikTokError('TikTok account is not connected', 'not_connected')
    app = _app(row['environment'])
    if not app or row['app_revision'] != app['revision']:
        raise TikTokError('TikTok application configuration changed; reconnect the account', 'configuration_changed')
    refresh_expiry = _parse_time(row['refresh_expires_at'])
    if not refresh_expiry or refresh_expiry <= datetime.now(timezone.utc):
        raise TikTokError('TikTok authorization expired; reconnect the account', 'refresh_expired')
    access_expiry = _parse_time(row['access_expires_at'])
    if access_expiry and access_expiry > datetime.now(timezone.utc) + timedelta(seconds=120) and row['access_token_cipher']:
        return credential_vault.unprotect(row['access_token_cipher']), row
    try:
        value = _token_request({
            'client_key': credential_vault.unprotect(app['client_key']),
            'client_secret': credential_vault.unprotect(app['client_secret']),
            'grant_type': 'refresh_token',
            'refresh_token': credential_vault.unprotect(row['refresh_token_cipher']),
        })
    except TikTokError as exc:
        if exc.code in ('invalid_grant','invalid_token','expired_token','refresh_expired'):
            with _lock, connect() as db:
                db.execute('''UPDATE tiktok_accounts SET access_token_cipher=NULL,state='reconnect_required',
                    verified_at=? WHERE open_id=? AND environment=? AND refresh_token_cipher=?''',
                    (now(), open_id, row['environment'], row['refresh_token_cipher']))
            raise TikTokError('TikTok authorization expired; reconnect the account', 'refresh_expired') from exc
        raise
    token = _validated_token(value)
    if token['open_id'] != open_id:
        raise TikTokError('TikTok account identity changed', 'identity_mismatch')
    with _lock, connect() as db:
        changed = db.execute('''UPDATE tiktok_accounts SET access_token_cipher=?,refresh_token_cipher=?,
            access_expires_at=?,refresh_expires_at=?,scopes=?,verified_at=? WHERE open_id=? AND environment=?
            AND state='connected' AND app_revision=? AND refresh_token_cipher=?''',
            (credential_vault.protect(token['access']), credential_vault.protect(token['refresh']),
             token['access_expires_at'], token['refresh_expires_at'], json.dumps(token['scopes']), now(),
             open_id, row['environment'], app['revision'], row['refresh_token_cipher'])).rowcount
        if not changed and not db.execute('''SELECT 1 FROM tiktok_accounts WHERE open_id=? AND environment=?
                AND state='connected' AND access_expires_at=? AND refresh_expires_at=?''',
                (open_id, row['environment'], token['access_expires_at'], token['refresh_expires_at'])).fetchone():
            raise TikTokError('TikTok connection changed during refresh', 'refresh_conflict')
    return token['access'], row


@serialize_operation
def access_token(open_id, environment=None):
    """Return a short-lived access token; refresh-token rotation is persisted atomically."""
    return _stored_access(open_id, environment)[0]


@serialize_operation
def validate(open_id, environment=None):
    row = _account(open_id, environment)
    if not row:
        raise TikTokError('TikTok account not found', 'not_found')
    access, _ = _stored_access(open_id, row['environment'])
    scopes = set(json.loads(row['scopes'] or '[]'))
    try:
        user = _user_info(access, open_id, scopes, strict=True)
    except TikTokError as exc:
        result = status()
        result['validation'] = {'ok': False, 'reason': exc.code or 'display_unavailable'}
        return result
    profile, stats = _profile_values(user)
    with connect() as db:
        changed = db.execute('''UPDATE tiktok_accounts SET display_name=?,avatar_url=?,verified_at=?,
            profile_json=?,stats_json=?,last_display_at=? WHERE open_id=? AND environment=?
            AND state='connected' AND app_revision=?''',
            (user['display_name'][:200], str(user.get('avatar_url') or '')[:2048], now(),
             json.dumps(profile, ensure_ascii=False), json.dumps(stats, ensure_ascii=False), now(),
             open_id, row['environment'], row['app_revision'])).rowcount
    if not changed:
        raise TikTokError('TikTok connection changed during validation', 'validation_conflict')
    result = status()
    result['validation'] = {'ok': True, 'reason': None}
    return result


def account_details(open_id, environment=None):
    """Read stored account data and refresh it through the official Display API."""
    row = _account(open_id, environment)
    if not row:
        raise TikTokError('TikTok account not found', 'not_found')
    requested = _scopes(json.loads((_app(row['environment']) or {'scopes': '[]'})['scopes'] or '[]'))
    account = _public_account(row, requested)
    scopes = set(account['scopes'])
    if row['state'] != 'connected':
        return {'account': account, 'display_available': False, 'reason': 'not_connected'}
    if 'user.info.basic' not in scopes:
        return {'account': account, 'display_available': False, 'reason': 'permission_missing'}
    try:
        access, _ = _stored_access(open_id, row['environment'])
        user = _user_info(access, open_id, scopes, strict=True)
    except TikTokError as exc:
        return {'account': account, 'display_available': False, 'reason': exc.code or 'display_unavailable'}
    profile, stats = _profile_values(user)
    with connect() as db:
        db.execute('''UPDATE tiktok_accounts SET display_name=?,avatar_url=?,profile_json=?,stats_json=?,
            last_display_at=?,verified_at=? WHERE open_id=? AND environment=? AND state='connected' ''',
            (user['display_name'][:200], str(user.get('avatar_url') or '')[:2048],
             json.dumps(profile, ensure_ascii=False), json.dumps(stats, ensure_ascii=False), now(), now(),
             open_id, row['environment']))
        updated = db.execute('SELECT * FROM tiktok_accounts WHERE open_id=? AND environment=?',
                             (open_id, row['environment'])).fetchone()
    return {'account': _public_account(updated, requested), 'display_available': True, 'reason': None}


def videos(open_id, environment=None, cursor=0, max_count=20):
    """List published videos through the Display API when video.list was granted."""
    row = _account(open_id, environment)
    if not row:
        raise TikTokError('TikTok account not found', 'not_found')
    scopes = _scopes(json.loads(row['scopes'] or '[]'))
    if row['state'] != 'connected' or 'video.list' not in scopes:
        return {'available': False, 'reason': 'permission_missing', 'videos': [],
                'cursor': 0, 'has_more': False}
    try:
        cursor = int(cursor)
        max_count = int(max_count)
        if cursor < 0 or not 1 <= max_count <= 20:
            raise ValueError()
    except (TypeError, ValueError):
        raise TikTokError('Invalid TikTok video query', 'invalid_query') from None
    try:
        access, _ = _stored_access(open_id, row['environment'])
        response = requests.post(VIDEO_LIST, params={'fields': ','.join(VIDEO_FIELDS)},
                                 json={'cursor': cursor, 'max_count': max_count},
                                 headers={'Authorization': 'Bearer ' + access,
                                          'Content-Type': 'application/json; charset=UTF-8'},
                                 timeout=(5, 25), allow_redirects=False)
        try:
            value = response.json()
        except ValueError:
            value = {}
        code = _response_error(value)
        if response.status_code in (401, 403) or code in ('access_token_invalid', 'scope_not_authorized',
                                                           'scope_permission_missed', 'permission_denied'):
            return {'available': False, 'reason': code or 'permission_missing', 'videos': [],
                    'cursor': cursor, 'has_more': False}
        if response.status_code != 200 or code:
            return {'available': False, 'reason': code or f'http_{response.status_code}', 'videos': [],
                    'cursor': cursor, 'has_more': False}
        data = value.get('data') if isinstance(value, dict) else None
        items = data.get('videos') if isinstance(data, dict) else None
        if not isinstance(items, list):
            return {'available': False, 'reason': 'invalid_response', 'videos': [],
                    'cursor': cursor, 'has_more': False}
        clean = []
        for item in items[:max_count]:
            if isinstance(item, dict):
                clean.append({key: item[key] for key in VIDEO_FIELDS if key in item})
        return {'available': True, 'reason': None, 'videos': clean,
                'cursor': int(data.get('cursor') or cursor), 'has_more': bool(data.get('has_more'))}
    except TikTokError as exc:
        return {'available': False, 'reason': exc.code or 'api_unavailable', 'videos': [],
                'cursor': cursor, 'has_more': False}
    except requests.RequestException:
        return {'available': False, 'reason': 'network_error', 'videos': [],
                'cursor': cursor, 'has_more': False}


def _revoke(app, token):
    if not token:
        return 'not_required'
    try:
        response = requests.post(REVOKE, data={
            'client_key': credential_vault.unprotect(app['client_key']),
            'client_secret': credential_vault.unprotect(app['client_secret']),
            'token': token,
        }, timeout=(5, 20), allow_redirects=False)
        try:
            value = response.json()
        except ValueError:
            value = {}
        if response.status_code == 200 and not _response_error(value):
            return 'confirmed'
    except (requests.RequestException, credential_vault.VaultError):
        pass
    return 'unconfirmed'


@serialize_operation
def disconnect(open_id, environment=None):
    row = _account(open_id, environment)
    if not row:
        raise TikTokError('TikTok account not found', 'not_found')
    token = None
    try:
        access_expiry = _parse_time(row['access_expires_at'])
        if row['access_token_cipher'] and access_expiry and access_expiry > datetime.now(timezone.utc):
            token = credential_vault.unprotect(row['access_token_cipher'])
        elif row['refresh_token_cipher']:
            token = credential_vault.unprotect(row['refresh_token_cipher'])
    except credential_vault.VaultError:
        token = None
    app = _app(row['environment'])
    revocation = _revoke(app, token) if app else 'unconfirmed'
    with _lock, connect() as db:
        if not db.execute('''UPDATE tiktok_accounts SET access_token_cipher=NULL,refresh_token_cipher=NULL,
            state='disconnected',verified_at=?,revoked_at=? WHERE open_id=? AND environment=?''',
            (now(), now(), open_id, row['environment'])).rowcount:
            raise TikTokError('TikTok account not found', 'not_found')
    return {'disconnected': True, 'revocation': revocation, 'environment': row['environment']}
