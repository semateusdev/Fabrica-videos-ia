"""Official TikTok Login Kit authorization and verified-account storage."""
import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import requests

from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation

AUTHORIZE='https://www.tiktok.com/v2/auth/authorize/'
TOKEN='https://open.tiktokapis.com/v2/oauth/token/'
USER_INFO='https://open.tiktokapis.com/v2/user/info/'
SCOPES=('user.info.basic','video.upload')
UPLOAD_SCOPE='video.upload'
_lock=threading.RLock()
_flow=None


class TikTokError(ValueError): pass


def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS tiktok_app (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),revision INTEGER NOT NULL,
            client_key BLOB NOT NULL,client_secret BLOB NOT NULL,redirect_uri TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS tiktok_accounts (
            open_id TEXT PRIMARY KEY,display_name TEXT NOT NULL,avatar_url TEXT NOT NULL,
            app_revision INTEGER NOT NULL,access_token_cipher BLOB,refresh_token_cipher BLOB,
            access_expires_at TEXT,refresh_expires_at TEXT,scopes TEXT NOT NULL,state TEXT NOT NULL,verified_at TEXT NOT NULL);''')


def _redirect(value):
    try:
        parsed=urlsplit(value)
        if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.port not in (None,443)
            or parsed.hostname in ('localhost','127.0.0.1','::1') or len(value)>2048):
            raise ValueError()
        return urlunsplit(('https',parsed.netloc,parsed.path or '/','',''))
    except ValueError: raise TikTokError('An existing HTTPS callback URL is required') from None


def _scopes(value):
    if isinstance(value,str): value=re.split(r'[,\s]+',value.strip())
    if not isinstance(value,list) or any(not isinstance(item,str) or not item for item in value):return set()
    return set(value)


@serialize_operation
def configure(client_key,client_secret,redirect_uri):
    global _flow
    if (not re.fullmatch(r'[A-Za-z0-9._-]{8,128}',client_key)
        or not re.fullmatch(r'[A-Za-z0-9._-]{8,256}',client_secret)):
        raise TikTokError('Invalid TikTok application credentials')
    redirect_uri=_redirect(redirect_uri);initialize()
    with _lock,connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT revision FROM tiktok_app WHERE singleton=1').fetchone()
        revision=(old['revision'] if old else 0)+1
        db.execute('''INSERT INTO tiktok_app VALUES(1,?,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
            revision=excluded.revision,client_key=excluded.client_key,client_secret=excluded.client_secret,
            redirect_uri=excluded.redirect_uri,updated_at=excluded.updated_at''',
            (revision,credential_vault.protect(client_key),credential_vault.protect(client_secret),redirect_uri,now()))
        db.execute("UPDATE tiktok_accounts SET access_token_cipher=NULL,refresh_token_cipher=NULL,state='disconnected'")
        _flow=None
    return {'configured':True,'revision':revision,'redirect_uri':redirect_uri}


def status():
    initialize()
    with connect() as db:
        app=db.execute('SELECT revision,redirect_uri FROM tiktok_app WHERE singleton=1').fetchone()
        rows=db.execute('''SELECT open_id,display_name,avatar_url,app_revision,access_expires_at,
            refresh_expires_at,scopes,state,verified_at FROM tiktok_accounts ORDER BY display_name,open_id''').fetchall()
    accounts=[]
    for row in rows:
        item=dict(row);item['scopes']=json.loads(item['scopes']);item['upload_ready']=(
            item['state']=='connected' and UPLOAD_SCOPE in item['scopes']);accounts.append(item)
    return {'configured':bool(app),'revision':app['revision'] if app else 0,
            'redirect_uri':app['redirect_uri'] if app else None,'accounts':accounts}


def _token_request(payload):
    try:
        response=requests.post(TOKEN,data=payload,timeout=(5,25),allow_redirects=False)
        if response.status_code!=200:raise TikTokError('TikTok could not complete authorization')
        value=response.json()
        if not isinstance(value,dict) or value.get('error'):
            raise TikTokError('TikTok rejected the authorization')
        return value
    except (requests.RequestException,ValueError):raise TikTokError('TikTok authorization request failed') from None


def _user_info(access_token,open_id):
    try:
        response=requests.get(USER_INFO,params={'fields':'open_id,union_id,avatar_url,display_name'},
            headers={'Authorization':'Bearer '+access_token},timeout=(5,20),allow_redirects=False)
        if response.status_code!=200:raise TikTokError('TikTok could not verify the account')
        value=response.json();error=value.get('error') if isinstance(value,dict) else None
        user=value.get('data',{}).get('user') if isinstance(value,dict) and isinstance(value.get('data'),dict) else None
        if (not isinstance(value,dict) or (error and error.get('code')!='ok') or not isinstance(user,dict)
            or user.get('open_id')!=open_id or not isinstance(user.get('display_name'),str)
            or not user['display_name'].strip()):
            raise TikTokError('TikTok account identity could not be verified')
        return user
    except (requests.RequestException,ValueError):raise TikTokError('TikTok account request failed') from None


def _validated_token(value):
    access=value.get('access_token');refresh=value.get('refresh_token');ident=value.get('open_id')
    try:access_seconds=int(value.get('expires_in'));refresh_seconds=int(value.get('refresh_expires_in'))
    except (TypeError,ValueError):raise TikTokError('Invalid TikTok token response') from None
    scopes=_scopes(value.get('scope'))
    if (not isinstance(access,str) or not access or not isinstance(refresh,str) or not refresh
        or not isinstance(ident,str) or not ident or access_seconds<=0 or refresh_seconds<=0
        or not set(SCOPES).issubset(scopes)):
        raise TikTokError('TikTok returned incomplete authorization')
    stamp=datetime.now(timezone.utc)
    return {'access':access,'refresh':refresh,'open_id':ident,'scopes':sorted(scopes),
            'access_expires_at':(stamp+timedelta(seconds=access_seconds)).isoformat(),
            'refresh_expires_at':(stamp+timedelta(seconds=refresh_seconds)).isoformat()}


@serialize_operation
def begin():
    global _flow
    initialize()
    with _lock,connect() as db:row=db.execute('SELECT * FROM tiktok_app WHERE singleton=1').fetchone()
    if not row:raise TikTokError('TikTok application is not configured')
    state=secrets.token_urlsafe(32)
    _flow={'state':state,'revision':row['revision'],'redirect_uri':row['redirect_uri'],'expires':time.monotonic()+600}
    url=AUTHORIZE+'?'+urlencode({'client_key':credential_vault.unprotect(row['client_key']),
        'scope':','.join(SCOPES),'redirect_uri':row['redirect_uri'],'state':state,'response_type':'code'})
    return {'authorization_url':url,'expires_in':600}


@serialize_operation
def complete(callback_url):
    global _flow
    if not isinstance(callback_url,str) or len(callback_url)>8192:raise TikTokError('Invalid callback')
    with _lock:flow=_flow;_flow=None
    if not flow or time.monotonic()>flow['expires']:raise TikTokError('Authorization expired; start again')
    try:
        callback=urlsplit(callback_url);base=urlunsplit((callback.scheme,callback.netloc,callback.path or '/','',''))
        query=parse_qs(callback.query,strict_parsing=True)
        state=query.get('state',[]);code=query.get('code',[])
        if (base!=flow['redirect_uri'] or callback.fragment or len(state)!=1 or len(code)!=1
            or not secrets.compare_digest(state[0],flow['state']) or not 1<=len(code[0])<=4096):raise ValueError()
    except ValueError:raise TikTokError('Authorization callback did not match') from None
    initialize()
    with connect() as db:app=db.execute('SELECT * FROM tiktok_app WHERE singleton=1').fetchone()
    if not app or app['revision']!=flow['revision']:raise TikTokError('Application configuration changed')
    value=_token_request({'client_key':credential_vault.unprotect(app['client_key']),
        'client_secret':credential_vault.unprotect(app['client_secret']),'code':code[0],
        'grant_type':'authorization_code','redirect_uri':flow['redirect_uri']})
    token=_validated_token(value);user=_user_info(token['access'],token['open_id'])
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        check=db.execute('SELECT revision FROM tiktok_app WHERE singleton=1').fetchone()
        if not check or check['revision']!=flow['revision']:raise TikTokError('Application configuration changed')
        db.execute('''INSERT INTO tiktok_accounts VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(open_id) DO UPDATE SET
            display_name=excluded.display_name,avatar_url=excluded.avatar_url,app_revision=excluded.app_revision,
            access_token_cipher=excluded.access_token_cipher,refresh_token_cipher=excluded.refresh_token_cipher,
            access_expires_at=excluded.access_expires_at,refresh_expires_at=excluded.refresh_expires_at,
            scopes=excluded.scopes,state=excluded.state,verified_at=excluded.verified_at''',
            (token['open_id'],user['display_name'][:200],str(user.get('avatar_url') or '')[:2048],flow['revision'],
             credential_vault.protect(token['access']),credential_vault.protect(token['refresh']),
             token['access_expires_at'],token['refresh_expires_at'],json.dumps(token['scopes']),'connected',now()))
    return status()


def _stored_access(open_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT a.*,p.client_key,p.client_secret,p.revision AS current_revision
            FROM tiktok_accounts a JOIN tiktok_app p ON p.singleton=1 WHERE a.open_id=?''',(open_id,)).fetchone()
    if (not row or row['state']!='connected' or not row['refresh_token_cipher']
        or row['app_revision']!=row['current_revision']):raise TikTokError('TikTok account is not connected')
    access_expiry=datetime.fromisoformat(row['access_expires_at']) if row['access_expires_at'] else None
    if access_expiry and access_expiry>datetime.now(timezone.utc)+timedelta(seconds=120) and row['access_token_cipher']:
        return credential_vault.unprotect(row['access_token_cipher']),row
    value=_token_request({'client_key':credential_vault.unprotect(row['client_key']),
        'client_secret':credential_vault.unprotect(row['client_secret']),
        'grant_type':'refresh_token','refresh_token':credential_vault.unprotect(row['refresh_token_cipher'])})
    token=_validated_token(value)
    if token['open_id']!=open_id:raise TikTokError('TikTok account identity changed')
    with connect() as db:
        changed=db.execute('''UPDATE tiktok_accounts SET access_token_cipher=?,refresh_token_cipher=?,access_expires_at=?,
            refresh_expires_at=?,scopes=?,verified_at=? WHERE open_id=? AND state='connected' AND app_revision=? AND refresh_token_cipher=?''',
            (credential_vault.protect(token['access']),credential_vault.protect(token['refresh']),token['access_expires_at'],
             token['refresh_expires_at'],json.dumps(token['scopes']),now(),open_id,row['current_revision'],row['refresh_token_cipher'])).rowcount
    if not changed:raise TikTokError('TikTok connection changed during refresh')
    return token['access'],row


def access_token(open_id):
    """Return a short-lived token; refresh-token rotation is persisted atomically."""
    return _stored_access(open_id)[0]


@serialize_operation
def validate(open_id):
    access,row=_stored_access(open_id);user=_user_info(access,open_id)
    with connect() as db:
        changed=db.execute('''UPDATE tiktok_accounts SET display_name=?,avatar_url=?,verified_at=?
            WHERE open_id=? AND state='connected' AND app_revision=?''',
            (user['display_name'][:200],str(user.get('avatar_url') or '')[:2048],now(),open_id,row['current_revision'])).rowcount
    if not changed:raise TikTokError('TikTok connection changed during validation')
    return status()


@serialize_operation
def disconnect(open_id):
    initialize()
    with connect() as db:
        if not db.execute('''UPDATE tiktok_accounts SET access_token_cipher=NULL,refresh_token_cipher=NULL,
            state='disconnected',verified_at=? WHERE open_id=?''',(now(),open_id)).rowcount:
            raise TikTokError('TikTok account not found')
    return {'disconnected':True}
