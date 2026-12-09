"""Official Meta OAuth code flow and verified Facebook Page discovery.

The user supplies an existing HTTPS redirect and explicitly returns the callback
URL. This module never exposes the local backend or provisions infrastructure.
"""
import json
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import requests
from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation

VERSION='v27.0'
GRAPH=f'https://graph.facebook.com/{VERSION}'
SCOPES=('pages_show_list','pages_read_engagement','pages_manage_posts')
_lock=threading.RLock()
_flow=None


class FacebookError(ValueError): pass


def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS facebook_app (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),revision INTEGER NOT NULL,
            app_id BLOB NOT NULL,app_secret BLOB NOT NULL,redirect_uri TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_pages (
            page_id TEXT PRIMARY KEY,page_name TEXT NOT NULL,app_revision INTEGER NOT NULL,
            token_cipher BLOB,scopes TEXT NOT NULL,tasks TEXT NOT NULL,state TEXT NOT NULL,verified_at TEXT NOT NULL);''')
        if 'user_token_cipher' not in {row['name'] for row in db.execute('PRAGMA table_info(facebook_pages)')}:
            db.execute('ALTER TABLE facebook_pages ADD COLUMN user_token_cipher BLOB')
        db.execute("UPDATE facebook_pages SET state='limited' WHERE state='connected' AND user_token_cipher IS NULL")


def _redirect(value):
    try:
        p=urlsplit(value)
        if (p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment
            or p.port not in (None,443) or p.hostname in ('localhost','127.0.0.1','::1')
            or len(value)>2048): raise ValueError()
        return urlunsplit(('https',p.netloc,p.path or '/', '', ''))
    except ValueError: raise FacebookError('An existing HTTPS callback URL is required') from None


@serialize_operation
def configure(app_id,app_secret,redirect_uri):
    global _flow
    if not re.fullmatch(r'[0-9]{5,32}',app_id) or not re.fullmatch(r'[A-Za-z0-9_-]{12,256}',app_secret):
        raise FacebookError('Invalid Meta application credentials')
    redirect_uri=_redirect(redirect_uri)
    encrypted_id=credential_vault.protect(app_id);encrypted_secret=credential_vault.protect(app_secret)
    initialize()
    with _lock,connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT revision FROM facebook_app WHERE singleton=1').fetchone()
        revision=(old['revision'] if old else 0)+1
        db.execute('''INSERT INTO facebook_app VALUES(1,?,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
            revision=excluded.revision,app_id=excluded.app_id,app_secret=excluded.app_secret,
            redirect_uri=excluded.redirect_uri,updated_at=excluded.updated_at''',(revision,encrypted_id,encrypted_secret,redirect_uri,now()))
        db.execute("UPDATE facebook_pages SET token_cipher=NULL,user_token_cipher=NULL,state='disconnected'")
        _flow=None
    return {'configured':True,'revision':revision,'redirect_uri':redirect_uri}


def status():
    initialize()
    with connect() as db:
        app=db.execute('SELECT revision,redirect_uri FROM facebook_app WHERE singleton=1').fetchone()
        rows=db.execute('SELECT page_id,page_name,scopes,tasks,state,verified_at FROM facebook_pages ORDER BY page_name,page_id').fetchall()
    pages=[{**dict(row),'scopes':json.loads(row['scopes']),'tasks':json.loads(row['tasks'])} for row in rows]
    return {'configured':bool(app),'revision':app['revision'] if app else 0,
            'redirect_uri':app['redirect_uri'] if app else None,'pages':pages}


def _get(path,params=None,token=None):
    try:
        response=requests.get(GRAPH+path,params=params,headers={'Authorization':'Bearer '+token} if token else {},
                              timeout=(5,20),allow_redirects=False)
        if response.status_code!=200: raise FacebookError('Meta could not verify this request')
        value=response.json()
        if not isinstance(value,dict) or 'error' in value: raise FacebookError('Invalid Meta response')
        return value
    except (requests.RequestException,ValueError): raise FacebookError('Meta request failed') from None


def _debug(token,app_id,secret,expected_type):
    data=_get('/debug_token',{'input_token':token},app_id+'|'+secret).get('data')
    if (not isinstance(data,dict) or data.get('is_valid') is not True or str(data.get('app_id'))!=app_id
        or data.get('type')!=expected_type or not isinstance(data.get('scopes'),list)
        or any(not isinstance(scope,str) for scope in data['scopes'])):
        raise FacebookError('Meta token identity or permissions could not be verified')
    return data


def _covers(info,page_id):
    granular=info.get('granular_scopes',[])
    if not isinstance(granular,list): return False
    for entry in granular:
        if not isinstance(entry,dict): return False
        if entry.get('scope') in SCOPES and 'target_ids' in entry:
            targets=entry['target_ids']
            if not isinstance(targets,list) or page_id not in {str(target) for target in targets}: return False
    return True


def _can_create(tasks):
    return bool({'CREATE_CONTENT','PROFILE_PLUS_CREATE_CONTENT'}.intersection(tasks))


def _discover_pages(user_token):
    pages=_get('/me/accounts',{'fields':'id,name,access_token,tasks','limit':100},user_token)
    paging=pages.get('paging',{})
    if not isinstance(pages.get('data'),list) or not isinstance(paging,dict) or paging.get('next'):
        raise FacebookError('Page discovery requires review')
    return pages['data']


@serialize_operation
def begin():
    global _flow
    initialize()
    with _lock,connect() as db:
        row=db.execute('SELECT * FROM facebook_app WHERE singleton=1').fetchone()
        if not row: raise FacebookError('Meta application is not configured')
        app_id=credential_vault.unprotect(row['app_id'])
        state=secrets.token_urlsafe(32)
        _flow={'state':state,'revision':row['revision'],'redirect_uri':row['redirect_uri'],'expires':time.monotonic()+600}
    url=f'https://www.facebook.com/{VERSION}/dialog/oauth?'+urlencode({'client_id':app_id,'redirect_uri':row['redirect_uri'],
        'state':state,'response_type':'code','scope':','.join(SCOPES)})
    return {'authorization_url':url,'expires_in':600}


@serialize_operation
def complete(callback_url):
    global _flow
    if not isinstance(callback_url,str) or len(callback_url)>8192: raise FacebookError('Invalid callback')
    with _lock:
        flow=_flow;_flow=None
    if not flow or time.monotonic()>flow['expires']: raise FacebookError('Authorization expired; start again')
    try:
        callback=urlsplit(callback_url);base=urlunsplit((callback.scheme,callback.netloc,callback.path or '/', '', ''))
        query=parse_qs(callback.query,strict_parsing=True)
        state=query.get('state',[]);code=query.get('code',[])
        if (base!=flow['redirect_uri'] or callback.fragment or len(state)!=1 or len(code)!=1
            or not secrets.compare_digest(state[0],flow['state']) or not 1<=len(code[0])<=4096): raise ValueError()
    except ValueError: raise FacebookError('Authorization callback did not match') from None
    initialize()
    with connect() as db: app=db.execute('SELECT * FROM facebook_app WHERE singleton=1').fetchone()
    if not app or app['revision']!=flow['revision']: raise FacebookError('Application configuration changed')
    app_id=credential_vault.unprotect(app['app_id']);secret=credential_vault.unprotect(app['app_secret'])
    short=_get('/oauth/access_token',{'client_id':app_id,'client_secret':secret,'redirect_uri':flow['redirect_uri'],'code':code[0]}).get('access_token')
    if not isinstance(short,str) or not short: raise FacebookError('Meta did not return an access token')
    long=_get('/oauth/access_token',{'grant_type':'fb_exchange_token','client_id':app_id,'client_secret':secret,'fb_exchange_token':short}).get('access_token')
    if not isinstance(long,str) or not long: raise FacebookError('Meta did not return a long-lived token')
    user=_debug(long,app_id,secret,'USER')
    if not set(SCOPES).issubset(set(user['scopes'])): raise FacebookError('Required Page permissions were not granted')
    pages=_discover_pages(long)
    verified=[]
    for page in pages:
        if not isinstance(page,dict): raise FacebookError('Invalid Meta Page response')
        ident,name,token,tasks=page.get('id'),page.get('name'),page.get('access_token'),page.get('tasks')
        if (not isinstance(ident,str) or not re.fullmatch(r'[0-9]{1,32}',ident) or not isinstance(name,str)
            or not name or not isinstance(token,str) or not token or not isinstance(tasks,list)
            or any(not isinstance(task,str) for task in tasks)): raise FacebookError('Invalid Meta Page response')
        info=_debug(token,app_id,secret,'PAGE')
        if str(info.get('profile_id',''))!=ident: raise FacebookError('Meta Page identity did not match')
        identity=_get('/'+ident,{'fields':'id,name'},token)
        if identity.get('id')!=ident: raise FacebookError('Meta Page identity did not match')
        scopes=sorted(set(info['scopes']))
        state='connected' if set(SCOPES).issubset(scopes) and _covers(user,ident) and _covers(info,ident) and _can_create(tasks) else 'limited'
        verified.append((ident,name[:200],credential_vault.protect(token),scopes,tasks,state))
    if not verified: raise FacebookError('Meta returned no authorized Pages')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        check=db.execute('SELECT revision FROM facebook_app WHERE singleton=1').fetchone()
        if not check or check['revision']!=flow['revision']: raise FacebookError('Application configuration changed')
        for ident,name,cipher,scopes,tasks,state in verified:
            db.execute('''INSERT INTO facebook_pages(page_id,page_name,app_revision,token_cipher,scopes,tasks,state,verified_at,user_token_cipher)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(page_id) DO UPDATE SET
                page_name=excluded.page_name,app_revision=excluded.app_revision,token_cipher=excluded.token_cipher,
                scopes=excluded.scopes,tasks=excluded.tasks,state=excluded.state,verified_at=excluded.verified_at,user_token_cipher=excluded.user_token_cipher''',
                (ident,name,flow['revision'],cipher,json.dumps(scopes),json.dumps(tasks),state,now(),credential_vault.protect(long)))
    return status()


@serialize_operation
def validate(page_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT p.*,a.app_id,a.app_secret,a.revision AS current_revision FROM facebook_pages p
            JOIN facebook_app a ON a.singleton=1 WHERE p.page_id=?''',(page_id,)).fetchone()
    if not row or not row['token_cipher'] or not row['user_token_cipher'] or row['app_revision']!=row['current_revision']:
        raise FacebookError('Page authorization is unavailable')
    app_id=credential_vault.unprotect(row['app_id']);secret=credential_vault.unprotect(row['app_secret'])
    user_token=credential_vault.unprotect(row['user_token_cipher'])
    try:
        user=_debug(user_token,app_id,secret,'USER')
        if not set(SCOPES).issubset(user['scopes']) or not _covers(user,page_id): raise FacebookError('Page permissions changed')
        pages=_discover_pages(user_token)
        matches=[p for p in pages if isinstance(p,dict) and p.get('id')==page_id]
        if len(matches)!=1: raise FacebookError('Page access changed')
        page=matches[0];token=page.get('access_token');tasks=page.get('tasks');name=page.get('name')
        if (not isinstance(token,str) or not token or not isinstance(tasks,list)
            or any(not isinstance(task,str) for task in tasks) or not _can_create(tasks)
            or not isinstance(name,str) or not name): raise FacebookError('Page task or identity changed')
        info=_debug(token,app_id,secret,'PAGE');identity=_get('/'+page_id,{'fields':'id,name'},token)
        if str(info.get('profile_id',''))!=page_id or identity.get('id')!=page_id: raise FacebookError('Meta Page identity did not match')
    except FacebookError:
        with connect() as db: db.execute("UPDATE facebook_pages SET state='limited',verified_at=? WHERE page_id=?",(now(),page_id))
        raise
    scopes=sorted(set(info['scopes']))
    state='connected' if set(SCOPES).issubset(scopes) and _covers(info,page_id) and _can_create(tasks) else 'limited'
    with connect() as db:
        db.execute('UPDATE facebook_pages SET page_name=?,token_cipher=?,scopes=?,tasks=?,state=?,verified_at=? WHERE page_id=?',
                   (name[:200],credential_vault.protect(token),json.dumps(scopes),json.dumps(tasks),state,now(),page_id))
    return status()


@serialize_operation
def disconnect(page_id):
    initialize()
    with connect() as db:
        if not db.execute("UPDATE facebook_pages SET token_cipher=NULL,user_token_cipher=NULL,state='disconnected',verified_at=? WHERE page_id=?",(now(),page_id)).rowcount:
            raise FacebookError('Page was not found')
    return {'disconnected':True}
